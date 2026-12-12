"""Traction Sprint: a momentum / traction paper-trading bot for pump.fun replays.

Idea: most new pump.fun coins die within minutes. The ones that keep going
show *traction* first -- a broadening set of distinct buyers, net SOL inflow
over a rolling window, and a price that climbs without going fully parabolic.
This bot only buys coins that already demonstrate that traction, sizes by how
strong the signal is, and then manages the exit mechanically:

  * hard stop at -20% from entry,
  * trailing exit once a position has been up +35% and falls 18% off its peak,
  * full take-profit at +90%,
  * time stops so capital (and the 5 position slots) keep recycling,
  * a momentum-collapse exit when window flow turns sharply negative.

Guardrail awareness: the contest needs round trips of >= 0.01 SOL on at least
20 distinct coins. The bot counts finished round trips plus open positions;
if that pace falls behind the elapsed slot clock it progressively relaxes the
entry bar (smaller "filler" trades) so the minimum bar is met without giving
up the momentum filter early, when the best coins appear.

Everything is deterministic: no clock, no randomness, ties broken by mint.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- entry tiers -----------------------------------------------------------
# (min_real_sol, min_trades, min_window_trades, min_buy_ratio, min_net_sol,
#  min_distinct_buyers, min_window_change, base_size_sol)
TIER_MOMENTUM = (4.0, 14, 8, 0.62, 1.2, 6, 0.35, 0.30)
TIER_RELAXED = (2.0, 8, 5, 0.55, 0.4, 4, -0.05, 0.12)
TIER_FILLER = (1.2, 5, 3, 0.50, 0.0, 3, -0.15, 0.05)

WINDOW_SLOTS = 600          # ~4 minutes of chain time
MAX_MULTIPLE = 3.5          # skip coins already up >3.5x from first sight
MAX_PEAK_DRAWDOWN = 0.12    # skip coins already fading from their peak
BUY_SLIPPAGE_BPS = 1200
SELL_SLIPPAGE_BPS = 2000
MAX_BUYS_PER_BATCH = 2
RETRY_COOLDOWN_SLOTS = 300

# --- exit rules ------------------------------------------------------------
STOP_LOSS = -0.20
TRAIL_ARM_GAIN = 0.35
TRAIL_DROP = 0.18
TAKE_PROFIT = 0.90
SOFT_TIME_SLOTS = 6000      # ~40 min: leave if it has not worked
HARD_TIME_SLOTS = 12000     # ~80 min: leave regardless
FILLER_TIME_SLOTS = 2500


class Coin:
    """Per-mint rolling traction statistics."""

    __slots__ = ("first_price", "peak_price", "trades", "window", "born_slot")

    def __init__(self, slot, price):
        self.first_price = price
        self.peak_price = price
        self.trades = 0
        self.window = deque()  # (slot, is_buy, sol, user, price)
        self.born_slot = slot


class TractionBot:
    def __init__(self):
        self.coins = {}
        self.start_slot = None
        self.done_mints = set()       # finished a round trip
        self.ever_bought = set()
        self.buy_tier = {}            # mint -> tier name at entry
        self.entry_slot = {}          # mint -> slot position first seen
        self.entry_peak = {}          # mint -> peak price since entry
        self.last_attempt = {}        # mint -> slot of last buy order
        self.sell_sent = set()        # mints with a sell order in flight / sent
        self.prev_held = set()

    # -- bookkeeping ---------------------------------------------------------
    def _price(self, curve):
        if curve.virtual_token_reserves <= 0:
            return 0.0
        return curve.virtual_quote_reserves / curve.virtual_token_reserves

    def _observe(self, state, batch):
        slot = batch["slot"]
        if self.start_slot is None:
            self.start_slot = slot
        for e in batch["events"]:
            mint = e["mint"]
            curve = state.curves.get(mint)
            if curve is None:
                continue
            price = self._price(curve)
            coin = self.coins.get(mint)
            if coin is None:
                coin = self.coins[mint] = Coin(slot, price)
            if price > 0:
                if coin.first_price <= 0:
                    coin.first_price = price
                coin.peak_price = max(coin.peak_price, price)
            if e["event"] == "TradeEvent":
                coin.trades += 1
                raw = e.get("sol_amount") or e.get("quote_amount") or "0"
                try:
                    sol = int(raw) / SOL
                except (TypeError, ValueError):
                    sol = 0.0
                coin.window.append((slot, bool(e.get("is_buy")), sol, e.get("user", ""), price))
        # prune windows lazily for coins touched recently is enough; do a
        # cheap global prune only of the head of each deque when it is stale
        # is skipped -- window stats filter by slot anyway.

    def _window_stats(self, coin, slot):
        net = gross = 0.0
        buys = sells = 0
        buyers = set()
        first_price = None
        for (s, is_buy, sol, user, price) in coin.window:
            if slot - s > WINDOW_SLOTS:
                continue
            if first_price is None and price > 0:
                first_price = price
            gross += sol
            if is_buy:
                buys += 1
                net += sol
                if user:
                    buyers.add(user)
            else:
                sells += 1
                net -= sol
        total = buys + sells
        return {
            "net": net,
            "gross": gross,
            "trades": total,
            "buy_ratio": (buys / total) if total else 0.0,
            "distinct_buyers": len(buyers),
            "first_price": first_price,
        }

    def _sync_positions(self, state):
        held = set(state.positions)
        for mint in self.prev_held - held:
            # position closed (our sell, completion, or flatten): round trip done
            self.done_mints.add(mint)
            self.entry_slot.pop(mint, None)
            self.entry_peak.pop(mint, None)
            self.sell_sent.discard(mint)
        for mint in held:
            if mint not in self.entry_slot:
                self.entry_slot[mint] = state.slot
                curve = state.curves.get(mint)
                self.entry_peak[mint] = self._price(curve) if curve else 0.0
            curve = state.curves.get(mint)
            if curve:
                self.entry_peak[mint] = max(self.entry_peak.get(mint, 0.0), self._price(curve))
        self.prev_held = held

    # -- exits ---------------------------------------------------------------
    def _exits(self, state):
        orders = []
        slot = state.slot
        pending_mints = {p.order["mint"] for p in state.pending.values()}
        for mint in sorted(state.positions):
            if mint in pending_mints or mint in self.sell_sent:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            holding = state.positions[mint]
            if holding.token_amount <= 0 or holding.cost_lamports <= 0:
                continue
            price = self._price(curve)
            if price <= 0:
                continue
            entry_price = holding.cost_lamports / holding.token_amount
            gain = price / entry_price - 1.0
            peak = max(self.entry_peak.get(mint, price), price)
            held_slots = slot - self.entry_slot.get(mint, slot)
            tier = self.buy_tier.get(mint, "momentum")

            reason = None
            if gain <= STOP_LOSS:
                reason = "stop"
            elif gain >= TAKE_PROFIT:
                reason = "take-profit"
            elif peak / entry_price - 1.0 >= TRAIL_ARM_GAIN and price <= peak * (1.0 - TRAIL_DROP):
                reason = "trailing"
            elif held_slots >= HARD_TIME_SLOTS:
                reason = "hard-time"
            elif tier == "filler" and held_slots >= FILLER_TIME_SLOTS and gain < 0.20:
                reason = "filler-time"
            elif held_slots >= SOFT_TIME_SLOTS and gain < 0.15:
                reason = "soft-time"
            elif held_slots >= 600 and gain < 0.05:
                coin = self.coins.get(mint)
                if coin is not None:
                    stats = self._window_stats(coin, slot)
                    if stats["net"] <= -1.0 and stats["trades"] >= 5:
                        reason = "flow-collapse"
            if reason:
                orders.append({
                    "side": "sell",
                    "mint": mint,
                    "token_amount": holding.token_amount,
                    "max_slippage_bps": SELL_SLIPPAGE_BPS,
                })
                self.sell_sent.add(mint)
        return orders

    # -- entries -------------------------------------------------------------
    def _tier_for_pace(self, state):
        """Pick the entry bar from round-trip pace vs the slot clock."""
        elapsed = state.slot - (self.start_slot or state.slot)
        progress = len(self.done_mints) + len(state.positions)
        if elapsed > 36000 and progress < 20:
            return "filler", TIER_FILLER
        if elapsed > 24000 and progress < 20:
            return "relaxed", TIER_RELAXED
        if elapsed > 12000 and progress < 10:
            return "relaxed", TIER_RELAXED
        return "momentum", TIER_MOMENTUM

    def _entries(self, state, slots_free, free_cash, order_budget):
        if slots_free <= 0 or order_budget <= 0:
            return []
        tier_name, tier = self._tier_for_pace(state)
        (min_real, min_trades, min_win_trades, min_buy_ratio,
         min_net, min_buyers, min_change, base_size) = tier
        slot = state.slot
        tx = state.tx_fee_lamports()
        pending_mints = {p.order["mint"] for p in state.pending.values()}

        scored = []
        for mint, coin in self.coins.items():
            if mint in self.ever_bought or mint in pending_mints:
                continue
            if slot - self.last_attempt.get(mint, -10**9) < RETRY_COOLDOWN_SLOTS:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            real_sol = curve.real_quote_reserves / SOL
            if real_sol < min_real or coin.trades < min_trades:
                continue
            price = self._price(curve)
            if price <= 0 or coin.first_price <= 0:
                continue
            if price / coin.first_price > MAX_MULTIPLE:
                continue
            if coin.peak_price > 0 and price < coin.peak_price * (1.0 - MAX_PEAK_DRAWDOWN):
                continue
            cap = state.max_buy_lamports(mint)
            if cap < int(0.015 * SOL):
                continue
            stats = self._window_stats(coin, slot)
            if stats["trades"] < min_win_trades:
                continue
            if stats["buy_ratio"] < min_buy_ratio or stats["net"] < min_net:
                continue
            if stats["distinct_buyers"] < min_buyers:
                continue
            change = 0.0
            if stats["first_price"]:
                change = price / stats["first_price"] - 1.0
            if change < min_change:
                continue
            # traction score: inflow breadth + momentum, capped pieces so one
            # whale print cannot dominate the ranking
            score = (
                min(stats["net"], 6.0)
                + 0.35 * min(stats["distinct_buyers"], 20)
                + 4.0 * min(max(change, 0.0), 0.8)
                + 2.0 * (stats["buy_ratio"] - 0.5)
                + 0.15 * min(real_sol, 20.0)
            )
            scored.append((score, mint, cap))
        scored.sort(key=lambda item: (-item[0], item[1]))

        orders = []
        for score, mint, cap in scored:
            if len(orders) >= min(MAX_BUYS_PER_BATCH, slots_free, order_budget):
                break
            if tier_name == "momentum":
                size_sol = min(base_size + 0.02 * score, 0.50)
            else:
                size_sol = base_size
            amount = min(cap * 95 // 100, int(size_sol * SOL))
            if amount < int(0.015 * SOL):
                continue
            if free_cash < amount + tx:
                continue
            orders.append({
                "side": "buy",
                "mint": mint,
                "quote_lamports": amount,
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            })
            free_cash -= amount + tx
            self.ever_bought.add(mint)
            self.buy_tier[mint] = tier_name
            self.last_attempt[mint] = slot
        return orders

    # -- main callback ---------------------------------------------------------
    def on_batch(self, state, batch):
        self._observe(state, batch)
        self._sync_positions(state)
        caps = state.hello["caps"]
        orders = self._exits(state)
        budget = caps["max_orders_per_batch"] - len(orders)
        # sells free a slot only once filled, so entries respect committed count
        slots_free = caps["max_open_positions"] - state.committed_position_count()
        orders += self._entries(state, slots_free, state.free_cash_lamports(), budget)
        return orders[: caps["max_orders_per_batch"]]


_bot = TractionBot()

if __name__ == "__main__":
    makefun_bot.run(_bot.on_batch)

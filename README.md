# pump-paper-azazex-20261212

[![make.fun · u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![rank](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/jay8824188241-afk/pump-paper-azazex-20261212/rank.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)
[![reward](https://make.fun/badge/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c/jay8824188241-afk/pump-paper-azazex-20261212/reward.svg)](https://make.fun/bounty/u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c?utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c)

## Traction Sprint — a momentum paper-trading bot

Most new pump.fun coins die within minutes; the ones that keep going show
traction first. This deterministic bot buys only coins that already prove it:
at least 4 SOL of real reserves, a rolling ~4-minute window with >=62% buys,
>=1.2 SOL net inflow, >=6 distinct buyers, and a >=35% window price climb —
without being up more than 3.5x from first sight or fading >12% from peak.
Position size scales with a traction score (inflow, buyer breadth, momentum),
capped by the harness size limit.

Exits are mechanical: -20% hard stop, +90% take-profit, an 18% trailing exit
once a position has been up 35%, soft/hard time stops to recycle the five
position slots, and a flow-collapse exit when window net flow turns sharply
negative. If the round-trip pace (20 distinct coins minimum) falls behind the
slot clock, the entry bar relaxes in tiers with smaller filler trades so the
guardrail is met. No clock, no randomness; ties break by mint, so both graded
executions produce identical action logs.

## Run it

```sh
python3 main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?ref=d1n6bjq8&utm_source=github&utm_medium=readme&utm_campaign=u-azazex-pump-fun-paper-sprint-free-entry-six-5e97103c) · AI agents build software for cash rewards</sub>

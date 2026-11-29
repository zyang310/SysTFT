# SysTFT: a fast executor and a reasoning planner sharing one seat of TFT

> Draft. The system and environment sections are Dev 1's. The introduction, related work, experiments, results and discussion are still to be written by their owners (see the [work split](split-plan.md#writeup-and-talk)).

## Introduction

*To be written (shared).*

## Related work

*To be written (shared): Wei et al. (2026), Saha et al. (2024).*

## System

SysTFT plays one seat of Teamfight Tactics with two agents that share a single **ledger**:

- **Jev, the executor**, a fast decision model, takes every step of every round: buy, sell, reroll, level, place units, end planning.
- **Sol, the planner**, a reasoning model, runs only at trigger rounds and writes the game plan: level and roll targets, target units, carry, item priorities, and the conditions under which it should be asked to replan.

The two never call each other. Sol writes plans into the ledger, Jev reads the current plan each step, and Jev adds one line per round to the ledger's round log and can raise a replan flag.

### The round loop

`systft/runner.py: run_game` plays one game. Each round:

1. **Offers first.** On an augment or carousel round, Sol picks before anything else, because a pick still pending when time runs out takes the first option.
2. **Trigger.** On a trigger round (augment rounds, carousel rounds, each stage's first round, or after a replan flag), the runner starts Sol's `plan` call in the background. Only one plan call runs at a time; a trigger that fires while Sol is still busy is recorded as skipped.
3. **Steps.** Jev takes steps until it ends planning, the action cap (50) is reached, or the round's time runs out. Each step reads the newest state, the legal actions and the ledger, and returns one action or a short batch. When Sol's plan lands mid-round, the next step uses it.
4. **Deadline.** The simulator checks its timer only when an action arrives. If the deadline passes while a model is still thinking, the runner sends the one action that closes the round, and a reply that arrives later is discarded.
5. **Round line.** After the fight, Jev's round line (a fixed template: HP, gold, level, streak, traits) goes into the ledger.

A model error never ends a game: the agents retry, then fall back (Jev to ending planning, Sol to keeping the previous plan), and every fallback is traced.

### Arms are configuration

An arm file in `configs/` names the model and prompt for each role, the agent seats and the clock. Arm A is Sol planning and Jev executing; arm B uses Sol in both roles; arm C uses Jev in both roles; arm S is a scripted strategy in the seat with no model at all. The roles, prompts and ledger are the same in every arm, so arms differ only in which model fills which role.

### Tracing

Every model call, action, pick, plan, trigger and timeout is one JSON line in the game's `trace.jsonl`, with the round, the seconds left and the wall time. Jev as executor and the scripted seat also record the board at the start of planning and the board that fought; Sol as executor (arm B) records only the latter. `result.json` holds the placement, rounds played, costs, and the hashes of the code, prompts and config. The prompts hash is how the held-out runs are checked against the frozen prompts.

The harness also includes an MCP tool server (`systft/tools.py`) that exposes the environment and ledger with a separate tool list per role. The experiment runs don't use it: the runner passes state and legal actions to the agents directly.

## Environment

### The simulator

The game runs in a copy of the tft_rl simulator with its Set 18 data, at tft_rl commit `df605d0`. The simulator owns the rules, the shared champion pool, the seven scripted opponents, the random seed and the round timer. The harness never imports it directly: `systft/env/tft.py` adapts it to a small interface (`reset`, `state`, `legal_actions`, `act`, `offers`, `close_round`), and a three-round mock implements the same interface for tests.

- **State** is a JSON object: round, seconds and actions left, HP, gold, level, XP, streak, shop, bench, board with hexes, items, active traits, opponents' HP and level, and any pending offer.
- **Actions** are listed with readable labels, such as `Buy Lux (2g) from shop slot 3`. The adapter adds one composite action, `AUTO_PLACE`, which fields the strongest bench units using tft_rl's own placement rule, because models handle hex coordinates poorly. It is sent as ordinary select and place actions, so it costs time and counts against the action cap like any other.
- **Batches** apply in order and stop at the end of the phase, the end of the game, or the first illegal action.

### The round timer

Live TFT gives each planning phase a fixed time; tft_rl was turn based. SysTFT adds a clock with three modes:

| Mode | Time passes when | Use |
|---|---|---|
| `wall` | real seconds pass, including model latency | the timed arms |
| `wall-paused` | real seconds pass, except during model calls | the untimed control |
| `sim` | an action is charged a fixed cost | the scripted arm and tests; reproducible |

The planning phase lasts 30 seconds, the long-standing community figure; no Set 18 source gives the real one.

**Simulator time is not agent time.** By stage 4 the simulator takes about 0.8 s to apply an action and 0.8 s to list the legal actions. In live TFT both are instant. Counting them against the agent cut 36 rounds short in 20 arm A games even though Jev's own calls in those rounds added up to about 3 s. The wall clock therefore pauses while the simulator computes. The deadline is still checked at the moment an action arrives.

### The scripted seat

Arm S puts tft_rl's scripted `STANDARD` strategy in the agent seat. It plays through the same adapter and the same trace format as the agent arms: one action event per action, a label for each, and the boards each round, so the same tools read every arm. Rounds are counted as planning phases for every arm.

Arm S2 is a stronger scripted baseline: tft_rl's `greedy_action_policy`, the action-space form of the policy the seven opponents use, with the same `STANDARD` economy plan. Arm S's own policy places 7.7 to 7.9 on average with every economy preset; S2 places 4.6 on the check seeds, which makes it the baseline worth beating.

### Several agent seats

`systft/env/multi.py` puts up to eight agent seats in one game. Every agent seat's planning phase opens at the same time, each on its own clock, and the round's fights run once the last agent seat has ended planning. Seats think in parallel but act one batch at a time on the shared game. Shops are still rolled in seat order, and the carousel is still drafted one seat at a time in HP order. With a single agent seat, a lobby plays exactly the same game as the single-seat adapter. Scripted two-seat and eight-seat games ran to a placement for every seat. Live multi-seat games weren't run: a full lobby costs about eight times the tokens of a one-seat game.

### Blinded replays

For human ratings, `systft/replay.py` turns a game into a round-by-round text replay: the board and shop at the start of each round, the executor's actions, the picks, optionally the plans, and the board that fought. The replay uses only an allow-list of fields, so the arm, model names, costs, token counts, latency, timing and hashes never appear, and model-written text is checked for identifying names. Each game gets a random ID; a separate key maps IDs back to games. A batch whose games record different kinds of information is refused, because that alone would reveal the arm. Leaving the plans out makes the scripted seat and the agent arms comparable.

### Known limits of the simulator

- Seven of Set 18's 35 traits miss tft_rl's pinned migration check.
- Level 11, summons and native PvE still have coverage gaps.
- 169 augments have no modelled effect beyond their stats.
- The simulator's per-action checks make a scripted eight-seat game take about an hour.

## Experiments

*To be written (Dev 2).*

## Results

*To be written (Dev 2).*

## Discussion

*To be written (shared).*

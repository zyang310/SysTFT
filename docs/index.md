---
title: "SysTFT: a fast executor and a reasoning planner sharing one seat of TFT"
---

COMP 590H final project · **Code:** [github.com/zyang310/SysTFT](https://github.com/zyang310/SysTFT) · [Slides](slides.html) · [How to reproduce](#reproducing)

## Introduction

Teamfight Tactics (TFT) is an eight-player strategy game. Each round opens with a 30-second planning phase. Players buy and sell units, reroll the shop, level up, equip items and place units on a hex board, and then the boards fight automatically. A game lasts about 30 to 40 rounds, and a player's result is their final placement, from 1st to 8th. Roughly 10 to 15 strategic decisions shape a game, such as which "comp" (team composition) to build, when to level and when to spend gold. Hundreds of small actions carry those decisions out.

The timer creates a tension. A reasoning model can plan a game, but it is too slow to take every action within 30 seconds. A fast model can act in time, but it has no long-term plan. SysTFT splits the seat between two models that share a written ledger. **Sol**, a reasoning model, writes the game plan at a few trigger rounds. **Jev**, a fast model, takes every action in every round by following that plan.

**The finding that motivated this study.** We ran 20 check games on fixed development seeds before this study began. On those seeds, the Sol+Jev agent (arm A) averaged **4.60** placement, the same as the strongest scripted baseline (S2, also 4.60). The split was not yet doing better than a hand-written policy. The traces pointed to one failure in particular. Sol's reference sheet listed a two-game simulator result that put the Riftbeast Brambleback comp at a 3.50 mean placement with a 100% top-four rate. Sol named Brambleback in 19 of 20 games and still had it as the planned carry (the unit the team is built around) at the end of 8 games. Those 8 games averaged **5.38**. When we reran that table over ten games per comp, Brambleback's mean fell to 5.10. Sol had built its plan on weak evidence and kept the plan after the board showed that the carry wasn't upgrading.

**Question.** If a fixed checkpoint hands the hardest strategic decision, whether to keep the current carry, back to the slow planner, and the planner's reference sheet is corrected, does the agent improve from about 4.6 mean placement to 3.5 or better on held-out games without raising its cost? Which parts of the reference sheet produce the gain?

**Hypothesis.** The checkpoint should help because it sends a hard subgoal to the slow planner at the moment it matters. This is the allocation idea in Saha et al. (below). Among the reference sections, we expected most of the gain to come from the strategy primer and game mechanics and less from the comp tables. We also expected weak comp-table evidence to lock Sol into a carry that never upgrades.

**Target.** On 25 held-out seeds, the improved agent should average a **placement of 3.5 or better** at a **mean cost of $0.40 or less per game**, with S2 played on the same seeds as the paired benchmark.

## Related work

**Wei et al. (2026)**, *Agentic Reasoning for Large Language Models*, is the course survey. Its foundational-reasoning chapter contrasts fast, reactive planning with slow, deliberate planning, and asks when an agent should spend expensive reasoning. It cites Saha et al. as an example ([p. 12](https://arxiv.org/pdf/2601.12538#page=12)).

**Saha et al. (ICLR 2025)**, *System-1.x: Learning to Balance Fast and Slow Planning with Language Models*, trains a controller that splits a planning problem into subgoals. Hard subgoals go to a slow System-2 planner that searches explicitly, and easy ones go to a fast System-1 planner. On their maze task, the hybrid produced 70.4% valid plans while exploring 13.6 states on average. At the same budget, the fast planner alone reached 48.7% and the slow planner alone 37.2% ([Sections 3–4 and Table 3](https://proceedings.iclr.cc/paper_files/paper/2025/file/605e59e78284907aa4fce5280838def3-Paper-Conference.pdf)). The finding we draw on: **sending only the hard parts of a problem to the slow planner beats using either planner alone at the same cost.**

**How SysTFT maps onto it.** Jev plays the System-1 role and takes every action. Sol plays the System-2 role and writes stage-level plans. Trigger rounds play the controller's role and decide when Sol is consulted. Our controller is written by hand rather than learned. The change tested here adds one hand-written routing rule: at the 4-1 transition, if the planned carry is missing or still 1-star, the decision goes back to Sol.

**Adapting the measures.** Saha et al. score a plan by whether it is valid and by how many states the planner explored. A TFT game has no single valid plan. The task score is **final placement** (with top-four rate as a coarser success measure). Cost is measured directly as **tokens and dollars per game**, and speed as **wall time per game**. These replace states explored as the measure of how much slow planning the agent used.

## System

SysTFT plays one seat of Teamfight Tactics with two agents that share a single **ledger**:

- **Jev, the executor**, a fast decision model, takes every step of every round: buy, sell, reroll, level, place units, end planning.
- **Sol, the planner**, a reasoning model, runs only at trigger rounds and writes the game plan: level and roll targets, target units, carry, item priorities, and the conditions under which it should be asked to replan.

The two never call each other. Sol writes plans into the ledger, Jev reads the current plan each step, and Jev adds one line per round to the ledger's round log and can raise a replan flag.

![SysTFT architecture. A hand-written trigger controller decides when Sol, the reasoning planner, runs. Sol writes plans to a shared ledger. Jev, the fast executor, reads the plan, takes every action in the simulator, and logs a line per round and an optional replan flag back to the ledger. The change under test adds a 4-1 carry checkpoint to the trigger controller.](assets/architecture.svg)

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

`systft/env/multi.py` puts up to eight agent seats in one game. Every agent seat's planning phase opens at the same time, each on its own clock, and the round's fights run once the last agent seat has ended planning. Seats think in parallel but act one batch at a time on the shared game. Shops are still rolled in seat order, and the carousel is still drafted one seat at a time in HP order. With a single agent seat, a lobby plays exactly the same game as the single-seat adapter. Scripted two-seat and eight-seat games ran to a placement for every seat. Thirteen live lobbies of eight Sol+Jev seats were run for the checkpoint study ([Phase 3](#phase-3-the-checkpoint-in-eight-agent-lobbies)); a full lobby costs about eight times the tokens of a one-seat game.

### Blinded replays

For human ratings, `systft/replay.py` turns a game into a round-by-round text replay: the board and shop at the start of each round, the executor's actions, the picks, optionally the plans, and the board that fought. The replay uses only an allow-list of fields, so the arm, model names, costs, token counts, latency, timing and hashes never appear, and model-written text is checked for identifying names. Each game gets a random ID; a separate key maps IDs back to games. A batch whose games record different kinds of information is refused, because that alone would reveal the arm. Leaving the plans out makes the scripted seat and the agent arms comparable.

### Known limits of the simulator

- Seven of Set 18's 35 traits miss tft_rl's pinned migration check.
- Level 11, summons and native PvE still have coverage gaps.
- 169 augments have no modelled effect beyond their stats.
- The simulator's per-action checks make a scripted eight-seat game take about an hour.

## Experiments

### Harness choice

We built one shared harness around the tft_rl Set 18 simulator instead of extending either partner's course coding agent. The question is about play under a round timer, and tft_rl already provided what it needs: seeded games, a list of legal actions, scripted opponents, and scripted policies to use as baselines. SysTFT adds the round timer, the two-model ledger, tracing and the evaluation scripts (see [System](#system) and [Environment](#environment)). The [work split](split-plan.md) records who built which part.

### Setup held fixed across every condition

This table describes Phases 1 and 2. Phase 3 keeps the models, prompts, clock and score but fills all eight seats with agents.

| Setting | Value |
|---|---|
| Seat | One agent seat against seven scripted opponents |
| Planner | Sol (GPT-6.1 Sol, medium reasoning effort, 16k max output tokens) |
| Executor | Jev 1.14.0 |
| Clock | 30-second wall-clock planning phase; simulator compute time is paused |
| Task prompts, executor rules, simulator | Identical across conditions (same prompt and harness hashes recorded in every `result.json`) |
| Score | Final placement (1–8, lower is better); top-four rate |
| Also recorded per game | Wall time, tokens and dollar cost by model, plan timing, and whether a 2-star carry was fielded at round 4-5 |
| Statistics | Paired by seed; 95% percentile bootstrap with 10,000 resamples |

**Baselines.**
- **Arm A before this study** is the "current implementation": the same Sol+Jev split on the merged harness at commit `d956e51`, before any of the changes below.
- **S2** is a scripted baseline with no model. It uses tft_rl's greedy policy, the same policy the seven opponents use, with a standard economy plan, and it costs nothing. The weaker scripted arm S averaged 7.36 over 50 held-out seeds, so S2 is the baseline worth beating.

**Seeds.** Development used seeds 1010–1019. The final evaluation used the first 25 seeds of the fixed held-out list (`seeds/heldout.txt`, 100000–100024). No model-driven agent played those seeds until the build was frozen.

### Phase 1: changes made on development seeds

Each change was motivated by a failure seen in traces. Each was added on top of the previous ones and tested on the same five dev seeds (1010, 1012, 1014, 1016, 1018), which is how Jev's budget was kept small.

| Step | Change | Why | Pilot mean placement |
|---|---|---|---:|
| 0 | Control: arm A on the merged harness | Baseline | 4.60 |
| 1 | Corrected sim table: ten games per comp, with standard errors, described as rough tiers | The two-game table overstated Brambleback | 5.20 |
| 2 | **Carry checkpoint:** at 4-1, if the planned carry is absent or 1-star, ask Sol to reassess and prefer an upgraded unit it can field now | Carries stayed in the plan without being upgraded | 2.20 |
| 3 | Component pass: before ending a round, equip loose item components on fielded units | Components sat unused in the bag | 4.00 |
| 4 | Explicit level targets: Sol must budget XP to reach level 8 by 4-2 | After step 3, the agent fell behind S2's level curve | 2.20 |
| 5 | Shorter sheet: drop the static list of about 400 augment names; offered augments are still described when picked | Smaller, faster prompt | 1.80 |

The selected build is step 5 ([`configs/arm_a_knowledge.toml`](https://github.com/zyang310/SysTFT/blob/main/configs/arm_a_knowledge.toml)). It was then run without changes on the other five dev seeds as a confirmation.

### Phase 2: held-out ablation of the planner's reference sheet

We froze the build and ran five model conditions plus S2 on the 25 held-out seeds. The conditions differ only in which sections of Sol's reference sheet are included ([profiles](https://github.com/zyang310/SysTFT/tree/main/configs/knowledge_ablation)).

| Condition | Sheet sections removed |
|---|---|
| **K-full** | None: the frozen selected build |
| K-no-meta | Live-game meta lineups **and** the simulator comp table |
| K-sim-only | Live-game meta lineups only (the simulator table stays) |
| K-no-primer | The strategy primer |
| K-min | Primer, meta lineups and simulator table: only rules, data and mechanics remain |

The paid runs had a Jev spending ceiling of $11 and would also stop on any provider limit. The five conditions were interleaved by seed in batches of five seeds.

### Phase 3: the checkpoint in eight-agent lobbies

The dev pilot's largest jump came when the carry checkpoint was added, but that was one five-game sample. To isolate the checkpoint, we ran lobbies where all eight seats are agents: four K-full seats and four **K-no-checkpoint** seats, identical except that `replan_missing_carry` is off ([config](https://github.com/zyang310/SysTFT/blob/main/configs/lobby/k-no-checkpoint.toml)). Shops roll in seat order, so the seat order alternated between `KNKNKNKN` and `NKNKNKNK` by lobby. Every seat ran on the same 30-second wall clock.

The unit of analysis is the lobby. Each lobby contributes one number, K-full's mean placement minus the control's; the eight placements always sum to 36, so negative favors the checkpoint. The interval resamples lobbies 10,000 times. The number of lobbies was set by a $7.00 Jev budget after a one-lobby pilot, which allowed 13 attempts. Every attempt is kept, including simulator failures, with no reruns. We also hypothesized that the checkpoint would help more when other seats contest the same carry, and tested that as an exploratory subgroup ([protocol](dev2/decisions.md#d-84-isolate-the-4-1-carry-checkpoint-in-eight-agent-lobbies)).

## Results

### Development

On the five pilot seeds, the selected build placed 1, 1, 3, 3, 1 (mean 1.80), against 8, 6, 1, 7, 1 (mean 4.60) for the pre-study arm A. That is 2.8 places better on the same seeds. On the five confirmation seeds it won every game. Across all ten dev seeds it averaged **1.40** against S2's **5.30** (paired difference −3.90, 95% CI −4.90 to −3.00) at $0.27 per game. The dev numbers include the seeds used to choose the build, so they overstate it. The held-out run below is the real test.

**Caution on the step-by-step pilot table.** Each step is one five-game sample, and the means jump around: the component pass took the mean from 2.20 to 4.00 even though it did what it was meant to do and emptied the bag. A swing of about ±1.5 places is within the noise of five games, so the table shows the order of the changes, not the size of each one's effect.

### Held-out: the target

| Condition | Placements | Mean placement (95% CI) | Top four | 2-star carry fielded at 4-5 | Wall min / game | $ / game |
|---|---:|---:|---:|---:|---:|---:|
| **K-full** | 23 / 25 | **1.65** [1.09, 2.39] | 91% | 20 / 23 | 8.8 | **0.291** |
| K-no-meta | 25 / 25 | 1.88 [1.44, 2.40] | 96% | 24 / 25 | 8.6 | 0.288 |
| K-sim-only | 22 / 25 | 1.68 [1.18, 2.32] | 91% | 17 / 22 | 8.3 | 0.276 |
| K-no-primer | 22 / 25 | 2.77 [2.09, 3.55] | 82% | 14 / 22 | 8.3 | 0.261 |
| K-min | 24 / 25 | 2.29 [1.58, 3.08] | 79% | 17 / 24 | 8.4 | 0.274 |
| S2 (scripted) | 21 / 25 | 4.10 [3.19, 5.00] | 57% | — | 5.2 | 0 |

![Held-out mean placement for each condition with 95% intervals. All five model-driven conditions sit well left of the 3.5 target, from K-full at 1.65 to K-no-primer at 2.77. The scripted S2 baseline averages 4.10.](assets/heldout-placement.svg)

**Placement target met.** K-full won 18 of its 23 games and averaged 1.65. On the 20 seeds where both K-full and S2 finished, K-full placed **2.35 places better** (95% CI 1.40 to 3.35). Two K-full games ended in simulator errors. Counting both as 8th place still gives a 25-seed mean of **2.16**, under the 3.5 target.

**Cost target met on average, but not for every game.** K-full averaged **$0.291 per game**, under $0.40. One game cost $0.412. Sol accounts for three quarters of the cost: $0.218 per game for about 166k input and 11k output tokens. Jev reads about 1.7M input tokens per game but costs only $0.073. All 125 model-driven held-out games used $8.84 of Jev credit.

**Time.** Model-driven games take 8.8 minutes against S2's 5.2, because the agent uses its planning time and the scripted seat acts instantly. Sol wrote 10.8 plans per game with a median full-plan latency of 21 s. The runner holds a round open, never past its 30 s deadline, while a plan aimed at that round is still in flight. That came to about 145 s of holding per game. 13% of plans still missed the round they targeted.

![Cost per game against mean placement. All five model-driven conditions cost between $0.26 and $0.29 per game and fall inside the region that meets both targets. S2 costs nothing and places 4.10.](assets/heldout-cost.svg)

### Held-out: which sheet sections matter

| Contrast (paired seeds) | Difference in places | 95% CI | Reading |
|---|---:|---:|---|
| K-no-primer − K-full (21) | +1.10 | [+0.24, +2.00] | Removing the primer hurt |
| K-min − K-full (23) | +0.65 | [−0.30, +1.70] | Unclear |
| K-sim-only − K-full (21) | −0.05 | [−0.67, +0.57] | No detectable effect of live-meta lineups |
| K-sim-only − K-no-meta (22) | −0.18 | [−0.86, +0.50] | No detectable effect of the sim table |
| K-no-meta − K-min (24) | −0.46 | [−1.46, +0.50] | Primer effect without meta: unclear |

Every condition beat S2: the improvements ranged from 1.58 places (K-no-primer) to 2.63 places (K-sim-only), and every interval excludes zero. The [full contrast table](results/knowledge-heldout.md) lists all 11 contrasts.

**How Sol used the comp tables.** For each game we matched the plan at 4-5 to a listed lineup: the same carry and at least two other shared units.
- **K-full never followed a listed lineup (0 of 23).** It built around carries it owned and could upgrade. Sivir appeared as a carry in 9 games and 32 different carries appeared across 23 games.
- **K-no-primer followed a listed lineup in 11 of 22 games**, most often Brawler Rengar and Juggernaut Ashe.
- **Carries left unupgraded.** We counted games where the same listed carry stayed in the plan while still below 2 stars at both 4-1 and 4-5. This happened in 0 of 23 K-full games and 0 of 25 K-no-meta games, against 2 of 22 for K-sim-only, 2 of 22 for K-no-primer and 3 of 24 for K-min.

### Failures

Of 150 scheduled held-out games, 137 finished and 13 raised simulator errors: 9 "Fishbones" errors and 4 artifact-inventory errors. They are kept in the record, not rerun. Seed 100017 failed in S2 and in four of the five model conditions. Replays reproduced all four S2 errors with the same settings, so these are deterministic simulator bugs and not model failures. Each contrast uses the seeds where both sides finished.

### Execution trace: the carry checkpoint at work

Held-out seed 100005 under K-full, from the game's ledger. Sol's plans are numbered as versions:

```text
Version 3 · based on 2-7                  Carry · Aphelios
Version 4 · based on 2-7 · late in 3-1    Carry · Aphelios
                                          Level targets · 3-2 → 6, 3-5 → 7, 4-1 → 7, 4-2 → 8

3-7 · HP 74 · Gold 52 · Level 7 · win streak 2 · Fae 2, Lunar 2, Rapidfire 2
  trigger carry_pivot: "At the 4-1 transition, Aphelios is only 1-star across the
  board and bench. Reassess the carry now. Prefer an upgraded carry you can field
  this round unless the current shop and resources give a credible immediate upgrade."

Version 5 · based on 3-7 · arrived in 4-1  Carry · Xayah
  Item assignments · Xayah → Infinity Edge, Void Staff, Guinsoo's Rageblade
  Level targets    · 4-1 → 7, 4-2 → 8, 5-2 → 9

4-5 board: Xayah ★★ (Infinity Edge, Void Staff, Guinsoo's Rageblade), Rakan ★★ ×2,
           Diana ★★, Sejuani ★★, Rengar ★★, Aphelios ★, Kayle ★   · HP 74
Final placement: 1st
```

Before the checkpoint, Sol's plan named Aphelios, but Aphelios was still 1-star going into stage 4. The checkpoint gave Sol that fact, and Sol moved the carry items onto Xayah, a unit it already held at 2 stars. Jev carried the new plan out within the same stage. At 4-5 the board held a fully itemized 2-star Xayah and the seat still had 74 HP. Sol moved the carry back to Aphelios at 5-1, and the seat went on to win. Under the pre-study build, Sol had no prompt to reconsider at this point: this is the "named but never upgraded" pattern from the introduction.

### Eight-seat lobby

Four seats used K-full and four used the same Sol/Jev build with the 4-1 carry checkpoint disabled. Eleven of 13 lobbies completed. K-full minus K-no-checkpoint averaged **+0.18 places** (95% bootstrap CI **−0.82 to +1.18**, resampling lobbies). K-full led in five lobbies and trailed in six. Negative differences favor the checkpoint.

![Per-lobby difference between K-full and K-no-checkpoint seats. The eleven differences spread from −2.5 to +2.5 places. The mean is +0.18 with a 95% interval from −0.82 to +1.18, which spans zero.](assets/lobby-checkpoint.svg)

**The checkpoint does what it was built to do.** Each of its six triggers changed the planned carry on time, and more K-full seats reached 4-5 with an upgraded carry:

| Measure (completed lobbies) | K-full | K-no-checkpoint |
|---|---:|---:|
| Seats | 44 | 44 |
| Mean placement | 4.59 | 4.41 |
| Checkpoint triggers / on-time carry changes | 6 / 6 | 0 / 0 |
| 2-star planned carry fielded at 4-5 | 38 / 41 | 31 / 40 |
| Same listed carry still below 2 stars at 4-1 and 4-5 | 1 / 41 | 4 / 40 |
| Mean HP at end of 4-2 | 52.5 | 53.3 |
| Mean level at end of 4-2 / 4-5 | 7.68 / 7.86 | 7.64 / 7.81 |

**The placement benefit is unconfirmed.** The interval spans zero and the point estimate leans slightly against K-full. The checkpoint fired in only 6 of 44 K-full seats, so whatever it does to those seats is diluted across the whole arm. With 11 lobbies, only a large effect would have shown up. The study can't rule out a modest effect in either direction.

**Contesting went the opposite way to the hypothesis.** K-full's relative result was worse when another seat had planned or fielded the same carry (+0.54 places) than when no seat had (−1.18). In the seven lobbies with both comparisons, the gap was +2.24 places (95% CI +0.57 to +4.10). This is exploratory: carries and contesting arise during play, so the split also reflects which carries seats happened to choose.

**Time and cost.** A lobby took 15.6 minutes on average (13.3 to 19.2) and cost $0.27 per seat. Replanning adds latency. K-full seats had slightly more plans that missed their target round (81 of 463 against 69 of 449), and more rounds held twice by the same-round replan pattern in [BUGS #23](https://github.com/zyang310/SysTFT/blob/main/BUGS.md#23-a-replan-raised-as-a-round-opens-queues-behind-that-rounds-plan-and-holds-the-round-a-second-time) (58 against 49).

Two lobbies (seeds 200003 and 200009) ended in the known artifact-inventory error. [Results, contesting and trace](results/lobby-checkpoint.md)

## Discussion

### What the evidence supports

- **The improved Sol+Jev split beats the scripted baseline on held-out games.** K-full placed 2.35 places better than S2 on paired held-out seeds, met the placement target even when its two failed games are counted as 8th, and stayed under the average cost target. This matches the dev result (1.40 on dev seeds against 1.65 held-out), so picking the build on dev seeds inflated it only slightly.
- **The comp tables were not where the gain came from.** Removing the live-meta lineups or the simulator table made no detectable difference. The full-sheet agent never followed a listed lineup. Sol mostly used the sheet for rules and economy, and chose its carry from what it held. This fits the original failure: a table entry can mislead more than it helps.
- **The 4-1 checkpoint reliably redirects the carry plan.** This is the System-1.x idea at small scale, routing one hard decision back to Sol when the carry stalls. In the eight-agent lobbies every trigger changed the carry on time, and K-full seats more often fielded an upgraded carry at 4-5 (38 of 41 against 31 of 40). [Lobby study](results/lobby-checkpoint.md)

### What remains uncertain

- **How much each section contributes is not settled.** Removing only the primer did worse (2.77) than removing the primer, meta and sim table together (2.29). Removing more information should not help, so this ordering suggests noise. The K-min contrast against K-full has an interval that includes zero. The primer interval [+0.24, +2.00] is one of 11 contrasts with no correction for multiple comparisons, and a correction would likely bring it across zero. Our reading is that **the sheet as a whole probably helps, and the primer is the most likely source**, but this study can't establish which section matters. One plausible mechanism, not tested: without the primer, which tells Sol to adapt to its shop and items, Sol followed listed lineups twice as often.
- **Whether the checkpoint improves placement is unconfirmed.** The dev pilot's move from 5.20 to 2.20 came from one five-game sample, within the ±1.5-place noise noted above. In the eight-agent lobbies, K-full minus the control was +0.18 places (95% CI −0.82 to +1.18). The checkpoint fired in only 6 of 44 K-full seats, so the lobby study could detect only a large effect. The contested-carry result also ran against our hypothesis. The checkpoint changes Sol's decisions as intended, but we have not shown that those decisions win more games.
- **The conditions sit near the best possible placement.** At 1.65 against scripted opponents, the agent can't improve much further, which compresses the gaps between conditions. Twenty-five seeds are enough to separate the agent from S2 but not the sheet variants from each other.

### Limitations

- **No held-out run of the pre-study agent.** The comparison with the current implementation (4.60 → 1.80 on the same five seeds) uses dev seeds only. On held-out seeds the agent is compared with S2. The fair next step is the pre-study arm A on the same 25 held-out seeds.
- **Opponent mix.** The held-out sheet ablation used seven scripted opponents. The eight-agent study used one fixed mix of four K-full and four K-no-checkpoint seats. Placement depends on the other seats, and thread order can change shared pool and RNG draws. The lobby sample has limited precision and tells us about this particular mix. Both artifact inventory failures occurred under the odd seat rotation, leaving seven even and four odd rotations among completed lobbies.
- **One simulator snapshot and one model pair.** The study used Set 18 in tft_rl at a single commit, with Sol as planner and Jev as executor. Arms B (Sol in both roles) and C (Jev in both roles) exist in the harness but were not run in this study, so this study can't separate the planner/executor split itself from the changes made to it.
- **Simulator errors.** 13 of 150 games failed for reasons unrelated to the models. One seed failed in nearly every condition. Pairwise exclusion and the worst-case check keep the main claim, but the missing seeds are not missing at random.
- **The routing rule is hand-written.** Saha et al. learn when to call the slow planner. Our controller is a small set of hand-written triggers, so the comparison to their result is by analogy.
- **Costs are computed at configured per-token prices,** not taken from invoices.

### Will it apply elsewhere?

The pattern most likely to carry over is not specific to TFT: **let the fast model act, and route a small number of high-stakes checks back to the slow model at fixed points, with the concrete fact that triggered them.** This is relevant to any agent that commits to a long-horizon plan under time pressure. Our evidence shows such a check changes the slow model's decision when intended. It does not yet show that the changed decisions improve outcomes. The finding that reference tables misled the agent is a caution for retrieval-style knowledge in agents in general. Thin evidence presented as a ranking was treated as fact.

### Next steps

1. Run the pre-study arm A on the same 25 held-out seeds so the change is compared with the current implementation where it counts. Arms B and C belong on the same seeds too.
2. Fix the simulator's Fishbones and artifact-inventory errors using dev seeds, then repeat on fresh seeds.
3. Give the checkpoint comparison enough power. Make the checkpoint fire more often, with a looser stall condition or by forcing a reassessment at 4-1, then run more eight-agent lobbies and vary the opponent mix. About $0.52 of the lobby study's Jev budget remains, so this needs a new budget. Test the sheet variants against model-driven opponents to see whether their placement gaps widen.
4. Test the primer directly, with a mechanics-only ablation and a live-meta-only arm, and use more seeds or correct for multiple comparisons.
5. Replace the hand-written trigger with a learned or model-scored one, as in System-1.x, and compare the number of Sol calls against placement.

### Reproducing

Commands, seeds and configs are in the [README](https://github.com/zyang310/SysTFT/blob/main/README.md#reproduce-the-knowledge-ablation). Aggregates: [held-out results](results/knowledge-heldout.md), [per-game held-out data](results/knowledge-heldout.json) and [dev results](results/knowledge-dev.json). Design decisions D-76 to D-83 are in the [decision log](dev2/decisions.md#d-76-show-sampling-uncertainty-in-the-simulator-comp-table). The figures on this page are rebuilt from those results with `python scripts/build_figures.py`.

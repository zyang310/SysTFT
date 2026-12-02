---
title: "SysTFT: a fast executor and a reasoning planner sharing one seat of TFT"
---

COMP 590H final project · **Code:** [github.com/zyang310/SysTFT](https://github.com/zyang310/SysTFT) · [Slides](slides.html) · [How to reproduce](#reproducing)

**Contents:** [Summary](#summary) · [Introduction](#introduction) · [Key terms](#key-terms) · [Related work](#related-work) · [System](#system) · [Environment](#environment) · [Experiments](#experiments) · [Results](#results) · [Discussion](#discussion) · [Appendix](#appendix-technical-details)

## Summary

- **What we asked:** Can we make an AI player better at Teamfight Tactics (TFT) at about the same cost, and which changes matter most? The player is two models working together: a slow one that plans and a fast one that acts.
- **What we found:** The improved agent met both of our goals against scripted opponents. On new test games, it averaged **1.65** place (1st is best) at **$0.291** per game. A scripted player with no AI model averaged 4.10.
- **What is still unproven:** We can't yet say which part caused the gain. The mid-game check changed the plan as intended, but we haven't shown that it wins more games. We also haven't run the base system on the same 25 games.

## Introduction

Teamfight Tactics (TFT) is an eight-player strategy game. Each round opens with a 30-second planning phase. Players buy and sell characters (called units), refresh the shop, level up, equip items and place units on a hex board. Then the boards fight automatically.

A game lasts about 30 to 40 rounds, and a player's result is their final place, from 1st to 8th. Roughly 10 to 15 big decisions shape a game, such as which team to build, when to level and when to spend gold. Hundreds of small actions carry those decisions out.

**The problem.** A reasoning model can plan a game, but it is too slow to take every action within 30 seconds. A fast model can act in time, but it has no long-term plan. SysTFT splits the job between two models that share a written notebook, called the **ledger**:

- **Sol**, a slow reasoning model, writes the game plan at a few key rounds.
- **Jev**, a fast model, takes every action in every round by following that plan.

**The finding that motivated this study.** Sol trusted a weak ranking and stuck with it.

Sol's reference sheet ranked teams by how well they did in practice games. One team, called Brambleback, looked like the best choice, but its score came from only **two** games. Sol kept choosing it, even when its main unit wasn't getting stronger.

| What we saw | Number |
|---|---|
| Brambleback's score from two practice games | 3.50 average place, 100% top four |
| Brambleback's score from ten practice games | 5.10 average place |
| Games where Sol named Brambleback in its plan | 19 of 20 |
| Games that ended with Brambleback still the main unit | 8 of 20 |
| Average place in those 8 games | **5.38** |

These were 20 check games on fixed development seeds, run before this study began. On those seeds, the base system averaged **4.60** place. The best scripted player also averaged 4.60, so the two-model system was not yet doing better than hand-written rules.

**Questions.**

1. Compared with the base system, how much better does the agent place after we add extra information and new strategies?
2. Which additions help the most?

**Hypotheses.**

1. With these additions, the agent will place better than the base system at about the same cost.
2. General strategy advice will help more than lists of strong teams, because weak data in those lists can mislead the planner.
3. Asking the planner to rethink its main unit (the "carry") mid-game will help it drop a unit that isn't getting stronger, and so place better.

**Target.** On 25 held-out games, the improved agent should average a **place of 3.5 or better** at a **mean cost of $0.40 or less per game**. The scripted player (S2) plays the same games for comparison.

## Key terms

**Game terms**

| Term | Plain meaning |
|---|---|
| Unit | A character you buy and put on your board |
| Team (or "comp") | The set of units a player builds around |
| Carry | The main unit the team is built around |
| 1-star, 2-star | A unit's upgrade level. Three copies combine into the next level |
| Level | How many units you can field. Buying XP raises it |
| Round "4-1" | Stage 4, round 1, about the middle of a game. "4-5" is four rounds later |
| HP | A player's health. At zero, the player is out |
| Roll | Pay gold to see new units in the shop |
| Trait | A bonus for fielding units of the same type |
| Component | A basic item. Two components combine into a full item |
| Augment | A bonus a player picks during the game |
| Carousel | A round where players take turns picking a unit that holds an item |
| Contested | Another player wants the same unit. All players share one supply |
| Place | Final rank, 1st to 8th. **Lower is better** |

**Study terms**

| Term | Plain meaning |
|---|---|
| Base system | The Sol and Jev agent before this study's changes (also "arm A" in the code) |
| Scripted player (S2) | Plays by fixed rules, with no AI model. It costs nothing |
| Seed | A number that sets up the random parts of a game, so versions can be compared |
| Development games | Games used while building the agent |
| Held-out games | Games saved for the final test |
| Reference sheet | The notes Sol reads when it writes a plan |
| Carry checkpoint | A check at 4-1. If the planned carry is missing or still 1-star, Sol is asked to rethink it |
| Simulator | The program that runs our copy of the game |
| 95% range | How far an average could move by luck, worked out from our own games. [More below](#setup-held-fixed-across-every-version) |

## Related work

**Wei et al. (2026)**, *Agentic Reasoning for Large Language Models*, is the course survey. Its foundational-reasoning chapter contrasts fast, reactive planning with slow, deliberate planning, and asks when an agent should spend expensive reasoning. It cites Saha et al. as an example ([p. 12](https://arxiv.org/pdf/2601.12538#page=12)).

**Saha et al. (ICLR 2025)**, *System-1.x: Learning to Balance Fast and Slow Planning with Language Models*, trains a controller that splits a planning problem into subgoals. Hard subgoals go to a slow System-2 planner that searches explicitly, and easy ones go to a fast System-1 planner.

On their maze task, the hybrid produced 70.4% valid plans while exploring 13.6 states on average. At the same budget, the fast planner alone reached 48.7% and the slow planner alone 37.2% ([Sections 3–4 and Table 3](https://proceedings.iclr.cc/paper_files/paper/2025/file/605e59e78284907aa4fce5280838def3-Paper-Conference.pdf)). The finding we draw on: **sending only the hard parts of a problem to the slow planner beats using either planner alone at the same cost.**

**How SysTFT maps onto it.** Jev plays the fast System-1 role and takes every action. Sol plays the slow System-2 role and writes the plans. Trigger rounds play the controller's role: they decide when Sol is called. Our controller is written by hand rather than learned. The change tested here adds one hand-written rule, the carry checkpoint. At 4-1, if the planned carry is missing or still 1-star, the decision goes back to Sol.

**Adapting the measures.** Saha et al. score a plan by whether it is valid and by how many states the planner explored. A TFT game has no single valid plan, so we measure:

- **Task score:** final place, plus how often the agent finishes in the top four.
- **Cost:** tokens and dollars per game.
- **Speed:** real time per game.

Cost and speed replace states explored as the measure of how much slow planning the agent used.

## System

SysTFT plays one seat of TFT with two agents that share a single **ledger**:

- **Jev, the executor**, is a fast decision model. It takes every step of every round: buy, sell, reroll, level, place units, end planning.
- **Sol, the planner**, is a reasoning model. It runs only at trigger rounds and writes the game plan: level and roll targets, target units, carry, item priorities, and when it should be asked to replan.

The two never call each other. Sol writes plans into the ledger and Jev reads the current plan at each step. Jev adds one line per round to the ledger and can raise a flag to ask for a new plan.

![SysTFT architecture. A hand-written trigger controller decides when Sol, the reasoning planner, runs. Sol writes plans to a shared ledger. Jev, the fast executor, reads the plan, takes every action in the simulator, and logs a line per round and an optional replan flag back to the ledger. The change under test adds a 4-1 carry checkpoint to the trigger controller.](assets/architecture.svg)

### What Sol reads: the reference sheet

| Part of the sheet | What it is |
|---|---|
| Rules, data and game mechanics | Units, items, shop odds, gold and HP rules, and what actions do |
| Strategy advice (the "primer") | Rules of thumb from standard play, such as when to save gold and when to level |
| Live-game team list | 12 popular teams copied from TFT stats sites, with scores from real players' games |
| Practice-game team ranking | The same 12 teams, scored by having a scripted player try each one in our simulator |

The first practice-game ranking used two games per team. The corrected one uses ten.

### How a round works

1. **Pick first.** If the round offers an augment or a carousel, Sol picks before anything else.
2. **Plan if needed.** On a trigger round, Sol starts a plan in the background. Trigger rounds are augment rounds, carousel rounds, the first round of each stage, or any round after a replan flag.
3. **Act.** Jev takes steps until it ends planning, reaches 50 actions, or runs out of time.
4. **Log.** After the fight, Jev writes one line to the ledger with HP, gold, level, streak and traits.

The [appendix](#appendix-technical-details) has the full round loop, the other setups and what each run records.

## Environment

### The simulator

The game runs in a copy of the tft_rl simulator with its Set 18 data, at tft_rl commit `df605d0`. The simulator owns the rules, the shared unit supply, the seven scripted opponents, the random seed and the round timer. Each turn, an agent sees the state of the game and a list of legal actions with readable labels, such as `Buy Lux (2g) from shop slot 3`.

### The round timer

Live TFT gives each planning phase a fixed time, but tft_rl was turn based, so SysTFT adds a clock. The planning phase lasts 30 seconds, the long-standing community figure. No Set 18 source gives the real one.

Our clock pauses while the simulator computes, because live TFT applies actions instantly. It keeps running while a model thinks. The [appendix](#the-clock-in-detail) has the details.

### The scripted players

| Scripted player | How it plays | Average place |
|---|---|---|
| S | tft_rl's scripted `STANDARD` strategy | 7.7 to 7.9 with every economy preset |
| S2 | tft_rl's `greedy_action_policy`, the same policy the seven opponents use, with the same `STANDARD` economy plan | 4.6 on the check seeds |

S2 is stronger, so it is the baseline worth beating. Both play through the same adapter as the agents and record the same data, so the same tools read every version.

### Known limits of the simulator

- Seven of Set 18's 35 traits miss tft_rl's pinned migration check.
- Level 11, summons and native PvE still have coverage gaps.
- 169 augments have no modelled effect beyond their stats.
- The simulator's per-action checks make a scripted eight-seat game take about an hour.

## Experiments

### Harness choice

We built one shared harness around the tft_rl Set 18 simulator instead of extending either partner's course coding agent. The question is about play under a round timer, and tft_rl already provided what it needs: seeded games, a list of legal actions, scripted opponents, and scripted players to use as baselines.

SysTFT adds the round timer, the two-model ledger, tracing and the evaluation scripts (see [System](#system) and [Environment](#environment)). The [work split](split-plan.md) records who built which part.

### Setup held fixed across every version

This table describes Phases 1 and 2. Phase 3 keeps the models, prompts, clock and score but fills all eight seats with agents.

| Setting | Value |
|---|---|
| Seat | One agent seat against seven scripted opponents |
| Planner | Sol (GPT-6.1 Sol, medium reasoning effort, 16k max output tokens) |
| Executor | Jev 1.14.0 |
| Clock | 30-second planning phase in real time; simulator compute time is paused |
| Task prompts, executor rules, simulator | The same in every version (same prompt and harness hashes recorded in every `result.json`) |
| Score | Final place (1–8, lower is better) and top-four rate |
| Also recorded per game | Real time, tokens and dollar cost by model, plan timing, and whether a 2-star carry was fielded at round 4-5 |

**How we compare versions.**

- **Same-seed pairs.** When we compare two versions, we match games that used the same seed and look at the difference in place.
- **95% range.** To see how much luck matters, we redraw our own results at random 10,000 times and recalculate the average each time. The middle 95% of those averages is the 95% range, shown in square brackets. (This is a percentile bootstrap.)
- **How to read it.** If the range for a *difference* includes zero, we can't tell which version is better.

**Baselines.**

- **Base system:** the same Sol and Jev split on the merged harness at commit `d956e51`, before any of the changes below.
- **S2:** the scripted player. It costs nothing. The weaker scripted player, S, averaged 7.36 over 50 held-out games, so S2 is the baseline worth beating.

**Seeds.** Development used seeds 1010–1019. The final test used the first 25 seeds of the fixed held-out list (`seeds/heldout.txt`, 100000–100024). No model-driven agent played those seeds until the build was frozen.

### Phase 1: changes made on development seeds

Each change was motivated by a failure we saw in recorded games. **The changes build on each other:** version 3 includes everything in versions 1 and 2, and so on. Every version played the same five development seeds (1010, 1012, 1014, 1016, 1018), which is how Jev's budget was kept small.

| Version | What is new | Why | Average place (5 games) | Change from last version |
|---|---|---|---:|---:|
| 0 | Nothing: the base system | Starting point | 4.60 | – |
| 1 | **+ Corrected practice-game ranking:** ten games per team, shown with its uncertainty and described as rough tiers | The two-game ranking overstated Brambleback | 5.20 | 0.60 worse |
| 2 | **+ Carry checkpoint:** at 4-1, if the planned carry is missing or 1-star, ask Sol to rethink it and prefer an upgraded unit it can field now | Carries stayed in the plan without being upgraded | 2.20 | 3.00 better |
| 3 | **+ Use spare components:** before ending a round, equip loose components on fielded units | Components sat unused | 4.00 | 1.80 worse |
| 4 | **+ Level targets:** Sol must budget XP to reach level 8 by 4-2 | After version 3, the agent leveled more slowly than S2 | 2.20 | 1.80 better |
| 5 | **+ Shorter sheet:** drop the fixed list of about 400 augment names; offered augments are still described when picked | Smaller, faster prompt | 1.80 | 0.40 better |

**Why the averages go up and down.** Each average comes from only five games, so luck moves it a lot. A swing of about ±1.5 places is within the noise. The table shows the order of the changes, not the size of each one's effect. For example, version 3 placed worse even though its change did what it was meant to do and emptied the bag of spare components.

We selected version 5 ([`configs/arm_a_knowledge.toml`](https://github.com/zyang310/SysTFT/blob/main/configs/arm_a_knowledge.toml)). We then ran it without changes on the other five development seeds to confirm it.

### Phase 2: held-out test of the planner's reference sheet

We froze version 5 and called it the **full version**. We ran it, four cut-down versions and S2 on the 25 held-out seeds. The versions differ only in which parts of the reference sheet Sol sees ([profiles](https://github.com/zyang310/SysTFT/tree/main/configs/knowledge_ablation)).

| Version | Strategy advice | Live-game team list | Practice-game ranking | Name in code |
|---|:---:|:---:|:---:|---|
| **Full version** | ✓ | ✓ | ✓ | K-full |
| No live-game list | ✓ | – | ✓ | K-sim-only |
| No team lists | ✓ | – | – | K-no-meta |
| No strategy advice | – | ✓ | ✓ | K-no-primer |
| No advice or lists | – | – | – | K-min |

Every version keeps the rules, data and game mechanics. "Team lists" means the live-game list and the practice-game ranking together.

The paid runs had a Jev spending ceiling of $11 and would also stop on any provider limit. The five versions took turns by seed, in batches of five seeds.

### Phase 3: the checkpoint in eight-agent lobbies

Adding the carry checkpoint gave the biggest jump in Phase 1, but that was one five-game sample. To test the checkpoint by itself, we ran games (lobbies) where all eight seats are agents:

- Four seats use the **full version**.
- Four seats use the **no-checkpoint version**. It is identical except that `replan_missing_carry` is off ([config](https://github.com/zyang310/SysTFT/blob/main/configs/lobby/k-no-checkpoint.toml)).

Shops roll in seat order, so the seat order alternated between `KNKNKNKN` and `NKNKNKNK` by lobby (K is full, N is no-checkpoint). Every seat ran on the same 30-second clock.

Each lobby gives one number: the full version's average place minus the no-checkpoint version's. The eight places always sum to 36, so a negative number favors the checkpoint. The 95% range redraws lobbies 10,000 times.

The number of lobbies was set by a $7.00 Jev budget after a one-lobby pilot, which allowed 13 attempts. Every attempt is kept, including simulator failures, with no reruns.

We also expected the checkpoint to help more when other seats want the same carry. We tested that as a smaller side question ([protocol](dev2/decisions.md#d-84-isolate-the-4-1-carry-checkpoint-in-eight-agent-lobbies)).

## Results

### Development

| Games | Our agent (version 5) | Compared with |
|---|---|---|
| Five pilot seeds | 1, 1, 3, 3, 1 (average 1.80) | Base system: 8, 6, 1, 7, 1 (average 4.60) |
| Five confirmation seeds | Won every game | – |
| All ten development seeds | Average **1.40** at $0.27 per game | S2: average **5.30** |

On the five pilot seeds, the agent placed 2.8 places better than the base system. On all ten seeds, the difference from S2 was −3.90 places (95% range −4.90 to −3.00).

These numbers include the seeds used to choose the build, so they overstate it. The held-out run below is the real test.

### Held-out: the target

| Version | Average place [95% range] | Top four | Cost per game |
|---|---:|---:|---:|
| **Full version** | **1.65** [1.09, 2.39] | 91% | **$0.291** |
| No live-game list | 1.68 [1.18, 2.32] | 91% | $0.276 |
| No team lists | 1.88 [1.44, 2.40] | 96% | $0.288 |
| No advice or lists | 2.29 [1.58, 3.08] | 79% | $0.274 |
| No strategy advice | 2.77 [2.09, 3.55] | 82% | $0.261 |
| Scripted player (S2) | 4.10 [3.19, 5.00] | 57% | $0 |

![Average place for each version on held-out games, with 95% ranges. All five model-driven versions average better than the 3.5 target, from the full version at 1.65 to no strategy advice at 2.77. The scripted player S2 averages 4.10.](assets/heldout-placement.svg)

**Place target met.** The full version won 18 of its 23 finished games and averaged 1.65. On the 20 seeds where both it and S2 finished, it placed **2.35 places better** (95% range 1.40 to 3.35). Two of its games ended in simulator errors. Counting both as 8th place still gives a 25-seed average of **2.16**, under the 3.5 target.

**Cost target met on average, but not for every game.** The full version averaged **$0.291 per game**, under $0.40. One game cost $0.412.

- **Sol** accounts for three quarters of the cost: $0.218 per game for about 166k input and 11k output tokens.
- **Jev** reads about 1.7M input tokens per game but costs only $0.073. All 125 model-driven held-out games used $8.84 of Jev credit.

![Cost per game against average place. All five model-driven versions cost between $0.26 and $0.29 per game and fall inside the region that meets both targets. The scripted player S2 costs nothing and averages 4.10.](assets/heldout-cost.svg)

**Other measures from the same games:**

| Version | Games finished | 2-star carry fielded at 4-5 | Minutes per game |
|---|---:|---:|---:|
| **Full version** | 23 / 25 | 20 / 23 | 8.8 |
| No live-game list | 22 / 25 | 17 / 22 | 8.3 |
| No team lists | 25 / 25 | 24 / 25 | 8.6 |
| No advice or lists | 24 / 25 | 17 / 24 | 8.4 |
| No strategy advice | 22 / 25 | 14 / 22 | 8.3 |
| Scripted player (S2) | 21 / 25 | — | 5.2 |

**Time.** The full version's games take 8.8 minutes against S2's 5.2, because the agent uses its planning time and the scripted player acts instantly. Sol wrote 10.8 plans per game, and a full plan typically took 21 s (the median). If a plan for the current round is still on its way, the round waits for it, but never past its 30 s deadline. That came to about 145 s of waiting per game. 13% of plans still missed the round they were meant for.

### Held-out: which parts of the sheet matter

A positive number means the first version placed worse. The number of paired seeds is in parentheses.

| Comparison | Difference in places | 95% range | What it means |
|---|---:|---:|---|
| No strategy advice vs. full version (21) | +1.10 | [+0.24, +2.00] | Removing the advice hurt |
| No advice or lists vs. full version (23) | +0.65 | [−0.30, +1.70] | Unclear |
| No live-game list vs. full version (21) | −0.05 | [−0.67, +0.57] | No detectable effect of the live-game list |
| No live-game list vs. no team lists (22) | −0.18 | [−0.86, +0.50] | No detectable effect of the practice-game ranking |
| No team lists vs. no advice or lists (24) | −0.46 | [−1.46, +0.50] | Effect of the advice without team lists: unclear |

Every version beat S2. The gains ranged from 1.58 places (no strategy advice) to 2.63 places (no live-game list), and every 95% range excludes zero. The [full comparison table](results/knowledge-heldout.md) lists all 11 comparisons, using the names in the code.

**How Sol used the team lists.** For each game we compared the plan at 4-5 with the 12 listed teams. A match means the same carry and at least two other shared units.

- **The full version never followed a listed team (0 of 23 games).** It built around carries it owned and could upgrade. One unit, Sivir, appeared as a carry in 9 games, and 32 different carries appeared across 23 games.
- **Without strategy advice, the agent followed a listed team in 11 of 22 games.** The most common were the teams called Brawler Rengar and Juggernaut Ashe.

**Carries left unupgraded.** We counted games where the same listed carry stayed in the plan while still below 2 stars at both 4-1 and 4-5.

| Version | Games |
|---|---:|
| Full version | 0 of 23 |
| No team lists | 0 of 25 |
| No live-game list | 2 of 22 |
| No strategy advice | 2 of 22 |
| No advice or lists | 3 of 24 |

### Failures

Of 150 scheduled held-out games, 137 finished and 13 ended in simulator errors: 9 "Fishbones" errors and 4 artifact-inventory errors. They are kept in the record, not rerun.

Seed 100017 failed in S2 and in four of the five model versions. Replays reproduced all four S2 errors with the same settings, so these are repeatable simulator bugs and not model failures. Each comparison uses the seeds where both sides finished.

### Example game: the carry checkpoint at work

**In short:** Sol's planned carry, Aphelios, was still weak at the checkpoint. Sol switched to a stronger unit it already owned, Xayah, and the agent won.

This is held-out seed 100005 with the full version, taken from the game's ledger. Sol's plans are numbered as versions. Stars show upgrade level, and the names after the arrows are items.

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

1. **Before the checkpoint,** Sol's plan named Aphelios, but Aphelios was still 1-star going into stage 4.
2. **At the checkpoint,** Sol was given that fact. It moved the carry items onto Xayah, a unit it already held at 2 stars.
3. **In the same stage,** Jev carried out the new plan. At 4-5 the board held a 2-star Xayah with all its items, and the seat still had 74 HP.
4. **Later,** Sol moved the carry back to Aphelios at 5-1, and the seat went on to win.

The base system would not have asked Sol to reconsider at this point. This is the "named but never upgraded" pattern from the introduction.

### Eight-seat lobby

Four seats used the full version and four used the no-checkpoint version. Eleven of 13 lobbies completed. The full version minus the no-checkpoint version averaged **+0.18 places** (95% range **−0.82 to +1.18**). Negative numbers favor the checkpoint. The full version led in five lobbies and trailed in six.

![Per-lobby difference between full-version and no-checkpoint seats. The eleven differences spread from −2.5 to +2.5 places. The average is +0.18 with a 95% range from −0.82 to +1.18, which includes zero.](assets/lobby-checkpoint.svg)

**The checkpoint does what it was built to do.** It fired six times, and each time the planned carry changed on time. More full-version seats reached 4-5 with an upgraded carry:

| Measure (completed lobbies) | Full version | No checkpoint |
|---|---:|---:|
| Seats | 44 | 44 |
| Average place | 4.59 | 4.41 |
| Times the checkpoint fired / on-time carry changes | 6 / 6 | 0 / 0 |
| 2-star planned carry fielded at 4-5 | 38 / 41 | 31 / 40 |
| Same listed carry still below 2 stars at 4-1 and 4-5 | 1 / 41 | 4 / 40 |
| Average HP at end of 4-2 | 52.5 | 53.3 |
| Average level at end of 4-2 / 4-5 | 7.68 / 7.86 | 7.64 / 7.81 |

**A better place is not confirmed.** The 95% range includes zero, and the average leans slightly against the full version. The checkpoint fired in only 6 of 44 full-version seats, so any effect on those seats is spread thin across the whole group. With 11 lobbies, only a large effect would have shown up. The study can't rule out a modest effect in either direction.

**Contested carries went the opposite way from what we expected.** The full version did worse when another seat had planned or fielded the same carry (+0.54 places) than when no seat had (−1.18). In the seven lobbies with both cases, the gap was +2.24 places (95% range +0.57 to +4.10). This is only a side result. Carries and contesting arise during play, so the split also reflects which carries seats happened to choose.

**Time and cost.** A lobby took 15.6 minutes on average (13.3 to 19.2) and cost $0.27 per seat. Replanning adds delay:

- **Plans that missed their round:** 81 of 463 for the full version, 69 of 449 without the checkpoint.
- **Rounds held twice by the same-round replan problem in [BUGS #23](https://github.com/zyang310/SysTFT/blob/main/BUGS.md#23-a-replan-raised-as-a-round-opens-queues-behind-that-rounds-plan-and-holds-the-round-a-second-time):** 58 against 49.

Two lobbies (seeds 200003 and 200009) ended in the known artifact-inventory error. [Results, contesting and trace](results/lobby-checkpoint.md)

## Discussion

### What the evidence supports

- **The improved agent beats the scripted player on held-out games.** The full version placed 2.35 places better than S2 on paired held-out seeds. It met the place target even when its two failed games are counted as 8th, and it stayed under the average cost target. The held-out average (1.65) is close to the development average (1.40), so choosing the build on development seeds inflated it only slightly.
- **The team lists were not where the gain came from.** Removing the live-game list or the practice-game ranking made no detectable difference. The full version never followed a listed team. Sol mostly used the sheet for rules and economy, and chose its carry from what it held. This fits the original failure: a ranking can mislead more than it helps.
- **The 4-1 checkpoint reliably changes the carry plan.** This is the System-1.x idea at small scale: send one hard decision back to Sol when the carry stalls. In the eight-agent lobbies the carry changed on time every time the check fired, and full-version seats more often fielded an upgraded carry at 4-5 (38 of 41 against 31 of 40). [Lobby study](results/lobby-checkpoint.md)

### What remains uncertain

**How much each part of the sheet contributes.** This is not settled, for three reasons:

- Removing only the strategy advice did worse (2.77) than removing the advice and both team lists together (2.29). Removing more information should not help, so this order suggests noise.
- The 95% range for no advice or lists against the full version includes zero.
- The range for removing the advice, [+0.24, +2.00], is one of 11 comparisons with no correction for making many comparisons. A correction would likely bring it across zero.

Our reading is that **the sheet as a whole probably helps, and the strategy advice is the most likely source**, but this study can't establish which part matters. One possible reason, not tested: the advice tells Sol to adapt to its shop and items. Without it, Sol followed listed teams twice as often.

**Whether the checkpoint improves place.** The move from 5.20 to 2.20 in Phase 1 came from one five-game sample, with the ±1.5-place noise noted above. In the eight-agent lobbies, the full version minus the no-checkpoint version was +0.18 places (95% range −0.82 to +1.18).

The checkpoint fired in only 6 of 44 full-version seats, so the lobby study could detect only a large effect. The contested-carry result also went against what we expected. The checkpoint changes Sol's decisions as intended, but we have not shown that those decisions win more games.

**How far apart the versions really are.** At 1.65 against scripted opponents, the agent can't improve much further, which squeezes the gaps between versions. Twenty-five seeds are enough to separate the agent from S2 but not the cut-down versions from each other.

### Limitations

- **No held-out run of the base system.** The comparison with it (4.60 → 1.80 on the same five seeds) uses development seeds only. On held-out seeds the agent is compared with S2. The fair next step is the base system on the same 25 held-out seeds.
- **Opponent mix.** Phase 2 used seven scripted opponents. Phase 3 used one fixed mix of four full-version and four no-checkpoint seats. Place depends on the other seats, and the order in which seats run can change the shared unit supply and random draws. The lobby sample is small and tells us about this particular mix. Both artifact-inventory failures occurred under the odd seat order, leaving seven even and four odd orders among completed lobbies.
- **One simulator version and one model pair.** The study used Set 18 in tft_rl at a single commit, with Sol as planner and Jev as executor. Sol in both roles (arm B) and Jev in both roles (arm C) exist in the harness but were not run in this study. So this study can't separate the planner/executor split itself from the changes made to it.
- **Simulator errors.** 13 of 150 games failed for reasons unrelated to the models. One seed failed in nearly every version. Leaving out unfinished pairs and the worst-case check keep the main claim, but the missing seeds are not missing at random.
- **The rule for calling Sol is hand-written.** Saha et al. learn when to call the slow planner. Our controller is a small set of hand-written triggers, so the comparison to their result is only by analogy.
- **Costs are computed at configured per-token prices,** not taken from invoices.

### Will it apply elsewhere?

The pattern most likely to carry over is not specific to TFT: **let the fast model act, and send a small number of high-stakes checks back to the slow model at fixed points, with the concrete fact that triggered them.** This matters for any agent that commits to a long-term plan under time pressure.

Our evidence shows such a check changes the slow model's decision when intended. It does not yet show that the changed decisions improve outcomes.

The finding that a ranking misled the agent is a warning for agents that look up reference knowledge. Thin evidence presented as a ranking was treated as fact.

### Next steps

1. Run the base system on the same 25 held-out seeds, so the change is compared with it where it counts. Arms B and C belong on the same seeds too.
2. Fix the simulator's Fishbones and artifact-inventory errors using development seeds, then repeat on fresh seeds.
3. Test the checkpoint with more lobbies.
   - Make it fire more often, with a looser condition or by forcing a rethink at 4-1.
   - Vary the opponent mix. About $0.52 of the lobby study's Jev budget remains, so this needs a new budget.
   - Test the cut-down versions against model-driven opponents to see whether the gaps in place widen.
4. Test the strategy advice directly, with a version that has only mechanics removed and a version with only the live-game list. Use more seeds or correct for making many comparisons.
5. Replace the hand-written trigger with a learned or model-scored one, as in System-1.x, and compare the number of Sol calls against place.

### Reproducing

Commands, seeds and configs are in the [README](https://github.com/zyang310/SysTFT/blob/main/README.md#reproduce-the-knowledge-ablation). Totals: [held-out results](results/knowledge-heldout.md), [per-game held-out data](results/knowledge-heldout.json) and [development results](results/knowledge-dev.json). Design decisions D-76 to D-83 are in the [decision log](dev2/decisions.md#d-76-show-sampling-uncertainty-in-the-simulator-comp-table). The results charts on this page are rebuilt with `python scripts/build_figures.py`.

## Appendix: technical details

This part is for readers who want to see how the system is built. The results above don't depend on reading it.

### The round loop in detail

`systft/runner.py: run_game` plays one game. Each round:

1. **Offers first.** On an augment or carousel round, Sol picks before anything else, because a pick still pending when time runs out takes the first option.
2. **Trigger.** On a trigger round (augment rounds, carousel rounds, each stage's first round, or after a replan flag), the runner starts Sol's `plan` call in the background. Only one plan call runs at a time; a trigger that fires while Sol is still busy is recorded as skipped.
3. **Steps.** Jev takes steps until it ends planning, the action cap (50) is reached, or the round's time runs out. Each step reads the newest state, the legal actions and the ledger, and returns one action or a short batch. When Sol's plan lands mid-round, the next step uses it.
4. **Deadline.** The simulator checks its timer only when an action arrives. If the deadline passes while a model is still thinking, the runner sends the one action that closes the round, and a reply that arrives later is discarded.
5. **Round line.** After the fight, Jev's round line (a fixed template: HP, gold, level, streak, traits) goes into the ledger.

A model error never ends a game: the agents retry, then fall back (Jev to ending planning, Sol to keeping the previous plan), and every fallback is traced.

### Setups are configuration files

An arm file in `configs/` names the model and prompt for each role, the agent seats and the clock. The roles, prompts and ledger are the same in every arm, so arms differ only in which model fills which role.

| Arm | Planner | Executor |
|---|---|---|
| A | Sol | Jev |
| B | Sol | Sol |
| C | Jev | Jev |
| S | Scripted strategy in the seat, with no model at all | – |

### What each run records

Every model call, action, pick, plan, trigger and timeout is one JSON line in the game's `trace.jsonl`, with the round, the seconds left and the wall time. Jev as executor and the scripted seat also record the board at the start of planning and the board that fought; Sol as executor (arm B) records only the latter. `result.json` holds the placement, rounds played, costs, and the hashes of the code, prompts and config. The prompts hash is how the held-out runs are checked against the frozen prompts.

The harness also includes an MCP tool server (`systft/tools.py`) that exposes the environment and ledger with a separate tool list per role. The experiment runs don't use it: the runner passes state and legal actions to the agents directly.

### State, actions and batches

The harness never imports the simulator directly: `systft/env/tft.py` adapts it to a small interface (`reset`, `state`, `legal_actions`, `act`, `offers`, `close_round`), and a three-round mock implements the same interface for tests.

- **State** is a JSON object: round, seconds and actions left, HP, gold, level, XP, streak, shop, bench, board with hexes, items, active traits, opponents' HP and level, and any pending offer.
- **Actions** are listed with readable labels, such as `Buy Lux (2g) from shop slot 3`. The adapter adds one composite action, `AUTO_PLACE`, which fields the strongest bench units using tft_rl's own placement rule, because models handle hex coordinates poorly. It is sent as ordinary select and place actions, so it costs time and counts against the action cap like any other.
- **Batches** apply in order and stop at the end of the phase, the end of the game, or the first illegal action.

### The clock in detail

The clock has three modes:

| Mode | Time passes when | Use |
|---|---|---|
| `wall` | real seconds pass, including model latency | the timed arms |
| `wall-paused` | real seconds pass, except during model calls | the untimed control |
| `sim` | an action is charged a fixed cost | the scripted arm and tests; reproducible |

**Simulator time is not agent time.** By stage 4 the simulator takes about 0.8 s to apply an action and 0.8 s to list the legal actions. In live TFT both are instant. Counting them against the agent cut 36 rounds short in 20 arm A games even though Jev's own calls in those rounds added up to about 3 s. The wall clock therefore pauses while the simulator computes. The deadline is still checked at the moment an action arrives.

### How the scripted players are recorded

They play through the same adapter and the same trace format as the agent arms: one action event per action, a label for each, and the boards each round. Rounds are counted as planning phases for every arm.

### Several agent seats

`systft/env/multi.py` puts up to eight agent seats in one game. Every agent seat's planning phase opens at the same time, each on its own clock, and the round's fights run once the last agent seat has ended planning. Seats think in parallel but act one batch at a time on the shared game.

Shops are still rolled in seat order, and the carousel is still drafted one seat at a time in HP order.

With a single agent seat, a lobby plays exactly the same game as the single-seat adapter. Scripted two-seat and eight-seat games ran to a placement for every seat. Thirteen live lobbies of eight Sol+Jev seats were run for the checkpoint study ([Phase 3](#phase-3-the-checkpoint-in-eight-agent-lobbies)); a full lobby costs about eight times the tokens of a one-seat game.

### Blinded replays

For human ratings, `systft/replay.py` turns a game into a round-by-round text replay: the board and shop at the start of each round, the executor's actions, the picks, optionally the plans, and the board that fought.

The replay uses only an allow-list of fields, so the arm, model names, costs, token counts, latency, timing and hashes never appear, and model-written text is checked for identifying names. Each game gets a random ID; a separate key maps IDs back to games. A batch whose games record different kinds of information is refused, because that alone would reveal the arm. Leaving the plans out makes the scripted seat and the agent arms comparable.

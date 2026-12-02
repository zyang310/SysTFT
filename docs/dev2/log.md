# Dev 2 log

The newest entry goes at the top. Each entry gives the date, the branch, what was done, test results, decisions made or changed, and anything that changes the plan.

---

## 2026-11-30 · Eight-seat carry checkpoint study

**Branch** `study/lobby-checkpoint`. The fake-model dry run validated both conditions in one lobby and found four checkpoint triggers in K-full and zero in the control. Each paid lobby used four seats per condition, alternating their seat positions by seed. [Protocol](decisions.md#d-84-isolate-the-4-1-carry-checkpoint-in-eight-agent-lobbies)

Eleven of 13 lobbies completed. The known artifact inventory error ended seeds 200003 and 200009. The mean K-full minus control placement difference was +0.18 places (95% lobby-bootstrap CI −0.82 to +1.18). K-full led in five lobbies and trailed in six. The interval spans zero, so the placement benefit suggested by the five-seed dev pilot remains unconfirmed in this lobby mix. Traces recorded Jev $6.4797 and Sol $21.8346. [Results and raw runs](../results/lobby-checkpoint.md) · [D-85](decisions.md#d-85-measure-the-carry-checkpoint-in-eight-agent-lobbies)

**Verification.** The full suite passed all 314 tests, including the slow simulator cases. The cheat-sheet check passed. Ruff passed when excluding the two previous knowledge-ablation archives, which have eight pre-existing lint violations. The archive scan found no credentials, gateway URLs or home-directory paths in the 340 run files.

---

## 2026-11-30 · COMP 590H final project evidence

### Question, hypothesis and target

Which parts of Sol's reference improve placement in the timed TFT simulator? The ablation keeps Sol, Jev and the harness fixed. It varies the strategy primer, live-meta lineups and simulator results table. The hypothesis assigns most of the gain to the primer and mechanics, anticipates a smaller benefit from comp tables, and predicts that weak table evidence can lock Sol into an unupgraded carry. The target for the full build is mean placement at or below 3.5 and mean cost at or below $0.40 per held-out game. S2 is the paired benchmark. [Study decisions](decisions.md#d-82-freeze-the-planner-sheet-experiment-for-25-held-out-seeds)

### Research basis and harness choice

Wei et al. discuss fast reactive and slow deliberate planning in the foundational reasoning chapter, citing Saha et al. as reference 128. Saha et al. train a controller to assign difficult subgoals to explicit search and easy subgoals to a faster planner. Their maze experiment reports 70.4% valid plans at 13.6 explored states on average, versus 48.7% for the fast planner and 37.2% for the slow planner at that comparison budget. The published paper is ICLR 2025 and the first preprint appeared in 2024. [Wei et al., page 12](https://arxiv.org/pdf/2601.12538#page=12) · [Saha et al., Sections 3–4 and Table 3](https://proceedings.iclr.cc/paper_files/paper/2025/file/605e59e78284907aa4fce5280838def3-Paper-Conference.pdf)

SysTFT applies that allocation idea at runtime. Sol chooses the comp, economy and pivots at stage boundaries and replans. Jev handles frequent legal actions through their shared ledger. The 4-1 checkpoint routes the decision back to Sol if the current carry is absent or unupgraded. The project uses the existing SysTFT harness around the Set 18 `tft_rl` simulator because it already exposes a seeded lobby, legal actions, round deadlines and matching scripted controls. The split-plan records the collaborators' work on the adapter, ledger, clients and evaluation. The paper's validity and state-search measures are adapted to final placement, elapsed time, tokens and configured dollar cost for complete competitive games. [Harness design](../original-approach.md) · [Work split](../split-plan.md)

### Baseline and development evidence

- On the historical 20-seed check, the resynced Arm A and scripted S2 each averaged 4.60. The actionable-plan branch with plan holds averaged 3.80. The 20-seed data include the historical check folders and should stay separate from the 25 held-out games. [D-72](decisions.md#d-72-hold-a-round-open-only-while-its-plan-is-on-its-way)
- The original table used two games per lineup. The ten-seed simulator sweep moved Brambleback from 3.50 to 5.10 mean placement (SE 0.57). Eight historical check-hold runs ended with it as their planned carry and averaged 5.38. [Table correction and provenance](decisions.md#d-76-show-sampling-uncertainty-in-the-simulator-comp-table)
- The five paired pilot means were 4.60 for the merged control, 5.20 after the corrected table, 2.20 with the carry checkpoint, 4.00 with the component pass, 2.20 with explicit level targets, and 1.80 after trimming static augment names. The shorter sheet used 15.7% fewer full-plan input tokens. The selected build won five further dev games. Across the ten dev seeds it placed 1.40 versus S2's 5.30 and averaged $0.27 per game. [Development metrics and per-seed placements](../results/knowledge-dev.json) · [D-76 through D-81](decisions.md#d-76-show-sampling-uncertainty-in-the-simulator-comp-table)

### Execution trace for the write-up and talk

In dev seed 1010, the carry-checkpoint run logs a `carry_pivot` trigger in 3-7 for the upcoming 4-1 phase. The reason records that Karma is absent from both board and bench. The new plan reached the ledger in 4-1 and chose Cassiopeia. At 4-5 the board included Cassiopeia at two stars and the player had 41 HP. That run finished fourth. The preceding table-only run on the same seed finished eighth. This is an illustration of the trigger and the ledger handoff. Use the pilot aggregate for effect size. The full example is `runs/knowledge-ablation-dev/02-carry-pivot/arm_a/1010/trace.jsonl` with its ledger and result alongside it.

In the held-out study, K-full seed 100005 was the first completed seed with a carry change after the 4-1 checkpoint. At 3-7 it reported Aphelios at one star. The 4-1 plan named Xayah. At 4-5, the board showed a two-star Xayah holding Infinity Edge, Void Staff and Guinsoo's Rageblade, with 74 player HP. The seat finished first. The original records are `runs/knowledge-ablation-heldout/arm_k-full/100005/trace.jsonl`, `ledger.md` and `result.json`. [Held-out trace and aggregate results](../results/knowledge-heldout.md#held-out-trace-example)

### Evaluation record and deliverables

| Assignment requirement | Evidence |
| --- | --- |
| Repository, tasks, scoring and controls | [Run instructions](https://github.com/zyang310/SysTFT/blob/main/README.md#reproduce-the-knowledge-ablation), [fixed seeds](https://github.com/zyang310/SysTFT/blob/main/seeds/heldout.txt), [profiles](https://github.com/zyang310/SysTFT/tree/main/configs/knowledge_ablation), and [analysis script](https://github.com/zyang310/SysTFT/blob/main/scripts/analyze_knowledge.py) |
| Per-run success, time, costs, tokens and failure evidence | `runs/knowledge-ablation-heldout/arm_<condition>/<seed>/result.json` and `trace.jsonl`; agent folders also have `ledger.md`. Study hashes, batch logs, and the spending record live in the same run root. |
| Paired results and limitations | [D-82 protocol](decisions.md#d-82-freeze-the-planner-sheet-experiment-for-25-held-out-seeds), [D-83 findings and future work](decisions.md#d-83-held-out-result-for-the-planner-sheet-ablation), [held-out tables](../results/knowledge-heldout.md), and [per-game data](../results/knowledge-heldout.json). Comparisons use available pairs. Results apply to one simulator snapshot, scripted opponents and one Sol/Jev pair. |
| Pages write-up source | [Project draft](../index.md). Use the frozen held-out results and trace excerpt when completing the draft. Publication and the live URL are separate submission steps. |
| Separate presentation deck | Use the question, paper and baseline for the opening, the 4-1 trace for methods, paired results plus cost and time for findings, and the target verdict and limitations for the close. The deck is a separate submission artifact. |

---

## 2026-11-29: Merged D-62 and D-63 into `main`; prompts frozen again (D-64)

**Branch:** `main`.

- Committed the augments in the view (D-62, `4964956`) and merged `feature/play-fixes` (D-63, `7cd1f00`). The only conflicts were the decision and log entries, kept in order.
- Froze the prompts again (D-64): local tag `prompts-frozen-v3` on the commit that records it, `prompts_sha` `fd486bc6475eccf6e6cce44d59342ef516f0b9b3879b3979c2d76ab61a854c0d`. D-60 is superseded; its `v2` tag was never created.
- Still to do before the held-out runs: the 20-seed check (arms A, S and S2) on these prompts, and telling Dev 1 (D-64).

**Tests:** `pytest -m 'not slow'`: all pass. `ruff check`: clean. `build_cheat_sheet.py --check`: fresh.

---

## 2026-11-29: Phase 6, five more D-63 games, and a plan-wait follow-up

**Branch:** `feature/play-fixes`. Not committed.

**Runs:** arm A on the tuning seeds 1000 to 1004 (`runs/fixes/arm_a/100{0..4}`, 2 workers), before the follow-up below.

| Seed | Place | Rounds | Wrong row | Sold | Bench mean | Rerolls with 8+ on bench | Late plans | Cost |
|---|---|---|---|---|---|---|---|---|
| 1000 | 4th | 30 | 0% | 19 | 4.2 | 0 of 43 | 0 of 16 | $0.26 |
| 1001 | 2nd | 41 | 0% | 28 | 3.9 | 9 of 124 | 1 of 16 | $0.32 |
| 1002 | 1st | 32 | 0% | 29 | 3.6 | 2 of 55 | 0 of 11 | $0.22 |
| 1003 | 2nd | 37 | 0% | 29 | 3.8 | 11 of 132 | 2 of 17 | $0.33 |
| 1004 | 1st | 39 | 0% | 30 | 5.3 | 3 of 83 | 4 of 19 | $0.37 |

- Mean placement 2.0, every game top 4. With 148295 and 88888 from the previous entry: mean 2.6 over 7 games (1, 7, 4, 2, 1, 2, 1).
- For context only, since the system differed: the Phase 6 tuning rounds on the same seeds placed 7.8 (`runs/tune1`), 8.0 (`tune2`), 6.2 (`tune3`) and 5.2 (`tune4`), before D-56 to D-59.
- Every game had no game failure, no unit on the wrong row at round end, and a mean bench under 5.5.
- 7 plans were still recorded 1 to 4 rounds late, on carousel and augment rounds. In 1003 at 5-4, the round's plan landed on time, then Jev flagged a replan; the wait counted the plan already in for 5-4 as the answer, and Jev played 5-5 to 5-7 in 3 s before the replan landed.

**Follow-up:** `_PlanWait` now records the ledger's plan count with each request and counts only plans written since (D-63, bug #12). Test added. These five games ran before it.

**Tests:** `pytest -m 'not slow'`: all pass. `ruff check`: clean.

---

## 2026-11-28: Phase 6, fixes from seeds 148295 and 88888 (D-63)

**Branch:** `feature/play-fixes` (worktree `.claude/worktrees/play-fixes`), from `main` `5350765`. Not committed.

**Done:** D-63. The plan wait waits for a plan based on the round that asked and carries into later rounds; open board slots are filled and misplaced units moved without a model call; sell and full-bench notes plus an `executor.md` sell rule; each replan_if condition flagged at most once a stage, and `planner.md` asks for conditions the executor can check now. Bugs #9 to #13 in `BUGS.md`; #14 is new.

**Runs** (arm A, 2 workers). Before: `runs/play/a/arm_a/{148295,88888}` on `main`. After: `runs/fixes/arm_a/{148295,88888}`.

| | 148295 before | 148295 after | 88888 before | 88888 after |
|---|---|---|---|---|
| Placement | 8th | **1st** | 4th | 7th |
| Rounds | 25 | 36 | 31 | 26 |
| Fielded units on the wrong row | 40% | 0% | 26% | 0% |
| Units sold | 1 | 27 | 5 | 23 |
| Bench, mean units | 7.6 | 4.6 | 7.5 | 2.5 |
| Rerolls with 8 or 9 on the bench | 56 of 78 | 17 of 111 | 17 of 30 | 0 of 56 |
| Plans recorded a round or more late | 2 of 12 | 0 of 14 | 6 of 16 | 3 of 13 |
| Replan flags / triggers skipped | 21 / 17 | 4 / 2 | 35 / 29 | 10 / 6 |
| Forced steps (AUTO_PLACE, Select + Move) | none | 14, 3 + 3 | none | 9, 3 + 3 |
| Cost | $0.27 | $0.28 | $0.29 | $0.26 |

- Every problem D-63 targets moved the right way in both games.
- 88888 after placed worse, and the loss isn't one D-63 targets: the games diverge under the wall clock, and in this one Sol held level 6 and a 50g roll floor through stage 3 while HP fell from 66 to 35, then rolled down at 4-1 with 26 HP. Its replan_if ("HP below 50 in stage 4 or later") didn't fire in stage 3. It also fielded duplicate 2-stars (bug #14).
- Two games per side can't show whether placements improved; they show the fixes work as built.
- The `prompts/` edits change `prompts_sha`, which D-60 froze. Merging needs the freeze redone (D-63's last point).

**Tests:** `pytest -m 'not slow'`: all pass, 7 new. `ruff check`: clean. `build_cheat_sheet.py --check`: fresh.

---

## 2026-11-28: Augments in the game view (D-62)

**Branch:** `main`.

**Done:** both planners record an `offer` event before each pick, and `summarize` accepts it. `scripts/view_game.py` names Sol's picks from it, and arm S picks from their decision labels, and the page has an **Augments** card. The `board` and `offer` kinds are listed in `systft/tracing.py`'s docstring.

**Checked:** an arm S game (seed 3, scratch folder) shows Latent Forge (2-1), Backup Dancers (3-2) and Final Ascension (4-2). Not yet seen on an agent game, which needs an arm A run.

**Tests:** `pytest -m 'not slow'`: 231 passed. `ruff check`: clean.

---

## 2026-11-28: Merged the live view into `main` (D-61)

**Branch:** `main`. Merged `feature/live-view`.

- The live view's decision is D-61; its references in `scripts/view_game.py` and `systft/agents.py` were renumbered. D-56 on `main` is the plan hold.
- `systft/agents.py`: both executors keep D-56's `_start_round()` and plan wait, and call `snapshot()` right after `_start_round()`. `snapshot()` writes the round's `start` board, so the separate start emit in `DecisionExecutor._step` was dropped.
- Step snapshots only write to the trace, so the D-60 freeze (`prompts/`, `[agents]`) is unchanged.

---

## 2026-11-28: Phase 6, live view of a game (D-61)

**Branch:** `feature/live-view`, from `main` at `7267ff1`.

**Done:**
- Step snapshots from both executors.
- `scripts/view_game.py`: `game_data()` for a game still being played, a **Now** phase, a `live_server()` on 127.0.0.1 with `/data?v=`, and a page that polls, follows the newest round and shows a live badge.
- `systft play ... --watch` and `systft view ... --live [--port]`. README and D-61.

**Checked:** an arm S game (seed 149905, played into a scratch folder) was watched through the live server in headless Chrome. The page went from "Waiting for the first round's board" to following round 3-1 with units on real engine hexes, then to "finished · placement 7". `play s 7 --watch` played to the end and wrote `view.html`. Not checked yet: an arm A game under `--watch`, where the Now board should change within a round (about $0.15).

**Tests:** `pytest` (including slow): all passed after Step 1. `pytest -m 'not slow'`: 177 passed after Step 4. `ruff check`: clean.

**Merged `main` (`1d56b42`):** `scripts/run.py` takes `main`'s version. Dev 1's `run_scripted` already records arm S boards and action labels, so this branch's `play_scripted` snapshots were dropped. The live-view decision was D-56 there; it is D-61 on `main`, after D-56 to D-60.

---

## 2026-11-28: Merged Dev 1's `main`; prompts frozen again (D-60)

**Branch:** `main`. Merged `origin/main` (`1d56b42`, Dev 1's scripted seat, multi-seat lobby, replay export, arm S2 and the D-54 freeze) into the local `main` that had D-55 to D-58.

- **Renumbered:** the local D-55 to D-58 are now D-56 to D-59, because Dev 1's D-54 and D-55 were already on `origin/main`. Every reference in code, configs, `prompts/strategy_primer.md`, `BUGS.md` and the docs was renumbered with them. Lines that came from `origin/main` keep D-55 for arm S2.
- **Freeze:** D-54 froze the prompts before D-56 to D-59. The user chose the improved prompts as the frozen version: D-60, `prompts_sha` `6d17937b…`. The arm A re-check behind D-54 used the old prompts, so the 20-seed check should be re-run before the held-out runs.

---

## 2026-11-28: Phase 6, executor rules and cheaper calls (D-59)

**Branch:** `feature/agent-improvement` (worktree `.claude/worktrees/hold-for-plan`).

**Done:** D-59: spending and item rules for Jev (notes and `executor.md`), an inferred item holder, arm B's executor on the D-56 plan wait, Jev's sheet cut to what's in play, one-option second calls skipped, plan notes capped at 40 words. A 4-call live test showed the ledger breakpoint doesn't change billing, so it stays.

**Runs** (arm A, seeds 1013 and 149905, 2 workers each). `runs/before`: D-56 to D-58. `runs/after`: plus D-59.

| | 1013 before | 1013 after | 149905 before | 149905 after |
|---|---|---|---|---|
| Placement | 6th | 2nd | 6th | failed at 6-2 (top 3 by then) |
| Rounds | 26 | 39 | 27 | 33 |
| Mean / max gold, stages 3 to 5 | 60 / 89 | 41 / 81 | 48 / 63 | 33 / 68 |
| Components in bag, mean | 6.2 | 1.7 | 2.4 | 0.6 |
| Gold held at HP below 30 | 43 to 78 | none | 18 to 61 | none |
| Jev tokens per call | 13.9K | 7.3K | 11.8K | 6.3K |
| Sol note words, median | 116 | 38 | 90 | 38 |
| Sol cache misses | 1 | 0 | 0 | 0 |
| Cost per round | $0.0113 | $0.0098 | $0.0131 | $0.0079 |
| Cost per game | $0.30 | $0.38 | $0.35 | $0.26 |

- The before runs (same prompts as `runs/primer`) placed 6th and 6th, where `runs/primer` placed 3rd and 2nd. Two-seed placements are noise; the per-round measures are the signal.
- Jev now spends: no game held gold at low HP, and components no longer sit in the bag. It used Item Removers to move items (on a benched unit, which the END note's board-only count doesn't see).
- Cost per round fell 13 to 40%. Cost per game can still rise when games last longer.
- No one-option skips happened: no step had more than 255 legal actions.
- **Engine failure (needs Dev 1):** seed 149905 crashed at 6-2 with `ValueError: native artifact occurrence inventory is not a bijection` (`engine/native_artifact_ownership.py:238`). In 6-1 Jev used an Item Remover on benched Rengar** and moved its items, and in 6-2 it bought another Rengar before END_PLANNING. Removers went unused before D-59, which may be why this path never ran. It's an engine bug (`engine/` must match tft_rl), and Phase 6 needs no failed games before the freeze.

**Tests:** `pytest -m 'not slow'`: 191 passed. `ruff check`: clean. `build_cheat_sheet.py --check`: fresh.

---

## 2026-11-28: Phase 6, plan hold, strategy primer and pick cache (D-56, D-57, D-58)

**Branch:** `feature/agent-improvement` (worktree `.claude/worktrees/hold-for-plan`, from `main` at `7267ff1`), kept apart from the live-view work in the main checkout.

**Done:**
- D-56: trigger rounds hold Jev's END_PLANNING until Sol's plan lands; `hold_for_plan = true` in arms A, B and C.
- D-57: "Gold and HP rules", "Strategy primer" (from `prompts/strategy_primer.md`) and "Utility items" in Sol's sheet; `planner.md` points at them.
- D-58: one fixed pick schema, so picks share the prompt cache.

**Runs** (arm A, seeds 1013 and 149905, 2 workers; `runs/hold` used the old prompts, `runs/primer` the new ones, both before D-58):

| Seed | Before (check) | 10 s hold (D-51) | Plan hold (D-56) | Plan hold + primer (D-57) |
|---|---|---|---|---|
| 1013 | 8th, 6/6 plans late, $0.15 | 8th, 8/10 late, $0.22 | 5th, 5/16 late, $0.40 | 3rd, 3/15 late, $0.44 |
| 149905 | 8th, 4/4 late, $0.11 | 8th, 7/7 late, $0.19 | 5th, 2/14 late, $0.35 | 2nd, 5/17 late, $0.38 |

- Every game's first plan now lands in its own round. Skipped triggers rose (up to 28) because Jev repeats a replan while Sol already works on one; the runner ignores those, so they cost nothing.
- Cost per game roughly doubled: games last longer (29 to 37 rounds) and Sol is called 21 to 24 times instead of about 11.
- With the primer, Sol switched carries and wrote more HP triggers, but mostly set a 50g roll floor, and Jev still averaged 70g in stages 3 to 5 on seed 1013. The hoarding is in the executor rules.
- Two seeds can't show whether placement improves.

**Tests:** `pytest -m 'not slow'`: 183 passed. `ruff check`: clean. `build_cheat_sheet.py --check`: fresh.

**Next:** executor rules for spending and equipping; a trimmed Jev sheet (cost); check D-58's cache misses and pick fallbacks on the next dev run.

---

## 2026-11-28: Baseline candidates and arm S2 (Dev 1)

**Branch:** `eval/arm-s2`. No model calls. Every game played the agent seat through the adapter's scripted-seat mode under `sim`.

**Every `rl.opponents` preset, `scripted_policy` (arm S's policy), dev seeds 1000 to 1019:**

| Preset | Mean | SD | Top 4 | 8th |
|---|---|---|---|---|
| standard | 7.85 | 0.37 | 0/20 | 17 |
| fast8 | 7.85 | 0.37 | 0/20 | 17 |
| slowroll6 | 7.85 | 0.37 | 0/20 | 17 |
| slowroll7 | 7.70 | 0.73 | 0/20 | 16 |
| hyperroll | 7.90 | 0.31 | 0/20 | 18 |

**The same presets with `greedy_action_policy`, dev seeds 1000 to 1019** (crashed games left out):

| Preset | Games | Mean | SD | Top 4 | 8th | Crashed |
|---|---|---|---|---|---|---|
| standard | 19 | 5.32 | 1.95 | 7 | 2 | 1005 |
| fast8 | 20 | 4.05 | 2.19 | 13 | 1 | |
| slowroll6 | 19 | 6.05 | 2.32 | 4 | 6 | 1017 |
| slowroll7 | 18 | 6.33 | 1.71 | 3 | 5 | 1008, 1015 |
| hyperroll | 19 | 5.79 | 2.39 | 4 | 5 | 1015 |

**Arm S2 (`greedy_action_policy` + STANDARD, D-55) on the 20 check seeds,** next to the re-check's arm A and arm S. Runs are in `runs/check-resync/arm_s2/`.

| | Arm A | Arm S | Arm S2 |
|---|---|---|---|
| Mean placement (95% CI) | 4.60 (3.45 to 5.70) | 7.85 (7.70 to 8.00) | 4.60 (3.75 to 5.50) |
| Top 4 / wins / 8th | 9 / 5 / 4 | 0 / 0 / 17 | 9 / 1 / 0 |
| A minus this arm (95% CI) | | -3.25 (-4.40 to -2.10) | **0.00 (-1.35 to 1.35)** |
| Seeds where A is better / same / worse | | 15 / 5 / 0 | 9 / 3 / 8 |

- **Arm A ties the stronger baseline.** Its lead over arm S is about arm S being weak, not about arm A playing well. This matters for the writeup's claim.
- Arm A wins more often (5 against 1) but also places 8th more often (4 against 0): a higher-variance seat.
- The crashes are an engine error, not a harness one; nothing in `engine/` was changed for them.
## 2026-11-28: Re-check of arm A on the resynced engine (Dev 1)

**Branch:** `eval/check-resync`, off `main` at `7267ff1` (Set 18 engine resynced from tft_rl `df605d0`). Same settings as the Phase 6 check run: `configs/arm_a.toml` and `configs/arm_s.toml`, `wall` for arm A, 6 workers, the 20 seeds in `seeds/check-dev.txt` and `seeds/check-random.txt`. Runs are in `runs/check-resync/`, and `scripts/analyze.py` gave the tables. Prompts and configs are unchanged.

| | Before (`bf0ddd3` engine) | After (`df605d0` engine) |
|---|---|---|
| Arm A mean placement | 4.90 | **4.60** (95% CI 3.45 to 5.70), SD 2.66 |
| Arm S mean placement | 7.80 | 7.85 (7.70 to 8.00), SD 0.37 |
| A - S, paired | -2.90 (95% CI -4.15 to -1.65) | **-3.25 (95% CI -4.40 to -2.10)**, Holm p < 0.001 |
| Top 4, A / S | 9 / 0 | 9 / 0 |
| Wins, A / S | 5 / 0 | 5 / 0 |
| 8th places, A / S | 7 / at least 10 | 4 / 17 |
| Seeds where A is better / same / worse | 13 / 7 / 0 | 15 / 5 / 0 |
| Cost per game (arm A) | about $0.21 | $0.25 ($5.07 for 20 games) |
| Failed games, fallbacks | 0, 0 | 0, 0 |

Per seed (after):
- Dev 1010 to 1019: arm A 6, 4, 2, 5, 5, 8, 6, 5, 1, 8 (mean 5.0); arm S 8, 8, 8, 7, 7, 8, 8, 8, 8, 8 (mean 7.8).
- Random seeds (file order): arm A 8, 7, 1, 1, 7, 4, 1, 8, 4, 1 (mean 4.2); arm S 8, 7, 8, 8, 8, 8, 8, 8, 8, 8 (mean 7.9).
- Rounds survived: arm A 28.8, arm S 21.1. `result.json` says 22.1 for arm S, because the scripted seat counted the 1-1 opening, which has no planning phase, and agent arms don't. That is exactly one round in every arm S game; `eval/scripted-seat-events` counts it the agent arms' way.

- **The arm A advantage survived the resync.** The CI for A - S overlaps the earlier one and still excludes 0. Arm A was never worse than arm S on any seed, and every tie was at 8th.
- Arm A's 8th places fell from 7 to 4, and arm S is still 8th in 17 of 20.
- Games are longer (28.8 rounds), which is why cost rose from about $0.21 to $0.25 per game.
- **New: rounds closed by the timer.** There were 36 timer cutoffs (1.8 per game) and 16 executor timeouts (Jev's 3-second limit). Phase 5 had none. The earlier check didn't report them, so this may not be new. Dev 1 ran `sim` games on the same machine for about half the run's 34 minutes, but 21 of the 52 timeout events fell in those windows, which is no more than their share of the time. There were no fallbacks or failed picks; one plan failed and was kept as the previous plan, and 5 plans were abandoned at game end.
- The "before" arm S count of 8th places is only known for the dev seeds (10 of 10); the earlier entry gives only the mean (7.6) for the random seeds.
- These are dev-time seeds, not the held-out set.

---

## 2026-11-28: Phase 6, browser replay of a game (D-53)

**Branch:** `feature/agents-and-evals`

**Done:**
- `board_snapshot()` keeps each board unit's hex. `tests/test_agents.py` expects it.
- `scripts/view_game.py` and `systft view ARM SEED [--open]` write `view.html` into the game's folder. `tests/test_view_game.py` covers the embedded data, `</script>` escaping, and refusing a game with no snapshots.
- README: the `view` command, and `view_game.py` in the project layout.

**Checked:** `systft view a 69420` (played before D-53) renders all 23 rounds and lists board units without hexes. A copy of that trace with hexes added by hand draws the units on the right hexes in headless Chrome. `systft view s 149905` is refused with a message. No new game was played, so real hexes from a live game haven't been viewed yet.

**Tests:** `pytest -m 'not slow'`: 169 passed, 5 deselected. `ruff check`: clean. The `.venv` lacked the dev extra, so `uv sync --extra dev` was run first.

---

## 2026-11-28: Phase 6, first game with board snapshots (D-52)

**Run:** `configs/arm_a_min10.toml` on random seed 149905, in `runs/board/arm_a/149905/`. 8th place, 22 rounds, 4.6 min. Read it with `scripts/show_game.py`.

The snapshots explain the 8th place:
- **The carry never showed up.** All 8 plans kept Aphelios (4-cost) as the carry. Aphelios didn't appear in any shop Jev saw, and Sol never switched.
- **The board had almost no traits.** It ran Yorick, Rek'Sai and Murkwolf from stage 1 into stage 4. From 2-4 to 2-7 the only active trait was Rival 1, and it lost 8 fights in a row from 2-1 to 3-4.
- **Components sat unused.** A B.F. Sword from 1-4 was still in the bag at death, and Chain Vest and Recurve Bow stayed there until 3-3. Only Kayle got finished items. Nine Equip actions came in the last round, after the fight that killed it. Seven Item Removers clutter the bag.
- **It held 48 to 66 gold from 3-2 on while losing,** and started rolling only at 4-1 with 38 HP.
- **Levels lagged.** It was level 5 until 3-2 and level 7 at 3-5.

`scripts/run.py` now also accepts seed numbers in place of a seed file (`149905` or `149905,1013`). Held-out seeds in that list are still refused without `--final`.

---

## 2026-11-28: Phase 6, 10-second minimum round test (D-51 experiment)

**Change:** `min_round_s = 10` (`configs/arm_a_min10.toml`). Jev's END_PLANNING is held until the planning phase has been open 10 s, and Jev decides again if Sol's plan lands meanwhile. **Seeds:** 1013 (dev) and 149905 (random), both 8th in the check run. Runs are in `runs/check10/`. A 20-seed run was started and stopped before any game finished.

| Seed | Placement (before → 10 s) | Rounds | HP at 4-1 | Plans written | Plan lag in rounds | Stage 2 wall time | Cost |
|---|---|---|---|---|---|---|---|
| 1013 | 8 → 8 | 22 → 25 | 25 → 38 | 6 → 10 | first plan 6 → 1; then 0 to 1 | 0.2 → 1.4 min | $0.15 → $0.22 |
| 149905 | 8 → 8 | 20 → 22 | 17 → 30 | 4 → 7 | 3, 3, 4, 1 → all 1 | 0.5 → 1.4 min | $0.11 → $0.19 |

- Plans now arrive one round after they are asked for, instead of 3 to 6 rounds later, and Sol is skipped less often.
- Both seeds still placed 8th but lasted 2 to 3 rounds longer, with 13 more HP at 4-1. Two games can't show whether placement improves.
- Games take about 5 minutes instead of 2 to 4, and cost about 60% more ($0.19 to $0.22), because there are more plans and more Jev decisions.

---

## 2026-11-28: Phase 6 check run (arm A on 10 dev and 10 random seeds)

**Branch:** `eval/runner-baseline`, at `13ed492` (gold fix and meta snapshot). Arm A under `wall`, 6 workers. Arm S on the same seeds for comparison: the dev seeds come from the Phase 3 runs, and the random seeds were run here. Seed files: `seeds/check-dev.txt` (1010 to 1019, not used in tuning) and `seeds/check-random.txt` (10 random seeds outside both lists). Runs are in `runs/check/`.

| | Arm A | Arm S | A - S | Top 4, A / S | Wins, A / S | Seeds where A is better / same / worse | Rounds survived, A / S |
|---|---|---|---|---|---|---|---|
| Dev 1010 to 1019 | 8, 8, 2, 8, 1, 2, 7, 6, 1, 8 (mean 5.1) | all 8th (mean 8.0) | -2.9 | 4 / 0 | 2 / 0 | 6 / 4 / 0 | 28.0 / 22.6 |
| Random | 8, 8, 1, 4, 8, 7, 1, 4, 5, 1 (mean 4.7) | mean 7.6 | -2.9 | 5 / 0 | 3 / 0 | 7 / 3 / 0 | 28.1 / 23.8 |
| All 20 | mean 4.90 | mean 7.80 | **-2.90 (95% CI -4.15 to -1.65)** | 9 / 0 | 5 / 0 | 13 / 7 / 0 | |

- Arm A was never worse than arm S on any seed. Every tie was at 8th.
- No game failed, and there were no fallbacks. Cost was $4.15, about $0.21 per game.
- The CI is a paired bootstrap over 20 seeds. These seeds aren't the held-out set, so this is a dev-time check, not the result.
- Arm A's placements are bimodal: 8th in 7 of 20 games (1010, 1011, 1013, 1019, 33905, 149905, 351359), and top 4 in 9 of 20.

---

## 2026-11-28: Phase 6, tuning rounds 3 and 4 (gold fix; meta snapshot)

**Branch:** `eval/runner-baseline`. Arm A, `wall` clock. Seeds: dev 1000 to 1004, plus 188266 (a random seed outside both lists). Runs are in `runs/test-random/`, `runs/tune3/` and `runs/tune4/`.

**Test run on random seed 188266 (before round 3):** arm A placed 3rd and arm S 8th. Jev hoarded 92 to 148 gold from stage 3 on.

**Round 3 (D-49):** the notes call out gold above the 50g interest cap.
**Round 4 (D-50):** Sol's sheet has a frozen snapshot of 12 live meta comps (patch 18.7).

| Seed | Round 2 | Round 3 | Round 4 |
|---|---|---|---|
| 1000 | 8 (20 rounds) | 8 (23) | 8 (25) |
| 1001 | 8 (20) | 8 (23) | 5 (30) |
| 1002 | 8 (20) | 7 (23) | 5 (29) |
| 1003 | 8 (20) | 7 (26) | 4 (32) |
| 1004 | 8 (23) | 1 (36) | 4 (30) |
| Dev mean placement | 8.0 | 6.2 | 5.2 |
| 188266 | 3 (32) | 4 (27) | 6 (27) |

- Peak gold fell from about 140 to about 75 after round 3.
- In round 4 every plan's carry was a meta-comp carry: Mama Beak, Rengar, Aphelios or Morgana.
- No fallbacks and no failed games. Cost was $0.13 to $0.31 per game, rising as games get longer.
- Arm S places 8th in 19 of 20 dev games, so arm A is now clearly above the scripted seat on these seeds. With 5 games per round, though, the exact ordering between rounds is noise-sized.

**Spent on live calls so far:** about $3.90.

---

## 2026-11-28: Phase 6, tuning rounds 1 and 2 (arm A only, D-47)

**Branch:** `eval/runner-baseline`. Arm A, `wall` clock, dev seeds 1000 to 1004, 5 workers. Runs are in `runs/tune1/` and `runs/tune2/`.

**Scope:** the user dropped arms B and C for now because of cost (D-47).

**Changes:**
- Round 1 (D-48): each action option carries a note from the plan and state, and `prompts/executor.md` lists the economy rules in priority order.
- Round 2: END_PLANNING's note lists what's still worth doing ("still to do: 2 affordable buy(s) of target or owned units, 3 open board slot(s)"). The XP note says plainly when XP is "not needed".

| | Phase 5 (seed 1000) | Round 1 | Round 2 |
|---|---|---|---|
| Placements | 8 | 8, 8, 8, 8, 7 | 8, 8, 8, 8, 8 |
| Jev's mean confidence | 0.25 | 0.40 | 0.39 |
| Steps per round | 2.8 | 2.1 to 3.1 | 2.9 to 4.9 |
| Jev's picks in 5 games: END / XP / buy / AUTO_PLACE / sell or move / reroll | – | 101 / 74 / 21 / 42 / 17 / 0 | 102 / 72 / 78 / 58 / 33 / 12 |
| Fallbacks, failed games, timer cutoffs | 0 | 0 | 0 |
| Cost per game | $0.09 | about $0.10 | about $0.10 |

Rounds survived per seed (1000 to 1004):
- arm S: 20, 23, 21, 21, 24
- round 1: 19, 18, 20, 19, 25
- round 2: 20, 20, 20, 20, 23

**Findings:**
- The notes changed what Jev does: buys rose from 21 to 78 and confidence from 0.25 to 0.40. They didn't change the outcome: arm A survives about as long as the scripted seat and is knocked out around stage 4.
- On dev seeds the opponents dominate any seat: arm S places 8th in 19 of 20 games. Placement on 5 dev seeds therefore can't tell one prompt version from another. Rounds survived, or HP at a fixed round, would be a finer measure.
- The Phase 6 stopping rule about bugs is met: no fallbacks, no failed game, no denied action, no cutoff.
- Jev still ends rounds itself after about 3 actions, so the 30-second timer still doesn't bind.

**Spent so far on live calls:** about $1.20 (Phase 5 about $0.20; rounds 1 and 2 about $0.95; probes a few cents).

**Open question for the user:** keep tuning (and against which measure), or freeze and run arm A on the 50 held-out seeds (about $5).

---

## 2026-11-28: Phase 3 (arm S on dev and held-out seeds)

**Branch:** `eval/runner-baseline` (local commit `047d409`).

**Done:**
- `scripts/run.py`: arms over a seed file, interleaved seed by seed (D-19), resume (a finished game is skipped), the held-out guard (D-21), a progress line per game, and the temporary scripted seat (D-17).
- `scripts/analyze.py`: per-arm tables (bootstrap CI, Wilson intervals, LP, cost, latency, steps), paired contrasts with sign-flip p-values and Holm correction (D-20), and provenance checks. It writes `docs/results/results.md`, `arm_<x>.md` and `summary.json`.
- `configs/arm_s.toml` (`sim` clock, `STANDARD`).
- Arm S played all 20 dev seeds and all 50 held-out seeds, 6 workers, about 2 to 5 min per game. No game failed.

| Seeds | Games | Mean placement (95% CI) | SD | Top-4 | Wins | Mean LP |
|---|---|---|---|---|---|---|
| dev | 20 | 7.95 (7.85 to 8.00) | 0.22 | 0% | 0 | -31.6 |
| held-out | 50 | 7.36 (6.90 to 7.74) | **1.54** | 6% | 2 | -26.1 |

- Held-out placements: 1st ×2, 4th, 5th, 6th, 7th ×9, 8th ×36. The tables are in `docs/results/` (held-out) and `docs/results/dev/`.
- tft_rl's own `evaluate_scripted_parallel` also gives 8th on seeds 1000 to 1003, so the weak baseline is the policy, not the harness. Raised as `dev1-differences.md` item 10.

**Tests:** `tests/test_runner_baseline.py`, 8 new (1 slow). Quick suite passed; `ruff check` clean.

**For the power estimate (D-20):** the placement SD to plan with is 1.54 on held-out seeds. With 50 paired games, a paired difference SD around 2 would give a 95% CI half-width of about 0.55 places.

---

## 2026-11-28: Phase 5 (arm A integration, two live games)

**Branch:** `eval/runner-baseline`. Seed 1000 (dev), arm A. `scripts/inspect_game.py` produced the numbers below. Runs are in `runs/phase5-paused/` and `runs/phase5-wall/`, which git ignores.

| | `wall-paused` | `wall` |
|---|---|---|
| Status, placement | ok, 8th | ok, 8th |
| Minutes per game | 1.1 | 1.3 |
| Cost: Jev / Sol | $0.021 / $0.079 | $0.024 / $0.069 |
| Calls: Jev / Sol | 50 / 7 | 53 / 8 |
| Jev latency p50 / p95 | 0.15 / 0.34 s | 0.16 / 0.32 s |
| Sol latency p50 / p95 | 3.2 / 24.7 s | 3.8 / 19.5 s |
| Sol cache hit rate (input tokens) | 46% | 69% |
| Rounds, steps per round (max) | 20, 2.5 (6) | 19, 2.8 (5) |
| How rounds ended | END_PLANNING 20 of 20 | END_PLANNING 19 of 19 |
| Timer cutoffs, fallbacks | 0, 0 | 0, 0 |
| Plans written (all late), triggers skipped | 2, 8 | 3, 6 |
| Jev's mean action confidence | 0.25 | 0.24 |

**Findings:**
- **The harness works end to end** with real models: no fallback, no failed call, no denied action. Nothing in Dev 1's or Dev 2's code needed a fix.
- **Neither the timer nor the action cap ends rounds: Jev does.** It picks END_PLANNING after 2 or 3 actions, usually at about 0.2 confidence. This is the effect the plan warned about (step 2), and it's stronger than expected: arm A doesn't play "under a round timer" in any real sense yet. This is Phase 6 work (prompts, the plan in Jev's `state`, maybe an END_PLANNING threshold), on dev seeds only.
- **Sol's plans are always late** because rounds are so short in wall time (about 4 s each). The plan based on 2-1 was written in 2-7; triggers in between were skipped as `planner_busy`. This should ease once Jev uses more of each round.
- In the `wall` game Jev flagged one of Sol's own `replan_if` conditions ("HP falls below 65 ...") at 3-4, and Sol replanned. The replan path works live.
- Sol's mock-state plan asked about "units outside the cheat sheet". That came from the mock state (Ashe, Braum, Lux aren't Set 18 champions) and doesn't happen in the real game.

**Budget estimate (provisional, D-19):** it will change once Phase 6 makes Jev take more steps.
- Arm A: about $0.10 and 1.3 min per game, so 50 games cost about $5.
- Arm C: Jev in both roles, so under $0.10 per game; 50 games cost under $5.
- Arm B: Sol in both roles with the planner's block (D-46). From arm A's Sol calls (about $0.009 each, p50 3 to 4 s), a game of 60 to 100 executor calls costs about $0.50 to $1, and under `wall` it is bounded by about 20 rounds of 30 s, about 10 min. 50 games: $25 to $50 and about 8 hours serially, or 2 hours on 4 workers.
- Arm S: free; done.
- The untimed control (`wall-paused`): about the same per game again for the arm(s) it covers.
- **Total for the held-out runs: about $40 to $70 plus the control.** Phase 6 tuning adds arms A, B and C on 5 to 10 dev seeds per iteration, about $5 to $10 each, mostly arm B.
- **Not yet agreed.** Phase 5 is done once the budget is agreed, so Phase 6 waits for the user.

---

## 2026-11-28: Phase 4 (agents, prompts, cheat sheets, arms A to C)

**Branch:** `eval/runner-baseline` (local commit `c0e7dbb`). Nothing is pushed.

**Done:**
- `systft/agents.py`: `LlmPlanner`, `LlmExecutor`, `DecisionPlanner` and `DecisionExecutor`, plus `build_agents(config, ledger=, tracer=)`, `render_state`, a template `round_line` and the action categories for the two-stage path. Model failures in `step` and `pick` fall back and trace a `fallback` (D-16). A failed plan raises after one retry, so the round loop keeps the previous plan.
- `prompts/planner.md` and `prompts/executor.md`, one task per role (D-30, D-45). `prompts/sol.md` and `prompts/jev.md` are gone.
- `scripts/build_cheat_sheet.py` generates `cheat_sheet_sol.md` (14.4k characters), `cheat_sheet_jev.json` (20.5k) and `plan_menus.toml`. `--check` fails if any is stale. Trait support comes from the engine (D-43).
- `configs/arm_b.toml` and `arm_c.toml`. All arms share one `[agents]` table, and the swapped role copies the other role's block exactly (D-46).
- `scripts/measure_inputs.py` (Phase 4, step 1). Results:
  - legal actions at 2-1, 3-2 and 4-2: 38, 121 and 184, mostly `Equip`; never over 255 (D-13)
  - state as minified JSON: 1.5k to 2.8k characters (D-12)
  - live Jev latency, without and with the sheet: 0.12 to 0.43 s and 0.15 to 0.18 s; the sheet adds about 7.5k tokens per call (D-15)
- `summarize` accepts a `decision` event (D-42).
- One live Sol plan call through the gateway: 16.7 s, 781 output tokens (302 reasoning); the prompt went to cache write on the first call. The plan validated.

**Tests:** `tests/test_agents.py`, 35 new. Each arm plays the mock game through `run_game` against a mock HTTP API, and one recorded step replays offline. Quick suite: 152 passed, 4 deselected. `ruff check` clean.

**Decisions:** D-41 to D-46 are new. D-11, D-14 and D-17 are revised; D-12, D-13 and D-15 are settled by the measurements.

**Plan changes:**
- The end-to-end test uses a mock transport in `live` mode, not `replay`. The background planner races the executor, so the exact requests (and their hashes) can differ between runs. Replay is tested per call instead.
- Dev 1 differences 7 to 11 were added.

---

## 2026-11-27: Phase 3 setup (Dev 1's core merged locally; summarize reads its events)

**Branch:** `eval/runner-baseline`, from `feature/agents-and-evals` at `6ce4de1`, with `origin/harness/core` (`0882475`) merged in locally. Nothing is pushed.

**Done:**
- Merged Dev 1's adapter, ledger, tools, triggers and round loop. There were no conflicts, and the full suite (with slow tests) passed: 112.
- `summarize` now reads the payloads `runner.py` writes (D-40).
- Started [dev1-differences.md](dev1-differences.md), the list to give Dev 1 before merging.

**Tests:** 1 new (the real loop on the mock game into a `Tracer`). Quick suite: 110 passed, `ruff check` clean.

---

## 2026-11-27: dependencies moved from `anthropic` to `openai`

**Branch:** `agents/model-client`

**Done:**
- `pyproject.toml` drops `anthropic==2.14.0` and adds `openai==3.50.0` (released 2026-11-12, the newest at least two weeks old) and `httpx2>=2.12,<3`. `httpx2` is listed directly because `systft/models.py` imports it, and it used to arrive only through `anthropic`.
- Reinstalled with `uv pip install -e '.[dev]'` and removed `anthropic` from `.venv`. The resolved versions are `openai` 3.50.0 and `httpx2` 2.16.2.
- `docs/split-plan.md` and `docs/dev2/plan.md` now name `openai`.
- `engine/`, `rl/` and `data/` weren't touched; none of them referenced `anthropic`.

**Tests:** `pytest -m 'not slow'`: 79 passed, 2 deselected. `ruff check`: clean. No file in `systft/`, `tests/` or `configs/` imports `anthropic`.

**Note:** `models.py` calls the APIs over `httpx2` and doesn't import the `openai` SDK, so `openai` is declared but unused for now (D-36).

**Needs Dev 1:** `pyproject.toml` and `split-plan.md` are shared files, so tell Dev 1 about the change.

---

## 2026-11-27: Sol is OpenAI's GPT-6.2 Sol, so the plan was revised

**Branch:** `agents/model-client`

**What changed:** Sol was planned as `claude-opus-5-5`. It's OpenAI's GPT Sol, so `gpt-6.2-sol`, the "Sol 6.2" in `original-approach.md`, through the Responses API. The facts and sources are in D-36.

**Plan changes (Phase 2)**
- New step 0b: one live OpenAI probe, to settle the effort values, forced `tool_choice`, usage fields, `store` and caching.
- New step R: rebuild `LlmClient` on `v1/responses` over plain HTTPS, change the planner block in `arm_a.toml`, and replace the made-up Claude reply in the tests.
- Steps 1, 2, 3 and 6 now give OpenAI defaults, Responses-style requests and replies, prefix-ordered caching, and `gpt-6.2-sol` prices. There are two new tests in Phase 2's list.
- The "What Jev is" table now also describes Sol, and Phase 4's arm-config keys are `effort` and `max_output_tokens`.

**Decisions:** new D-36, which uses the number the previous entry left free. Revision lines added to D-08, D-11, D-24, D-27, D-32, D-33, D-34 and D-35. D-37 (deadlines and retries) is unchanged; only its `anthropic` exception handling goes in step R.

**Code:** not changed in this step. `systft/models.py`, `configs/arm_a.toml` and the tests still use Claude until step R.

**Needs Dev 1:** swap `anthropic==2.14.0` in `pyproject.toml` for a direct pin on the HTTP client that `models.py` imports.

**Blocked:** step 0b needs `OPENAI_API_KEY` in `.env`.

---

## 2026-11-27: Phase 2, step 6 (prices and cost), phase exit check

**Branch:** `agents/model-client`

**Done:** added `configs/pricing.toml` and `call_cost`; `summarize` now gives `cost_usd` by role and counts `tokens_reasoning`.

**Decisions:** D-39 (list prices, `null` cost for an unpriced model, long-context factors). Plan step 6 updated.

**Tests:** 3 new, and the hand-written summary gained the new keys. Full suite: 91 passed, `ruff check` clean.

**Exit check:** all 91 tests also pass with every network connection blocked. Each test in the plan's Phase 2 list is covered. The endpoints are recorded in D-27 and D-36.

**Still open:** the D-24 payload mismatch with `runner.py` on `origin/harness/core` (step 1 entry). What UNC's gateway bills and its rate limits are unknown.

---

## 2026-11-27: Phase 2, step 5 (record and replay)

**Branch:** `agents/model-client`

**Done:** added the `live`, `record` and `replay` modes, `ReplayMiss`, `tests/conftest.py` (forces replay) and `scripts/record_fixtures.py`. Ran the script once: one recording per backend (Sol 1.76 s, Jev 0.19 s). No key or gateway address is in any fixture.

**Decisions:** D-38. Plan step 5 updated.

**Tests:** 7 new. Full suite: 88 passed, `ruff check` clean.

---

## 2026-11-27: Phase 2, step 3 reworked (caching for Sol)

**Branch:** `agents/model-client`

**Done:** removed the Anthropic cache breakpoints; Sol requests carry a `prompt_cache_key`. `ledger_blocks` marks the stable prefix with `prompt_cache_breakpoint`.

**Found:** only the instructions are cached automatically. A stable prefix in a user message, as parts or as its own message, was never read back without the breakpoint. With it, repeats read 2824 of 2839 tokens while the state changed.

**Correction:** this entry first said a live repeat had read from the cache before that was checked. The check then showed no read, which led to the breakpoint.

**Tests:** 1 new. Full suite: 81 passed.

---

## 2026-11-27: Phase 2, step R (steps 1 and 2 reworked for Sol)

**Branch:** `agents/model-client`

**Done:** `LlmClient` now calls the gateway's Chat Completions path over plain HTTPS, and the Anthropic SDK is no longer imported. The planner block in `arm_a.toml` is Sol on `gpt-6.1-sol`. `base_url` or `OPENAI_ENDPOINT` must be set and must be https. Usage gained `tokens_reasoning`.

**Tests:** the Claude tests were replaced, using the 0b reply. Full suite: 80 passed, `ruff check` clean. One live call per client also succeeded: Sol 1.28 s, Jev 0.29 s.

**Needs Dev 1:** swap `anthropic==2.14.0` for a pin on `httpx2` in `pyproject.toml`.

---

## 2026-11-27: Phase 2, step 0b (Sol probe)

**Branch:** `agents/model-client`

**Done:** the user chose `gpt-6.1-sol`. One live call with a strict response schema, saved as `tests/fixtures/replies/openai_probe.json`, plus cache checks.

**Result:** HTTP 200 in 2.35 s, resolved model `gpt-6.1-sol-2026-09-29`. Cached, cache-write and reasoning tokens are inside the totals. Caching is automatic.

**Decisions:** D-36 revised (model, path, schema output, address, effort, usage). Plan Phase 2 updated.

**Note:** `.env` spells the model `gpt-6.1.sol`; the clients read the model from the arm config, so it isn't used.

---

## 2026-11-27: what the UNC gateway serves (part of step 0b)

**Done:** probed `https://azureaiapi.cloud.unc.edu` with made-up inputs. It has no working model list, so names were tried one by one; the list isn't exhaustive.

- **Route that works:** `POST /openai/deployments/<model>/chat/completions?api-version=2025-04-01-preview` with an `api-key` header.
- **No `gpt-6.2` deployment** under any name tried. Newest Sol: `gpt-6.1-sol` (resolves to `gpt-6.1-sol-2026-09-29`). Also served: `gpt-6-luna`, `gpt-5.6-sol`, `-terra` and `-luna`, `gpt-5.5`, `gpt-5.4`, `-mini` and `-nano`, `gpt-5.2`, `gpt-5.1`, `gpt-5`, `-mini` and `-nano`, and `gpt-4.1` and `gpt-4o` variants.
- **`gpt-6.1-sol` effort:** `low`, `medium`, `high`, `xhigh`. Not `none` or `max`.
- **Tools:** `gpt-6.1-sol` refuses function tools with reasoning on Chat Completions. A strict `json_schema` response format with `reasoning_effort = "high"` works.
- **Responses API:** no working path found (500, empty 400 or 401).
- **Usage fields:** `prompt_tokens` and `completion_tokens`, with `cached_tokens`, `cache_write_tokens` and `reasoning_tokens` in the details.

**Not decided:** which model and output method Sol uses. D-36 and the plan still say `gpt-6.2-sol` on the Responses API.

---

## 2026-11-27: Phase 2 paused for the Sol rework

**Branch:** `agents/model-client`

**Found:** `plan.md` now makes Sol OpenAI's `gpt-6.2-sol` and adds step 0b (live probe) and step R (replace the Claude backend) before steps 4 to 6. Step 4 had already been built when this was read.

- Still good: `DecisionClient`, and step 4's deadline, retries, errors and tracing, apart from catching the Anthropic SDK's exceptions.
- To redo in step R: `LlmClient`, the Claude defaults and key checks, the planner block in `arm_a.toml`, the Claude test reply, and D-33 to D-35 where they describe Claude.
- D-36 (the OpenAI decision) was added while step 4 was in progress, so the step 4 entry became D-37. Some "Revised" lines about Sol in `decisions.md` still cite D-37 and mean D-36.
- `.env` sets `OPENAI_ENDPOINT` to UNC's gateway and `OPENAI_MODEL` to `gpt-6.1-luna`. D-36 and the plan assume `api.openai.com` and `gpt-6.2-sol`.
- **Mistake:** a 0b probe script with `api.openai.com` hardcoded was run once with the gateway key. OpenAI rejected it (401). Nothing was saved. Treat that key as exposed.

**Blocked:** step 0b needs the endpoint and model settled. Steps 5 and 6 haven't started.

**Tests:** 72 passed.

---

## 2026-11-27: Phase 2, step 4 (errors and retries)

**Branch:** `agents/model-client`

**Done:** added `ModelError`, `ModelTimeout`, `ModelRateLimited`, a wall-clock deadline, retries with backoff, and a `model_call` event for every attempt. `summarize` counts these events as expected.

**Decisions:** D-37 (first numbered D-36). Plan step 4 updated.

**Tests:** 10 new cases, covering the plan's timeout and 429-then-200 tests on both backends. Full suite: 72 passed.

**For Phase 4:** agents pass `CallContext` from the state, and their fallbacks shouldn't hide a rejected key.

---

## 2026-11-27: Phase 2, step 3 (prompt caching)

**Branch:** `agents/model-client`

**Done:** a `system` string now gets a cache breakpoint, and `ledger_blocks` adds the second one after the ledger's stable prefix. Jev has no caching.

**Decisions:** D-35 (split at `## Current plan`). Plan step 3 updated.

**Tests:** 1 new, and the Claude request test now expects the breakpoint. Full suite: 62 passed. Real cache hits are unmeasured until Phase 5.

**Needs Dev 1:** keep `## Current plan` as the heading that ends the stable prefix in `Ledger.render()`.

---

## 2026-11-27: Phase 2, step 2 (two backends)

**Branch:** `agents/model-client`

**Done:** added `LlmClient`, `DecisionClient`, their reply types and `make_client` to `systft/models.py`. Keys come from the environment or `.env`.

**Decisions:** D-34 (key lookup, injectable transport, replies parsed from a dict, SDK retries off).

**Found:** `anthropic==2.14.0` sends the API key as `Authorization: Bearer`, not `x-api-key`.

**Tests:** 4 new, using a fake transport. The TypeSafe test parses the real reply from step 0; the Claude reply is made up from the API's documented shape and hasn't been checked against a live call. Full suite: 61 passed.

---

## 2026-11-27: Phase 2, step 1 (role settings)

**Branch:** `agents/model-client`

**Done:** added `systft/models.py` with `RoleSettings` and `role_settings`, started `tests/test_models.py`, and moved `configs/arm_a.toml`'s executor to Jev with both blocks written out. Updated the one tracing test that named the old executor model.

**Decisions:** D-33 (keys, defaults, adaptive thinking, no refusal fallback; settles D-11's check). Plan step 1 updated.

**Tests:** 6 new; full suite 57 passed.

**Needs Dev 1 (found in `origin/harness/core` at `0882475`):** `runner.py` doesn't emit D-24's payloads, so `summarize` would give an error instead of counts for real games.
- `action` events carry the `ActResult` fields or a `status` of `timeout`, `error` or `empty`, not `applied`, `denied` or `late`.
- `pick` uses `kind` and `index`, not `offer_kind` and `choice`; an error `pick` has no `defaulted`.
- `plan` events with status `abandoned` or `error` have no `version`.
- `timeout` uses `source`, not `closed_by_harness`.

Agree one set of fields before merging: either `runner.py` follows D-24, or D-24 and `summarize` change to match it.

---

## 2026-11-27: Phase 2, step 0 (TypeSafe endpoint)

**Branch:** `agents/model-client`, from `feature/agents-and-evals` at `1072b38`.

**Done:** one live call to `https://api.typesafe.ai/v1/systemone` with a made-up state, saved as `tests/fixtures/replies/typesafe_probe.json`. The key is in `.env` (gitignored) and isn't in the fixture.

**Result:** HTTP 200, model `jev-1.14.0`, 0.200 s (one sample), 375 input and 58 output tokens.

**Decisions:** D-27 settled on TypeSafe directly; D-32 revised, because replies carry no USD. Plan steps 0, 1, 2, 4, 6 and the tests updated.

**Tests:** baseline before the step was 51 passed and `ruff check` clean.

**Needs Dev 1:** add `httpx2` (not `httpx`) to `pyproject.toml`.

---

## 2026-11-27: Jev is TypeSafe's decision model, so the plan was revised

**Branch:** `feature/agents-and-evals`

**What changed:** Jev was planned as a fast chat LLM (`claude-haiku-5-5`). It's actually TypeSafe's Jev decision model, which returns typed answers (`noul`, `choice` from up to 255 options, `score`) with probabilities, and never text or tool calls. The facts and sources are in D-27.

**Plan changes**
- New "What Jev is" section at the top of `plan.md`.
- Phase 2: two backends, `LlmClient` and `DecisionClient`, a `provider` key, `typesafe/jev-1.14` pinned, and a new step 0 to settle the endpoint.
- Phase 4 rewritten: four agent classes (two planners and two executors, one of each per backend), shared role task files, `plan_menus.toml`, the two-stage choice, and new tests.
- Phases 5, 6 and 8: track Jev latency and whether the action cap ends rounds, tune and freeze the thresholds, and add validity notes.

**Decisions:** new D-27 to D-32. Revised D-08, D-09, D-10, D-11, D-12, D-13, D-15, D-16, D-20 and D-22; each gained a "Revised 2026-11-27" line, and the earlier reasoning is kept.

**Phase 1 code:** no change needed. `model_call` keeps the cache token fields, which are 0 for Jev, and `usd_reported` is an extra payload field. `summarize` reads only the fields it names, so extra fields are safe.

**Needs Dev 1:** add `httpx` to `pyproject.toml`, and change the README's "a fast model" to "a fast decision model" (D-27). Readable labels for operand actions matter more now, because a label is all Jev sees of an action (D-13).

**Open:** the TypeSafe endpoint and API key (D-27).

---

## 2026-11-27: Phase 1, step 5 (summarize)

**Branch:** `eval/tracing`

**Done:** added `summarize` to `systft/tracing.py`; `write_result` now fills `summary`. This completes Phase 1's code.

**Decisions:** D-26 (strict counting that never blocks a result; no cost yet). Plan step 5 and Phase 2 step 6 updated.

**Tests:** 3 new, including the hand-written trace the plan asks for. Full suite: 51 passed, `ruff check` clean.

**Exit check:** tests and `ruff` are met. The seed files are committed but not yet merged to main, so merge them before any prompt file exists.

**Left for later:** cost in `summarize` (Phase 2, with `pricing.toml`).

---

## 2026-11-27: Phase 1, step 4 (result.json schema)

**Branch:** `eval/tracing`

**Done:** every result now has every field in `RESULT_FIELDS`. Added `result_meta`, `git_sha` and `prompts_sha` to `systft/tracing.py`. `summary` is `null` until step 5.

**Decisions:** D-25 (how the hashes and model fields are filled). Plan step 4 updated.

**Tests:** 4 new tracing tests, and two older ones now check the full set of fields. Full suite: 48 passed.

---

## 2026-11-27: Phase 1, step 3 (payload conventions)

**Branch:** `eval/tracing`

**Done:** wrote the payload fields into the `systft/tracing.py` docstring, as D-03 asks. No code change.

**Decisions:** D-24 (what each field means when counted; adds `model_call.reason` on retries). Plan step 3 updated.

**Tests:** no new tests; the full suite still passes (44).

**Needs Dev 1:** D-24, since `runner.py` emits most of these events.

---

## 2026-11-27: Phase 1, step 2 (Tracer)

**Branch:** `eval/tracing`

**Done:** added `Tracer` to `systft/tracing.py` and started `tests/test_tracing.py`. `TraceEvent` is unchanged.

**Decisions:** D-23 (reruns keep old files; `meta` argument; a crash always leaves a `failed` result). Plan step 2 updated to match.

**Tests:** 6 new tests pass, including the two-thread and exception tests the plan asks for.

**Needs Dev 1:** `run_game` should wait for the planner thread before the tracer closes, because `emit` raises afterwards (D-23).

---

## 2026-11-27: Phase 1, step 1 (seed lists)

**Branch:** `eval/tracing`, created from `feature/agents-and-evals` at `1a6b887`.

**Done:** added `seeds/heldout.txt` (100000 to 100049) and `seeds/dev.txt` (1000 to 1019), each with a `#` header (D-02). No `prompts/` folder exists yet, so both lists are fixed before any prompt work.

**Tests:** a one-off script confirmed the ranges, counts and no overlap. Set up `.venv` (Python 3.12.13); the baseline before this step was 38 passed and `ruff check` clean. `ruff format --check` already flags two existing files.

---

## 2026-11-27: merged main (Step 0 contracts)

**Branch:** `feature/agents-and-evals`, fast-forwarded to `90b5c5d` ("add shared harness contracts, mock game, and arm A config").

**What came in:** `systft/` stubs (`agents.py`, `ledger.py`, `tracing.py`, `env/base.py`, `env/mock.py`), `configs/arm_a.toml`, `tests/test_harness_contracts.py`, the `anthropic==2.14.0` and `mcp==2.3.0` pins, and updates to `README.md` and `split-plan.md`.

**What it changed in the plan**
- **D-08 revised.** The arm config puts `model` directly in each role table, so the named profiles and `configs/models.toml` are dropped. The extra model settings go beside `model`, and a test checks that the arms differ only in those blocks.
- **D-14 note.** `OfferChoice` has `description`, filled by Dev 1's adapter. There's still no source text in `data/`, so check what the adapter produces.
- **`SimulatedClock` costs settled.** 0.5 s per action and 0 s for `END_PLANNING`. Nothing to do on Dev 2's side.
- **D-03 holds.** `TraceEvent.kind` is a plain `str`.
- **D-07 holds.** `agents.py` has only the protocols and scripted agents, so the client still goes in `models.py`.
- **D-17 is still needed.** `arm_a.toml` has no setting for a scripted seat.

**Tests:** not run. There's still no `.venv`.

---

## 2026-11-27: plan written

**Branch:** `feature/agents-and-evals`

**Done**
- Read `README.md`, `docs/split-plan.md` and `docs/original-approach.md`.
- Wrote [plan.md](plan.md) (Phases 1 to 8, assuming Step 0 is merged) and [decisions.md](decisions.md) (D-01 to D-22).

**Found in the repo while planning**
- `data/augments.json` has 592 augments with `effect_id` and `params`, but no description text, so offers can't show descriptions (D-14).
- `data/` doesn't record which traits pass the engine's checks. The "25 of 35" figure needs a small hand-kept file (D-14).
- `data/config.json` has `augments.rounds` at 2-1, 3-2 and 4-2, `realm.rounds` at 1-1 and 2-4 through 9-4, and `planning_timer.default_seconds` at 30, all as the split plan says.
- `rl/evaluate.py` has `EvalResult`, `LP_BY_PLACEMENT` and `scripted_policy(env, econ=...)`. `rl/opponents.py` has `STANDARD` and the other `EconStrategy` presets, which is what arm S needs (D-17).
- There's no `.venv` yet, so the legal-action list size wasn't measured. That's now the first step of Phase 4 (D-13).

**Needs Dev 1**
- D-17: a scripted-seat mode in the adapter for arm S.
- D-22: start the planner straight away when the replan flag is raised mid-round.

**Next:** Phase 1, `eval/tracing`, starting with the seed files.

# Bugs

Bugs found while working on SysTFT, newest first. Each entry says where it is, how it shows up, what's known about the cause, and its status. Fixed bugs stay listed with the change that fixed them.

| # | Bug | Area | Status |
|---|---|---|---|
| 7 | [Engine crash: native artifact inventory not a bijection](#7-engine-crash-native-artifact-inventory-not-a-bijection) | `engine/` (tft_rl) | Open, needs Dev 1 |
| 6 | [Opponent bots pick completed items as carousel components](#6-opponent-bots-pick-completed-items-as-carousel-components) | `rl/opponents.py` (tft_rl) | Open |
| 5 | [Arm S places 8th though the same bots place higher](#5-arm-s-places-8th-though-the-same-bots-place-higher) | arm S, scripted seat | Open, not investigated |
| 4 | [END_PLANNING note ignores equips onto the bench](#4-end_planning-note-ignores-equips-onto-the-bench) | `systft/agents.py` | Open, minor |
| 3 | [A pending choice could be held as if it ended the round](#3-a-pending-choice-could-be-held-as-if-it-ended-the-round) | `systft/agents.py` | Fixed (D-58) |
| 2 | [Pick schema broke Sol's prompt cache](#2-pick-schema-broke-sols-prompt-cache) | `systft/agents.py` | Fixed (D-57) |
| 1 | [Plans arrived rounds late](#1-plans-arrived-rounds-late) | `systft/agents.py` | Fixed (D-55) |

---

## 7. Engine crash: native artifact inventory not a bijection

- **Found:** 2026-11-28, `runs/after/arm_a/149905` (arm A with D-58), seed 149905.
- **Symptom:** the game fails at 6-2 with `ValueError: native artifact occurrence inventory is not a bijection`, raised at `engine/native_artifact_ownership.py:238`. `result.json` has `status: failed`. The seat was in the top 3 at the time.
- **What happened before it:** in 6-1 Jev equipped an Item Remover on a benched Rengar\*\* (`at bench 2`), then re-equipped Bloodthirster, Striker's Flail and Titan's Resolve on it. In 6-2 it bought another Rengar (3g) and ended planning; the crash followed.
- **Likely cause:** the engine's artifact ownership ledger and the items actually held (bag and units) disagree after an Item Remover on a bench unit, possibly combined with a star-up merge. Before D-58 the agent never used Item Removers, which may be why this path never ran.
- **Why it matters:** Phase 6 requires no failed games before the prompt freeze.
- **Status:** open. `engine/` must match tft_rl exactly, so the fix belongs in tft_rl. To reproduce: `uv run python scripts/run.py configs/arm_a.toml 149905 --out runs/repro` on `feature/agent-improvement` (the game diverges under the wall clock, so it may not recur on every run).

## 6. Opponent bots pick completed items as carousel components

- **Found:** 2026-11-28, in the run output of every arm A game.
- **Symptom:** warnings such as `policy for player 1 returned an unusable component choice ('DA_Deathblade' is not a component and cannot be combined); drawing at random`, also with `DA_KrakensFury`, for players 1, 5 and 7.
- **Likely cause:** the opponent policy in `rl/opponents.py` chooses a completed item where the engine asks for a component. The engine recovers by drawing at random, so games still finish, but the opponents' item choices aren't what their policy meant.
- **Status:** open. It's in tft_rl's code, copied into SysTFT.

## 5. Arm S places 8th though the same bots place higher

- **Found:** 2026-11-28, from the progress update (arm S 8th on dev seeds 1000 to 1003, mean 7.80 on the 20-seed check).
- **Symptom:** arm S plays the scripted STANDARD strategy, the same kind of bot as opponent seats 1 and 2 (`GreedyPolicy` with `STANDARD`), yet it finishes 8th almost every game while those seats don't.
- **Possible causes (unchecked):** the scripted seat goes through the temporary `play_scripted` path in `scripts/run.py` (D-17) rather than the opponents' path; it may run under the real-time round clock with a different action budget; or `scripted_policy` may differ from `GreedyPolicy`.
- **Why it matters:** A − S then mostly measures "avoids 8th", which weakens the main comparison.
- **Status:** open, not investigated.

## 4. END_PLANNING note ignores equips onto the bench

- **Found:** 2026-11-28, `runs/after/arm_a/149905` (labels like `Equip Item Remover on Rengar** at bench 2`).
- **Symptom:** the END_PLANNING note counts only `at board` equips, so equips onto bench units aren't listed as work left. D-58 assumed equips only target the board.
- **Status:** open, minor. Items on the bench help only once the unit is fielded, so leaving them out may be fine; decide when the executor notes are next tuned.

## 3. A pending choice could be held as if it ended the round

- **Found:** 2026-11-28, while moving the plan wait into `_PlanWait`.
- **Symptom:** D-51's hold compared the decision with `end_planning(legal)`, which returns the first legal action when a pending choice hides END_PLANNING. Resolving a Lucky Item Chest or other required choice could then be held as if it ended the round.
- **Fix:** D-58. `_end_index()` looks for the END_PLANNING label itself, so a pending choice is never held. Test: `test_a_pending_choice_is_never_held`.

## 2. Pick schema broke Sol's prompt cache

- **Found:** 2026-11-28, from cache usage in `runs/hold` and `runs/primer`.
- **Symptom:** 8 of 11 Sol cache misses were augment or carousel picks, each rewriting 7 to 10K tokens at $2.50/M: $0.04 to $0.08 a game.
- **Cause:** the pick schema listed the offer's own indices, and the gateway caches the response schema ahead of the instructions, so a new set of indices missed the cache.
- **Fix:** D-57, one fixed `PICK_SCHEMA`. Verified in `runs/before`: 1 miss in two games (the first call of a game), no pick fallbacks.

## 1. Plans arrived rounds late

- **Found:** 2026-11-28, 20-seed check run.
- **Symptom:** 129 of 143 plans arrived after the round they were asked for (up to 6 rounds late), and 101 triggers were skipped because Sol was still busy.
- **Cause:** Jev ended each planning phase in a few seconds while Sol took 9 s median and 20 s at p95.
- **Fix:** D-55. Trigger rounds hold END_PLANNING until the plan lands, capped by the round timer. In `runs/hold`, every game's first plan landed in its own round.

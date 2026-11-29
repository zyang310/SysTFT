# Bugs

Bugs found while working on SysTFT, newest first. Each entry says where it is, how it shows up, what's known about the cause, and its status. Fixed bugs stay listed with the change that fixed them.

| # | Bug | Area | Status |
|---|---|---|---|
| 14 | [AUTO_PLACE fields duplicate copies of one champion](#14-auto_place-fields-duplicate-copies-of-one-champion) | `rl/opponents.py` (tft_rl), `systft/env/tft.py` | Open |
| 13 | [Jev ends rounds with an open board slot](#13-jev-ends-rounds-with-an-open-board-slot) | `prompts/executor.md`, `systft/agents.py` | Fixed (D-63, `feature/play-fixes`) |
| 12 | [Plan hold releases on the wrong plan and covers only one round](#12-plan-hold-releases-on-the-wrong-plan-and-covers-only-one-round) | `systft/agents.py` (`_PlanWait`) | Fixed (D-63, `feature/play-fixes`) |
| 11 | [Reroll note says "roll" while the bench is full](#11-reroll-note-says-roll-while-the-bench-is-full) | `systft/agents.py` | Fixed (D-63, `feature/play-fixes`) |
| 10 | [Jev never sells, so the bench fills and stays full](#10-jev-never-sells-so-the-bench-fills-and-stays-full) | `prompts/executor.md`, `systft/agents.py` | Fixed (D-63, `feature/play-fixes`) |
| 9 | [AUTO_PLACE swaps leave ranged units in front and tanks in back](#9-auto_place-swaps-leave-ranged-units-in-front-and-tanks-in-back) | `rl/opponents.py` (tft_rl), `systft/env/tft.py` | Worked around (D-63, `feature/play-fixes`) |
| 8 | [README describes an MCP tool server that no game uses](#8-readme-describes-an-mcp-tool-server-that-no-game-uses) | `README.md`, `systft/tools.py` | Open, docs |
| 7 | [Engine crash: native artifact inventory not a bijection](#7-engine-crash-native-artifact-inventory-not-a-bijection) | `engine/` (tft_rl) | Open, needs Dev 1 |
| 6 | [Opponent bots pick completed items as carousel components](#6-opponent-bots-pick-completed-items-as-carousel-components) | `rl/opponents.py` (tft_rl) | Open |
| 5 | [Arm S places 8th though the same bots place higher](#5-arm-s-places-8th-though-the-same-bots-place-higher) | arm S, scripted seat | Open, not investigated |
| 4 | [END_PLANNING note ignores equips onto the bench](#4-end_planning-note-ignores-equips-onto-the-bench) | `systft/agents.py` | Open, minor |
| 3 | [A pending choice could be held as if it ended the round](#3-a-pending-choice-could-be-held-as-if-it-ended-the-round) | `systft/agents.py` | Fixed (D-59) |
| 2 | [Pick schema broke Sol's prompt cache](#2-pick-schema-broke-sols-prompt-cache) | `systft/agents.py` | Fixed (D-58) |
| 1 | [Plans arrived rounds late](#1-plans-arrived-rounds-late) | `systft/agents.py` | Fixed (D-56) |

---

## 14. AUTO_PLACE fields duplicate copies of one champion

- **Found:** 2026-11-28, `runs/fixes/arm_a/88888` (arm A with D-63, 7th).
- **Symptom:** from 4-1 the board held two Leona\*\*, two Diana\*\* and two Fiddlesticks\*\* at times, with Sejuani (the plan's Solar unit) on the bench.
- **Cause:** AUTO_PLACE ranks units by (star, cost) (`_strength` in `rl/opponents.py`) and ignores duplicates, but `engine/traits.py` counts a trait once per distinct champion, so a second copy adds no trait. It also overrides the plan: Sol's notes asked to field Sejuani for Solar.
- **Status:** open. The SysTFT-side option is the D-63 housekeeping step: before the round ends, swap a fielded duplicate for the best benched unit that isn't on the board, preferring targets.

## 13. Jev ends rounds with an open board slot

- **Found:** 2026-11-28, `runs/play/a/arm_a/88888` (arm A on main `5350765` plus trace-only offer logging, 4th, out at 5-7).
- **Symptom:** Jev reached level 9 in 5-5 but fought 5-5, 5-6 and 5-7 with 8 units while 9 sat on the bench. AUTO_PLACE (index 183638) was offered each time and was Jev's second choice (0.32, 0.23, 0.19) behind END_PLANNING.
- **Fix:** D-63. AUTO_PLACE is taken without a model call whenever the board has open slots and the bench has units. Test: `test_open_board_slots_are_filled_without_asking_jev`.

## 12. Plan hold releases on the wrong plan and covers only one round

- **Found:** 2026-11-28, `runs/play/a/arm_a/88888` (arm A on main `5350765` plus trace-only offer logging, 4th, out at 5-7).
- **Symptom:** HP fell to 38 at 5-4 and Jev flagged a replan. Sol's answer ("Cancel level nine; roll now") was asked in 5-4 but recorded at 6-1. Meanwhile Jev followed the old plan: 13 XP buys (52g) in 5-5 to reach level 9, leaving 12g, then lost 5-5, 5-6 and 5-7 (38 to 0 HP).
- **Timeline (wall clock):** 5-4's carousel trigger and Jev's first three replan flags were skipped (`planner_busy`): Sol was still on the late 5-3 plan. Jev's END_PLANNING was held at 1.8 s; the 5-3 plan landed at 6.8 s, which released the hold; the runner then started the 5-4 replan, and Jev ended the round at 7.3 s. Rounds 5-5 to 5-7 took 15 s in all, and the plan landed at 22 s.
- **Cause:** `_PlanWait._waiting()` compares the number of plans with a baseline, so any plan landing releases the hold, including an older one. A replan started from a held step's flag doesn't reset the baseline. And only trigger rounds hold, so while a plan is in flight Jev can play several fast rounds on the old plan.
- **Also seen:** 27 replan flags skipped as `planner_busy` in this game (16 in 148295), and 3 plans answered that the flag was premature. Jev flags vague future conditions (for example "Before leveling at 6-2, request reassessment if ..."), which keeps Sol busy when a real replan is needed.
- **Fix:** D-63. The wait ends only on a plan based on the round it was asked for (or later), asks again when an older plan lands, carries into later rounds, and expires after 60 s. Each replan_if condition is flagged at most once a stage. Tests: `test_an_older_plan_landing_asks_again_instead_of_ending_the_wait`, `test_the_plan_wait_carries_into_the_next_round`, `test_a_due_plan_stops_holding_after_its_time_to_live`.
- **Follow-up (2026-11-29):** the first D-63 version still ended the wait when a replan was flagged after the round's own plan had landed, since a plan "based on this round" was already in the ledger (`runs/fixes/arm_a/1003`, 5-4: Jev then played 5-5 to 5-7 in 3 s). The wait now counts only plans written since the request. Test: `test_a_replan_after_this_rounds_plan_landed_waits_for_the_next_one`.

## 11. Reroll note says "roll" while the bench is full

- **Found:** 2026-11-28, `runs/play/a/arm_a/148295` (arm A on main `5350765`, 8th, out at 5-1).
- **Symptom:** with the bench at 9 of 9, Jev rerolled 27 times in 4-1 and 11 times in 4-4, buying 3 units in 4-1 and none in 4-4. Gold fell from 62 (3-7) to 6 (4-4) while the board didn't change from 3-5 to the end.
- **Cause:** the D-59 reroll note ("{n}g above the plan's floor: roll") looks only at gold, HP and the roll floor. A full bench blocks a buy unless the copy merges, so most of those shops couldn't be bought from.
- **Also:** in `runs/play/a/arm_a/88888`, 17 of 30 rerolls were made with 8 or 9 units on the bench.
- **Fix:** D-63. With a full bench the note says a new shop can only merge copies and to sell first.

## 10. Jev never sells, so the bench fills and stays full

- **Found:** 2026-11-28, `runs/play/a/arm_a/148295` (arm A on main `5350765`, 8th, out at 5-1).
- **Symptom:** the bench held 8 or 9 units from 3-2 to the end (Karma, Shen, Sejuani, two Scuttlecrabs, spare Krug and Hecarim, Mama Beak). Five of Sol's plans from 3-1 to 4-4 said to sell Karma, Shen, Sejuani and the Scuttlecrabs; Jev sold one unit in the whole game (3-1).
- **Also:** in `runs/play/a/arm_a/88888` the bench was full from 2-2 and Jev sold 5 units all game; 3 of them were in 5-1, when Sol named the units ("Sell Alistar singles"). Plans that said "sell unrelated bench clutter" got no sells.
- **Cause:** `prompts/executor.md` has no selling rule, only "Don't sell a target unit", and `annotations()` gives sells no note. Sol's notes are the only place selling is asked for, and Jev doesn't act on them.
- **Fix:** D-63. Sell notes mark bench units that aren't targets, the carry, 2-stars or one of a pair; the END_PLANNING note lists them when the bench is nearly full; `executor.md` rule 7 says to sell them. Test: `test_units_the_plan_has_no_use_for_are_marked_for_selling`.

## 9. AUTO_PLACE swaps leave ranged units in front and tanks in back

- **Found:** 2026-11-28, `runs/play/a/arm_a/148295` (arm A on main `5350765`, 8th, out at 5-1).
- **Symptom:** from 3-5 on, Krug (Tank, range 1) stood in the back row and Varus, Xayah (range 4) and both Murkwolfs stood in the front row; Cinderling (the carry) was the only unit placed by role.
- **Cause:** `_field_choice` in `rl/opponents.py` (called by `_auto_place_choice` in `systft/env/tft.py`) places a bench unit on a free hex by role, but when the board is full it swaps the stronger bench unit onto the weaker board unit's hex, whatever their roles. The chain in this game: Karma (ranged) took the back hex (-3,7) in 1-2, Scuttlecrab replaced it, Krug replaced Scuttlecrab in 2-3; Varus took Shen's front hex in 3-1 and Xayah took Alistar's in 3-5. Nothing repositions units afterwards, and `executor.md` tells Jev not to move units by hand.
- **Also in 88888:** Diana\*\* (melee, holding Infinity Edge and Bloodthirster) stood in the back row from 3-2 to the end, and Yorick\*\* (melee) too until 5-1. Six of Sol's plans said "Frontline Diana"; Jev never moved her. Across the game 26% of fielded units were on the wrong row (40% in 148295).
- **Also:** `_strength` ranks by (star, cost), so a 2-star 1-cost (Varus\*\*) always beats the plan's 1-star 3-cost target (Mama Beak), which sat on the bench.
- **Status:** worked around in D-63: before a round ends, the executor moves melee units to rows 4 and 5 and ranged units to rows 6 and 7 (swapping a misplaced pair), without a model call. The swap path itself is still in tft_rl's `rl/opponents.py`, so the opponents' boards have the same problem. Tests: `test_melee_and_ranged_units_swap_rows_before_the_round_ends`, `test_a_lone_misplaced_unit_moves_to_a_free_hex_in_its_rows`.

## 8. README describes an MCP tool server that no game uses

- **Found:** 2026-11-28, while checking the README.
- **Symptom:** `README.md` lists an "MCP tool server" among the parts of the harness (line 39), says each agent has its own tools (line 37), says the env calls are what the tool server's `legal_actions` and `act` tools use (line 138), and describes `systft/tools.py` as each agent's tool list (line 185).
- **What's true:** `systft/tools.py` (`HarnessTools`, built on `mcp==2.3.0`, from Dev 1's harness core, 2026-11-27) exists and is tested by `tests/test_harness_tools.py`, but nothing else imports it. The round loop (`systft/runner.py`) calls the environment and ledger directly; Sol answers with a strict `response_format` schema and Jev with typed questions, both defined in `systft/agents.py`.
- **Cause:** D-11 chose one model call per decision over agents driving the MCP server in a multi-turn loop (round-trips inside a 30-second round), and D-41 replaced the one-tool idea with a response schema. The README and D-11's "schemas come from `systft/tools.py`" weren't updated.
- **Status:** open. Either correct the README (and D-11), or remove `tools.py`, its test and the `mcp` dependency, which is Dev 1's code and needs their agreement.

## 7. Engine crash: native artifact inventory not a bijection

- **Found:** 2026-11-28, `runs/after/arm_a/149905` (arm A with D-59), seed 149905.
- **Symptom:** the game fails at 6-2 with `ValueError: native artifact occurrence inventory is not a bijection`, raised at `engine/native_artifact_ownership.py:238`. `result.json` has `status: failed`. The seat was in the top 3 at the time.
- **What happened before it:** in 6-1 Jev equipped an Item Remover on a benched Rengar\*\* (`at bench 2`), then re-equipped Bloodthirster, Striker's Flail and Titan's Resolve on it. In 6-2 it bought another Rengar (3g) and ended planning; the crash followed.
- **Likely cause:** the engine's artifact ownership ledger and the items actually held (bag and units) disagree after an Item Remover on a bench unit, possibly combined with a star-up merge. Before D-59 the agent never used Item Removers, which may be why this path never ran.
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
- **Symptom:** the END_PLANNING note counts only `at board` equips, so equips onto bench units aren't listed as work left. D-59 assumed equips only target the board.
- **Status:** open, minor. Items on the bench help only once the unit is fielded, so leaving them out may be fine; decide when the executor notes are next tuned.

## 3. A pending choice could be held as if it ended the round

- **Found:** 2026-11-28, while moving the plan wait into `_PlanWait`.
- **Symptom:** D-51's hold compared the decision with `end_planning(legal)`, which returns the first legal action when a pending choice hides END_PLANNING. Resolving a Lucky Item Chest or other required choice could then be held as if it ended the round.
- **Fix:** D-59. `_end_index()` looks for the END_PLANNING label itself, so a pending choice is never held. Test: `test_a_pending_choice_is_never_held`.

## 2. Pick schema broke Sol's prompt cache

- **Found:** 2026-11-28, from cache usage in `runs/hold` and `runs/primer`.
- **Symptom:** 8 of 11 Sol cache misses were augment or carousel picks, each rewriting 7 to 10K tokens at $2.50/M: $0.04 to $0.08 a game.
- **Cause:** the pick schema listed the offer's own indices, and the gateway caches the response schema ahead of the instructions, so a new set of indices missed the cache.
- **Fix:** D-58, one fixed `PICK_SCHEMA`. Verified in `runs/before`: 1 miss in two games (the first call of a game), no pick fallbacks.

## 1. Plans arrived rounds late

- **Found:** 2026-11-28, 20-seed check run.
- **Symptom:** 129 of 143 plans arrived after the round they were asked for (up to 6 rounds late), and 101 triggers were skipped because Sol was still busy.
- **Cause:** Jev ended each planning phase in a few seconds while Sol took 9 s median and 20 s at p95.
- **Fix:** D-56. Trigger rounds hold END_PLANNING until the plan lands, capped by the round timer. In `runs/hold`, every game's first plan landed in its own round.

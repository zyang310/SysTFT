# Bugs

Bugs found while working on SysTFT, newest first. Each entry says where it is, how it shows up, what's known about the cause, and its status. Fixed bugs stay listed with the change that fixed them.

| # | Bug | Area | Status |
|---|---|---|---|
| 24 | [Five augments give whole-number damage amp, up to 36x damage](#24-five-augments-give-whole-number-damage-amp-up-to-36x-damage) | `data/augments.json` (tft_rl) | Fixed (D-75) |
| 23 | [A replan raised as a round opens queues behind that round's plan and holds the round a second time](#23-a-replan-raised-as-a-round-opens-queues-behind-that-rounds-plan-and-holds-the-round-a-second-time) | `systft/runner.py`, `systft/agents.py` | Open, measured |
| 22 | [A plan's new carry gets the old carry's items but is never fielded](#22-a-plans-new-carry-gets-the-old-carrys-items-but-is-never-fielded) | `prompts/planner.md`, `prompts/executor.md`, `systft/agents.py` | Open |
| 21 | [Lobby games aren't reproducible from the seed](#21-lobby-games-arent-reproducible-from-the-seed) | `systft/env/multi.py`, `rl/env.py` | Open, measured |
| 20 | [Each seat action costs about a second, mostly fingerprinting the player per candidate action](#20-each-seat-action-costs-about-a-second-mostly-fingerprinting-the-player-per-candidate-action) | `rl/env.py`, `engine/board_transitions.py` (tft_rl), `systft/env/` | Fixed (D-75) |
| 19 | [Lobby seats skip D-67's combat-phase plan requests while two or more are alive](#19-lobby-seats-skip-d-67s-combat-phase-plan-requests-while-two-or-more-are-alive) | `systft/env/multi.py` | Fixed (D-75) |
| 18 | [`run_scripted` misfiles a lobby seat's rounds and can end without a placement](#18-run_scripted-misfiles-a-lobby-seats-rounds-and-can-end-without-a-placement) | `systft/runner.py` | Fixed (D-75) |
| 17 | [`SeatEnvironment.action_label` reads the shared match without the lobby lock](#17-seatenvironmentaction_label-reads-the-shared-match-without-the-lobby-lock) | `systft/env/multi.py` | Fixed (D-75) |
| 16 | [Scripted lobby seats skip their policy's component-anvil choice](#16-scripted-lobby-seats-skip-their-policys-component-anvil-choice) | `systft/env/multi.py` | Fixed (D-75) |
| 15 | [Lobby seats' wall clocks run while they wait for another seat's engine call](#15-lobby-seats-wall-clocks-run-while-they-wait-for-another-seats-engine-call) | `systft/env/multi.py`, `systft/env/tft.py` | Fixed (D-75) |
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

## 24. Five augments give whole-number damage amp, up to 36x damage

- **Found:** 2026-11-29, writing augment descriptions from the engine parameters (`systft/augment_text.py`).
- **Symptom:** `damage_amp` is a fraction (0.08 is +8%), and combat multiplies damage by `1 + damage_amp` (`engine/combat.py:2017`). Five augments carry it as a whole number, and `board_bonuses` gives it to every unit on the board: Ascension (`TFT9_Augment_Commander_Ascension`, 35, so 36x damage), Final Ascension and Partial Ascension (`TFT9_Augment_Commander_*`, 20, so 21x), Charge Transfer I (7, so 8x) and Charge Transfer II (10, so 11x). All five are in the offer pool. The `DA_` versions of Ascension (0.35) and Partial Ascension (0.2) are on the right scale.
- **Related, smaller:** seven augments give a flat `health` that looks like a fraction or a per-stack value, so it does almost nothing: Glass Cannon I and II (`TFT_Augment_GlassCannon*`, +0.8 HP), Find Your Center (+0.25), Late Game Scaling (+0.12), Quality Over Quantity (+0.07), Upward Mobility (+2) and Care Package (+4). Several augments also give 0.07% to 0.35% attack speed, which looks like a per-stack value.
- **Cause:** the fetched values keep Riot's units (whole-number percentages, multipliers) for effects whose hooks aren't implemented, and the stat fallback reads them as our units.
- **Fixed:** the five values in `data/augments.json` are now fractions, matching the `DA_` versions of the same augments (35 to 0.35, 20 to 0.2, 7 to 0.07, 10 to 0.1). The descriptions follow, so Ascension now reads "+35% damage amp". `tests/test_augment_text.py` fails if any augment gives a percentage stat of 1 or more. Recorded in `docs/dev2/dev1-differences.md` #14, since a re-fetch of Dev 1's data would bring the whole numbers back.
- **Status:** fixed for damage amp (D-75). The small flat-HP values are left as they are: they do almost nothing, and their intended meaning isn't known.

## 23. A replan raised as a round opens queues behind that round's plan and holds the round a second time

- **Found:** 2026-11-29, eight-seat arm A lobby on seed 1000 (`runs/lobby-a-check/arm_lobby_a/1000/`).
- **Symptom:** 19 of 78 written plans missed their target round, against 5% in D-72's single-seat check. 17 of the 19 were requested during their own target round. Typical timeline (seat 1, 4-1): the stage plan requested during the 3-7 fight is in flight, and Jev raises a replan 0.5 s into 4-1. The replan is queued (`queued: true`), aimed at 4-1 too. The round holds 15.9 s for the stage plan, then the queued replan starts a second full plan (about 20 s) and the round holds again for 11 s until the 3 s margin. That plan lands in 4-2. 18 of 77 held seat-rounds were held twice or more.
- **Cost:** in a lobby a round lasts as long as its longest hold. Rounds with a hold took 9.4 of the game's 10.2 min of planning time, and the game took 12.1 min against the 10-minute target. Sol isn't slower: full plans took a median 20 s, as in the 2-seat game.
- **Cause (likely):** the replan comes from Jev's first call in the round, made against the previous plan before the new one lands. D-67 keeps it as the pending request and D-72 holds for it because its target is the current round. Not lobby-specific: a single-seat arm A control game on the same tree and seed (`runs/lobby-a-check/single/arm_a/1000/`, 5th, 4.6 min) missed 2 of 10 plans the same way (a replan queued behind a plan for the same round, then a second hold that ran out). The 2-seat and 8-seat lobbies missed 21% and 24%. So this comes from the merged `main` (D-74), whose replan questions on Jev's first call D-72's 5% predates. A lobby only makes it cost more, because every seat waits for the longest hold.
- **Status:** open. Fix ideas: drop a pending replan, or don't hold for it, when the plan that lands for the same target round was started after the replan's reason was observed; or don't ask Jev for replans while a plan for the current round is in flight.

## 22. A plan's new carry gets the old carry's items but is never fielded

- **Found:** 2026-11-29, `runs/lobby-a-check/arm_lobby_a_two/1000/seat0` (2-seat arm A lobby, seat 0 placed 8th).
- **Symptom:** Sol's 4-1 stage plan (v4) switched the carry from Akali** (fielded, holding Bloodthirster and Titan's Resolve) to Brambleback, a 1-star on the bench. It put Akali** (the only fielded unit with items) and Ornn** on `sell_list`, and assigned Bloodthirster, Titan's Resolve and Deathblade to Brambleback. Jev sold both and equipped all three items on Brambleback* at bench 3. Brambleback stayed on the bench from 4-1 until the seat was eliminated at 4-5, although v4, v5 and v6 all listed it first in `board_now`. AUTO_PLACE always preferred 2-star units, and Jev never fielded it by hand. Three completed items didn't fight for the rest of the game, and HP went 27, 15, 3, 0.
- **Cause (known so far):** D-73 only stops Item Remover transfers to unfielded units. Equipping a completed item onto a benched unit gets no note, and nothing makes sure a `board_now` carry that holds items is fielded. The planner also sold the fielded holder for a 1-star replacement mid-loss-streak.
- **Status:** open. Fix ideas: warn on equips to a unit that isn't fielded, as D-73 does for Item Remover; have the housekeeping field a `board_now` unit holding completed items in place of a weaker non-plan unit; tell the planner not to sell a fielded item holder for a benched 1-star.

## 21. Lobby games aren't reproducible from the seed

- **Found:** 2026-11-29, comparing two eight-seat `lobby_s` games on seed 149905 (`/private/tmp/systft-first-lobby/arm_lobby_s/149905/` and `runs/lobby-speed-check/arm_lobby_s/149905/`). Both ended `ok` with the same placements, `[3, 8, 5, 4, 7, 6, 1, 2]`.
- **Symptom:** the seats' traces (ignoring `t_wall`) match through 3-3 and then diverge. At 3-4 every seat's start board is identical, but the first buy or reroll inside the round differs: seat 0 bought Murkwolf in one game and Vi in the other, and seats 4 and 6 rerolled in one and bought in the other. From 3-5 on, HP and shops differ as well. Single-seat games are unaffected: arm S on 149905 matched the pre-change run event for event.
- **Cause:** seats act in whatever order their threads take the lobby lock. Rerolls and purchases draw on the shared `match.rng` and the shared pool (`TFTEnv.step` passes `self.match.rng` to `executor.apply`), so a different interleaving gives different shops. The two games also ran on slightly different code (the second added the per-mask fingerprint reuse), but the divergence comes from seat order. The fingerprint reuse is checked by the single-seat identical trace and the mask-equality test.
- **Status:** open. It matters for scripted lobbies only if a seed has to reproduce a game. For arm A it's inherent, because model latency decides the order anyway. Fix idea if needed: under the `sim` clock, let scripted seats act in a fixed order (for example, a round-robin turn per action) instead of lock order.

## 20. Each seat action costs about a second, mostly fingerprinting the player per candidate action

- **Found:** 2026-11-29, timing scripted lobbies for the eight-seat plan (scratch script driving `Lobby` seats one after another, seed 149905, `sim` clock).
- **Symptom:** every action a seat takes through the action interface costs about 1 s by stage 3 to 4, about 0.6 s choosing (mask and policy) and 0.4 s applying, for 1 seat or 8. A 1-seat scripted game makes about 120 such actions (about 2 min). With 8 seats the actions run one after another under the lobby lock, so the game reached only 4-1 in 9.8 min, at about 2 min per round by then. That rules out a 10-minute eight-seat game.
- **Cause (cProfile, 1-seat game):**
  - `TFTEnv.action_mask` was 65% of the run. It is called twice per action: once by the seat's policy (or `legal_actions`), and once more by `TFTEnv._info` after every `step`. SysTFT never reads the second result (`info["action_mask"]`).
  - Inside the mask, `ActionSpace.legal_mask` previews every candidate equip and move. In one game that was 42,848 `can_equip_occurrence_from_bag` calls and 17,181 `can_move_to_board` calls.
  - Each preview builds a `BoardTransition`, whose `_fingerprint` (`engine/board_transitions.py:146`) re-runs whole-player ownership validators: Sprykin capabilities (1M calls), native trait grants and Teemo transport. `_fingerprint` alone was 74% of the run, though the player doesn't change while one mask is built.
  - Fights are cheap. `_finish_round`, all bot planning plus combat for the round, was about 17% of the run, and combat about 8%.
- **Fixed** (D-75): `TFTEnv(info_mask=False)` skips the unused mask in both SysTFT adapters, and `ActionExecutor.legal_mask` reuses one player fingerprint across its previews (`previewing_action_mask`); applying a transition still fingerprints live state. An eight-seat `lobby_s` game on 149905 now takes 6.6 min run alone (`runs/lobby-speed-confirm/`), against 4-1 in 9.8 min before. Single-seat arm S on 149905 matched the pre-change trace event for event, 2.1 min before and 1.2 min after.
- **Status:** open. The user approved engine changes for this on 2026-11-29. The plan (`feature/agent-game`, Step 6):
  - cache `_fingerprint` and `validate_owned_inventory` for the length of one `legal_mask` call, since the player doesn't change while a mask is built;
  - cache `action_mask()` on the env until the match changes, so `step`'s unused `info["action_mask"]` isn't built a second time.

  Both changes are to be listed in the README as local changes on top of tft_rl, and passed to Dev 1.

## 19. Lobby seats skip D-67's combat-phase plan requests while two or more are alive

- **Found:** 2026-11-29, reading `systft/env/multi.py` after the D-74 merge, while replanning the eight-seat work. Not reproduced yet: no lobby test runs agent seats with combat observers.
- **Symptom (expected):** in a lobby with two or more live agent seats, no seat starts a stage plan as the previous fight begins (D-67), so Sol's stage plans start a round later than in a single-seat game. Once all but one seat are eliminated, the survivor suddenly gets the combat-phase requests. Arm A lobby seats would plan on a different schedule from single-seat arm A, and D-72's holds would last longer.
- **Cause:** `Lobby._finish_round` calls `before_combat` only when `len(self._phase_seats) == 1`. With several seats, the hook would run on whichever seat's thread closed the round last, and `_Game.on_combat` touches that seat's runner state, so it is skipped instead.
- **Fixed** (D-75): `Lobby._finish_round` calls every live seat's `before_combat` before the fight, under the lobby lock, on the thread that closed the round. This is safe because every other seat's runner is then blocked in `wait_ready`, and each callback only starts a planner request. Tested with two fake-model seats (`test_all_external_seats_get_their_snapshot_before_combat`).
- **Status:** open. Fix idea: before combat, under the lobby lock, have `_finish_round` take each live seat's snapshot and next round and queue them on that seat. Each seat's thread then delivers its own `on_combat` when it next wakes in `wait_ready`. Test with a 2-seat lobby: both seats see each combat boundary, on their own threads.

## 18. `run_scripted` misfiles a lobby seat's rounds and can end without a placement

- **Found:** 2026-11-29, reading `systft/runner.py` while checking the eight-seat plan. Not reproduced yet: no lobby test runs `run_scripted`.
- **Symptom (expected):** for a lobby seat, `run_scripted`:
  - records the "end" board before the fight has run;
  - files each round's first decision and action under the previous round, and takes the "start" board after that first action;
  - can call `scripted_action()` for a seat that has just been eliminated;
  - raises "the environment ended without a placement" when the game ends on another seat's action.
- **Cause:** the loop assumes the round's fight runs inside the seat's own `END_PLANNING` act, as in `TftEnvironment`. In a lobby, the fight runs when the last seat ends planning. `state = env.state()` after the act still shows the old round, and the next `scripted_action()` blocks until the new round opens (or the seat is done), so the old `state` and `round_id` are used for the new round's first action.
- **Fixed** (D-75): `run_scripted` waits for the seat after reset and after each action, re-reads state, and falls back to `env.placement`. Checked on 2-seat and 8-seat `lobby_s` games.
- **Status:** open. Fix: at the top of each loop, wait until the seat is ready or done (`_Game.wait_ready`'s logic, as a shared helper), then re-read `state` and check `env.done`. Take the "end" board after that wait. Fall back to `env.placement`, as `run_game` does. The wait does nothing for a single seat, so arm S games don't change.

## 17. `SeatEnvironment.action_label` reads the shared match without the lobby lock

- **Found:** 2026-11-29, reading `systft/env/multi.py` while checking the eight-seat plan.
- **Symptom (expected):** a race in lobby games that use `run_scripted`: a seat's label for an action could be built while another seat's thread is changing the match, for example during a carousel pick.
- **Cause:** `SeatEnvironment` wraps `state`, `offers`, `legal_actions`, `act`, `close_round` and `scripted_action` in `lobby.lock`, but not `action_label`, which reads the player and match through `describe_action` and `_mechanic_label`. `run_scripted` calls it once per action.
- **Fixed** (D-75): `SeatEnvironment.action_label` reads the match under the lobby lock.
- **Status:** open. Fix: override `action_label` in `SeatEnvironment` to take `self.lock`.

## 16. Scripted lobby seats skip their policy's component-anvil choice

- **Found:** 2026-11-29, reading `systft/env/multi.py` while reviewing the eight-seat plan. Not reproduced yet: no lobby test plays a scripted seat through a component anvil and compares it with the single-seat game.
- **Symptom (expected):** a lobby seat given a strategy with `SeatEnvironment.use_strategy` resolves component anvils differently from the same strategy in the single-seat `TftEnvironment`, so an arm S seat in a lobby isn't quite arm S.
- **Cause:** `TftEnvironment.__init__` calls `register_external_policy`, and `TFTEnv.reset` copies it onto the new `_AgentSeat`, whose `choose_component` hook delegates to the policy. `SeatEnvironment.use_strategy` never registers the policy, and `Lobby.reset` builds a fresh `_AgentSeat()` without setting `external_policy`, so the hook isn't installed.
- **Fixed** (D-75): `TftEnvironment.use_strategy` builds and registers the policy for both adapters, and `Lobby.reset` copies it onto each seat's `_AgentSeat`.
- **Status:** open. Fix: have `use_strategy` call `register_external_policy`, and have `Lobby.reset` set `external_policy = env._external_policy` on each seat's `_AgentSeat`.

## 15. Lobby seats' wall clocks run while they wait for another seat's engine call

- **Found:** 2026-11-29, reading `systft/env/multi.py` while planning eight-agent lobbies. Not reproduced yet: every lobby test runs under `sim`.
- **Symptom (expected):** under `wall` or `wall-paused`, a lobby seat loses planning time whenever another seat holds the lobby lock. The simulator takes about a second per `act` or `legal_actions` call by stage 4, so with eight seats one call can wait several seconds, and a 30-second round can be mostly spent waiting.
- **Cause:** `TftEnvironment._simulator_time()` pauses only the calling seat's clock, and only once it is inside the call. `SeatEnvironment.legal_actions`, `act`, `close_round` and `scripted_action` take `lobby.lock` before that pause starts, so the time spent blocked on the lock counts against the seat.
- **Fixed** (D-75): `SeatEnvironment._match_access` tries the lobby lock without blocking, and if another seat holds it, waits inside `_simulator_time` so the wait isn't charged. Each seat now has its own clock lock. Tested with `test_waiting_for_simulator_access_is_free_on_wall_clock`.
- **Status:** open. Fix idea: pause the seat's clock before it acquires the lobby lock (a wall-clock hold around the lock wait), so each seat is charged for its own model time and nothing else. Test with a fake slow engine call on one seat and check that the other seat's `seconds_left` doesn't move.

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

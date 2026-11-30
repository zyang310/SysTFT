# Eight-seat harness handoff

Continue on `feature/agent-game` in the existing SysTFT checkout. HEAD at handoff is `d956e51`. Keep the working tree, including the new `configs/lobby_s.toml` and `configs/lobby_a.toml`. The edits to `BUGS.md` predate this implementation.

## Resume here

The scripted eight-seat work is done and verified (2026-11-29, see Verified). The 2-seat and 8-seat arm A checks are done (see Verified). The 8-seat game took 12.1 min. A single-seat control showed that `BUGS.md` #23 comes from the merged `main`, not the lobby. Recorded as D-75 and merged into `main`, together with the lobby replay page and the augment descriptions. Next: fix #23, then re-time the 8-seat arm A game before changing the timer or the 10-minute target.

```sh
.venv/bin/python -m systft play lobby_a 1000 --out runs/lobby-a-after-23
```

## Implementation

- `scripts/run.py`, `systft/runner.py`, and `systft/cli.py` wire the seat list to one match, give each seat its own trace and result, retain completed seats on failure, and retry a failed match. Arm A gets a separate planner, executor, ledger and configured plan hold per seat.
- `systft/env/multi.py` and `systft/env/tft.py` share scripted policy setup, register the resolution hook on reset, synchronize match reads, and exclude lock acquisition waits from the seat clock. Combat callbacks submit each seat's plan before the fight. The runner refreshes state at carousel and round boundaries.
- `rl/env.py` provides the default-on info mask option. Both SysTFT adapters turn it off. `rl/action.py` and `engine/board_transitions.py` reuse a fingerprint during one read-only mask build. Applying a transition still fingerprints live state.
- `scripts/analyze.py` excludes lobby seats from independent single-seat placement statistics. Individual replays and traces are readable by folder.

## Verified

- Single-seat arm A control on seed 1000, same tree (`runs/lobby-a-check/single/arm_a/1000/`): 5th, 4.6 min, $0.28. 2 of 10 plans missed their round by #23's pattern, so #23 comes from the merged `main`, not from the lobby.
- Eight live arm A seats on seed 1000 (`runs/lobby-a-check/arm_lobby_a/1000/`, 2026-11-29): `ok` in 12.1 min, over the 10-minute target. Placements exactly 1 to 8 (seats 0 to 7: 1, 6, 5, 7, 8, 3, 4, 2), $2.02 total, $0.19 to $0.34 a seat. 19 of 78 plans missed their target round, and 3 plan requests failed on the gateway (one disconnect, two 60 s timeouts). Rounds with a plan hold took 9.4 of the 10.2 min of planning time; rounds without one took 1 to 10 s. Most misses and double holds come from a replan queued behind the stage plan (`BUGS.md` #23). Sol's full plans took a median 20 s, the same as in the 2-seat game. #22 showed up briefly in four seats (1 or 2 round ends with an item-holding unit benched).
- Two live arm A seats on seed 1000 (`runs/lobby-a-check/arm_lobby_a_two/1000/`, 2026-11-29): `ok` in 6.1 min. Seat 0 placed 8th after 22 rounds ($0.20); seat 1 won after 40 rounds ($0.35); $0.55 total. Combat-phase plan requests fired on both seats (3 and 6), so the #19 fix works live. Holds: seat 0 had 7 (6 answered, 86 s), seat 1 had 15 (12 answered, 213 s). 4 of 19 written plans missed their target round. All four were requested at the start of a stage-4 round, and their hold ran out before the plan landed. D-72 measured 5% over 20 single-seat games, so watch this in the eight-seat game; one game is too few to call it. The bot warning `unusable component choice` (player 6) is the known tft_rl issue already in `BUGS.md`.
- Eight-seat `lobby_s` on seed 149905, run alone with both optimizations: 6.6 min, every seat `ok`, placements exactly 1 to 8, and seat 3's `show` and `view` work (`runs/lobby-speed-confirm/arm_lobby_s/149905/`). The two games from the earlier handoff also finished `ok` with placements 1 to 8: 15.2 min (mask opt-out only, run alongside tests) and 8.1 min (both optimizations, run alongside the other game).
- Lobby games aren't reproducible from the seed. Seats act in lock order and share `match.rng` and the pool, so the first two runs diverge from round 3-4 and the solo run placed differently (`BUGS.md` #21). Single-seat games are unaffected.
- Full suite on the final tree: 283 passed. The live-view server test needs a localhost bind, so it was run outside the sandbox. Ruff check is clean and `git diff --check` is clean. `ruff format` flags `tft.py`, `runner.py` and two test files, but those were already unformatted on `main`.
- A real two-seat scripted game completed. Seats 0 and 1 placed seventh and eighth. Both traces had matching round boundaries and seat 1's replay rendered. Artifacts are under `/private/tmp/systft-first-lobby/arm_lobby_two/149905/`.
- On single-seat arm S, seed 149905, all 284 trace events matched the pre-change run after removing wall timestamps. Placement was seventh in both. The CLI reported 2.1 minutes before and 1.2 minutes after. Baseline and optimized artifacts are in `/private/tmp/systft-baseline-e611/` and `/private/tmp/systft-speed-check-single/`.
- The two-seat arm-A integration test completed with fake models. Targeted tests passed for combat callbacks, wall-clock contention, mask equality around a shared-pool buy and carousel, retry after partial failure, and the held-out seed guard. No paid model calls were made.

## Remaining verification

1. Done for two and eight seats, plus a single-seat control (see Verified). Next: fix #23 (it also affects single-seat arm A), then re-time eight seats. Keep the 30-second arm A timer. Record wall time, cost, and plans that missed their target round. Live runs need provider network access and cost money: about $0.60 for two seats and about $2.50 for eight, going by D-72's $0.30 a game.
2. Done: recorded as D-75 and merged into `main`.

# Dev 2 plan

Step 0 (`harness/contracts`, commit `90b5c5d` on main) is merged into this branch. Decisions are numbered `D-xx` and explained in [decisions.md](decisions.md).

## Starting point

From Step 0:

- `systft/env/base.py`: `Environment`, `ActResult`, `GameState` (a plain dict), `LegalAction` (`tuple[int, str]`), `Offer` (`kind` and `choices`), and `OfferChoice` (`index`, `name`, `description`)
- `systft/env/mock.py`: a three-round mock with one augment round
- `systft/ledger.py`: `Plan`
- `systft/agents.py`: `StepDecision`, `Planner`, `Executor`, `ScriptedPlanner`, `ScriptedExecutor`
- `systft/tracing.py`: `TraceEvent`, where `kind` is a plain `str`
- `configs/arm_a.toml`: `arm`, `agent_seats`, `[planner]` and `[executor]` (each with `model` and `prompt`), and `[clock]` (`mode`, and `[clock.sim]` costs)
- `pyproject.toml`: `systft*` is packaged, with `anthropic==2.14.0` and `mcp==2.3.0`
- `tests/test_harness_contracts.py`

Step 0's decisions:
- The adapter will offer `AUTO_PLACE`, and Jev also sees the raw `PLACE` actions.
- Arm S uses tft_rl's `STANDARD` strategy.
- `SimulatedClock` charges 0.5 s per action and 0 s for `END_PLANNING`.

## Order at a glance

| Phase | Branch | Waits on | Unblocks |
|---|---|---|---|
| 1 | `eval/tracing` (with `seeds/`) | nothing | 3, every later run |
| 2 | `agents/model-client` | nothing | 4 |
| 3 | `eval/runner-baseline` | 1, Dev 1's `env/adapter` | arm S runs, power check |
| 4 | `agents/prompts` | 2 | 5 |
| 5 | `harness/arm-a` (shared) | 3, 4, Dev 1's `harness/round-loop` | 6 |
| 6 | tuning on dev seeds, then freeze | 5 | 7 |
| 7 | held-out runs | 6 | 8 |
| 8 | analysis and writeup | 7 | done |

Phases 2 and 3 can swap: if `env/adapter` hasn't merged when Phase 1 is done, do Phase 2 first (D-01).

---

## Phase 1: tracing and seeds

**Branch:** `eval/tracing`. **Files:** `systft/tracing.py`, `seeds/`, `tests/test_tracing.py`.

1. **Commit the seed lists first** (D-02):
   - `seeds/heldout.txt`: 50 seeds, 100000 to 100049.
   - `seeds/dev.txt`: 20 seeds, 1000 to 1019.
   - One seed per line, with a `#` header comment saying how they were chosen and that held-out is for final runs only.
2. **`Tracer(run_dir, game_id, meta=None)`** (D-23):
   - `emit(event)` appends one JSON line to `trace.jsonl` under a lock and flushes (D-05).
   - `write_result(result)` writes `result.json`. It's called for failed games too, from a `finally` (D-04).
   - It's a context manager, so a crash still closes the file and writes a `failed` result.
   - `meta` goes into every result. A rerun in the same folder renames the old files instead of overwriting them.
3. **Event payload conventions** (D-03). Keep Step 0's `kind` values and add detail in `payload`:
   - `model_call`: `model`, `role`, `tokens_in`, `tokens_out`, `tokens_cache_read`, `tokens_cache_write`, `latency_s`, and `outcome`, one of `ok`, `retry`, `fallback`, `timeout`, `rate_limited` or `error`. A `retry` also has `reason` (D-24)
   - `action`: `indices`, `applied`, `dropped`, and `status`, one of `applied`, `denied` or `late`
   - `plan`: `version`, `based_on_round`, `late`
   - `pick`: `offer_kind`, `choice`, `defaulted`
   - `trigger`: `reason`, `skipped`
   - `timeout`: `closed_by_harness`

   D-24 says what each one means when counted.
4. **`result.json` schema** (D-04): `game_id`, `arm`, `seed`, `status` (`ok` or `failed`), `error`, `placement`, `rounds_played`, `git_sha`, `prompts_sha`, `config_sha`, the model ID for each role (`planner_model`, `executor_model`), `clock`, `started_at`, `ended_at`, and `summary`. `result_meta(config_path, seed)` builds the fields known before the game (D-25).
5. **`summarize(trace_path) -> dict`**, with the counts the split plan lists: tokens by agent and kind (cost comes later, from a price table, per D-06), model calls, steps per round, timer cutoffs, picks defaulted at the deadline, denied actions, plan versions, late plans, planner calls skipped, and the retry and fallback counts. Its result is the `summary` in `result.json`; a bad event gives an error there instead of losing the result (D-26).

**Tests:**
- A hand-written trace gives the expected summary counts.
- Two threads emitting 500 events each give 1,000 valid lines.
- An exception inside the context manager still writes `result.json` with `status: failed`.

**Done when:** tests pass, `ruff` is clean, and the seed files are merged before any prompt file exists.

---

## Phase 2: model client

**Branch:** `agents/model-client`. **Files:** `systft/models.py` (D-07), `configs/pricing.toml`, `tests/test_models.py`, `tests/fixtures/replies/`.

1. **Role settings** (D-08). Keep Step 0's `model` and `prompt` keys under `[planner]` and `[executor]`, and add optional keys next to them: `thinking`, `max_tokens`, `timeout_s` and `max_retries`. `ModelClient` is built from one role table. The defaults are:
   - Jev's settings: `claude-haiku-5-5`, no thinking
   - Sol's settings: `claude-opus-5-5`, with extended thinking
   
   Check the model IDs and parameters against the SDK docs for `anthropic==2.14.0` when writing this.
2. **`ModelClient(profile, mode, fixtures_dir, tracer)`**:
   - `call(system, messages, tools=None, tool_choice=None) -> ModelReply`
   - `ModelReply` holds `text`, `tool_calls`, `usage` (in, out, cache read, cache write) and `latency_s`.
3. **Prompt caching:** add cache breakpoints after the system prompt plus cheat sheet, and after the ledger's stable prefix. The ledger's `render()` keeps that prefix stable (Dev 1).
4. **Errors:** raise typed errors, `ModelTimeout`, `ModelRateLimited` and `ModelError`. Retry 429, 5xx and overloaded errors with exponential backoff plus jitter, up to the profile's `max_retries` (D-10). Every attempt emits a `model_call` event.
5. **Record and replay** (D-09). `SYSTFT_MODEL_MODE` is `live`, `record` or `replay`, and tests force `replay`.
   - The key is the SHA-256 of the canonical request JSON: model, system, messages, tools, tool_choice, thinking and max_tokens.
   - A miss in replay mode raises; it never falls through to the API.
   - `scripts/record_fixtures.py` records the fixtures again after a prompt change.
6. **`configs/pricing.toml`**: price per million tokens for each model ID, for input, output, cache read and cache write. Only `analyze.py` and `summarize` read it (D-06). `summarize` has no cost yet, so add it here (D-26).

**Tests** (replay only):
- A stored reply comes back the same.
- All usage fields are filled in.
- A fake transport that sleeps past `timeout_s` raises `ModelTimeout` within about `timeout_s` plus 1 second.
- A fake 429 then 200 gives one `retry` event and one `ok` event.
- A replay miss raises.
- `configs/arm_a.toml` loads into two clients. A role table without the new keys gets the defaults.

**Done when:** tests pass with the network disabled.

---

## Phase 3: arm S runner

**Branch:** `eval/runner-baseline`. **Files:** `scripts/run.py`, `scripts/analyze.py`, `configs/arm_s.toml`, `tests/test_runner_baseline.py`. **Waits on** Dev 1's `env/adapter`.

1. **Arm S path** (D-17, **needs Dev 1**). Arm S reaches the scripted seat through the adapter, for example `TftEnvironment(agent_strategy="STANDARD")`, so `scripts/` never imports `engine/` or `rl/`. It writes the same `trace.jsonl` and `result.json` as the agent arms. Arm S runs under the `sim` clock, since scripted seats act instantly (D-18).
2. **`scripts/run.py ARM_CONFIG SEED_FILE [--games N] [--workers W] [--out runs/]`**:
   - One process per game. Each worker builds its own environment and agents.
   - Skip games whose `result.json` already has `status: ok`, so a run can resume.
   - Lists several arm configs in one call and interleaves them seed by seed (D-19).
   - Prints a one-line progress report per game: arm, seed, placement, minutes taken and tokens.
   - In `live` mode, refuses to run on `seeds/heldout.txt` unless `--final` is passed (D-21).
3. **`scripts/analyze.py RUN_DIRS... --out docs/results/`** (D-20):
   - Per arm: number of games and failures, mean placement with a 95% bootstrap interval, top-4 and win rate with Wilson intervals, tokens and cost per game, steps per round, timer cutoffs, denied actions, plan versions and latency percentiles.
   - Between arms: the paired-by-seed difference in mean placement, with a bootstrap interval and Holm-corrected p-values for the three planned contrasts.
   - Writes Markdown tables and a `summary.json`.
   - Reuse `LP_BY_PLACEMENT` and the interval approach in `rl/evaluate.py`, through the adapter or by copying the small table in, so the import boundary holds.
4. **Start arm S on dev seeds right away**, then on held-out seeds. Arm S makes no model calls and its prompts aren't tuned, so running it on held-out seeds early is safe, and its placement SD feeds the power check in D-20.

**Tests:**
- Arm S plays two seeded games under `sim`, and both reach a placement.
- `analyze.py` runs on those two games and writes the tables.
- Running again skips games that are already done.

**Done when:** arm S's held-out results are in `docs/results/arm_s.md`, and the measured SD is recorded in the log.

---

## Phase 4: agents and prompts

**Branch:** `agents/prompts`. **Files:** `systft/agents.py`, `prompts/`, `scripts/build_cheat_sheet.py`, `configs/arm_{a,b,c}.toml`, `tests/test_agents.py`, `tests/test_cheat_sheet.py`.

1. **Measure first** (D-13). In a seeded game, log the state's size as text and the legal-action count and label sizes at 2-1, 3-2, 4-2 and 5-1. These numbers decide the state format and whether `PLACE` actions get grouped.
2. **Cheat sheet** (D-14, D-15). `scripts/build_cheat_sheet.py` writes `prompts/cheat_sheet_jev.md` and `prompts/cheat_sheet_sol.md` from `data/`:
   - Both: champion cost, traits and role; trait breakpoints; item recipes; shop odds by level; XP needed per level; the Set 18 mechanics the agent can act on (Lucky Chests, Elderwood)
   - Sol only: augment names by tier
   - Engine gaps come from `prompts/engine_status.toml`, a small hand-kept list with its source noted. Traits that don't pass the engine's checks are marked `[engine: incomplete]`.
   - The output is deterministic, with sorted keys and no timestamps, and a header names the `data/VERSION.json` it came from.
3. **State renderer** (D-12). `render_state(state) -> str` turns `GameState` into compact text. The trace keeps the full JSON.
4. **Output schemas** (D-11). Each role gets one tool, forced where the API allows it:
   - Jev: `step(actions: list[int], replan: str | null)`
   - Sol: `write_plan(Plan fields)`, and `pick(choice: int, reason: str)`
   
   Take names and JSON schemas from `systft/tools.py`, so the two can't drift.
5. **`ModelPlanner(client, prompt, cheat_sheet)`** implements `Planner`:
   - `pick` makes one short call with no ledger history beyond the current plan, because it has to beat the deadline.
   - `plan` makes one call. A plan that fails `Plan` validation gets one retry with the error, then falls back to the previous plan (D-16).
6. **`ModelExecutor(client, prompt, cheat_sheet)`** implements `Executor`:
   - `step` makes one call. The batch is rejected if any index isn't in the current legal list; that gets one retry with the error, then falls back to `END_PLANNING` (D-16).
   - `round_line` uses a template and makes no model call (D-22).
7. **Prompts:** `prompts/sol.md` and `prompts/jev.md`, each with role, inputs, output tool, rules and two short examples. The Jev prompt says that indices are stable, that later actions in a batch can become illegal, and to watch `seconds_left` and `actions_left`.
8. **Arm configs.** Each arm swaps the full block of model settings for one role (`model`, `thinking`, `max_tokens`, `timeout_s` and `max_retries`) and changes nothing else. A test checks this (D-08).

   | Arm | Planner settings | Executor settings | Prompts |
   |---|---|---|---|
   | A | Sol | Jev | `sol.md` / `jev.md` |
   | B | Sol | Sol | `sol.md` / `jev.md` |
   | C | Jev | Jev | `sol.md` / `jev.md` |

**Tests** (replay only):
- A well-formed reply parses into `StepDecision` and into `Plan`.
- A bad index gives one retry, then the fallback, and both are counted.
- A plan that fails validation keeps the previous plan.
- The cheat sheet names every champion in `data/champions.json` and every trait in `data/traits.json`.
- Every ID in `engine_status.toml` exists in `data/`.
- Building the cheat sheet twice gives the same bytes.
- Arms A, B and C differ only in the blocks of model settings described in step 8.

**Done when:** tests pass, and the agents play the mock environment end to end through Dev 1's `run_game` in replay mode.

---

## Phase 5: arm A integration (shared)

**Branch:** `harness/arm-a`, with Dev 1.

1. `scripts/run.py configs/arm_a.toml seeds/dev.txt --games 1` runs `run_game` with the real environment, agents and tracer.
2. Play one game under `wall-paused`, then one under `wall`. Write down in the log the minutes per game, tokens per game, Sol calls, steps per round, cutoffs and cache hit rate.
3. Fix what breaks. Each fix goes in the owner's files.
4. Estimate the held-out budget from those numbers: hours, tokens and cost for 4 arms × 50 games, plus the untimed control. Record it in the log, and cut scope if it doesn't fit (D-19).

**Done when:** both games finish with `status: ok` and the budget is agreed.

---

## Phase 6: tuning on dev seeds, then freeze

1. Change prompts, parsing and the cheat sheet using **dev seeds only**. Each round of changes runs arms A, B and C on 5 to 10 dev seeds.
2. Track fallback rate, denied actions, cutoffs and late plans. These are bugs to fix, not results.
3. Stop when fallbacks are under about 2% of steps and no game fails. Then freeze (D-21):
   - Tag `prompts-frozen-v1`.
   - Record `prompts_sha` in the log.
   - From here on, `analyze.py` flags any held-out game whose `prompts_sha` doesn't match.

**Done when:** the tag exists and the configs are frozen with it.

---

## Phase 7: held-out runs

1. Run arms A, B and C on `seeds/heldout.txt` under `wall`, interleaved by seed, with the same worker count for every arm (D-19). Arm S is already done from Phase 3.
2. Then run the untimed control under `wall-paused`. Run all three arms if the budget allows; otherwise run arm A only.
3. Watch the progress line and the 429 counts. If rate limits climb, lower `--workers` for every arm at once, and note it in the log.
4. Run failed games again only for infrastructure failures, such as a network error. Game-logic failures stay in the data as failures.

**Done when:** each arm has 50 results, with failures counted and explained.

---

## Phase 8: analysis and writeup

1. `scripts/analyze.py runs/arm_* --out docs/results/`, with the tables committed.
2. Check per-arm latency before reading placement: if one arm saw much worse provider latency, say so (D-19).
3. Write the experiments and results sections of `docs/index.md`: setup, arms, seeds, clock, metrics, the main table, effect sizes, token cost, and threats to validity (engine gaps, seed divergence, sample size from D-20).
4. Make the results slides in `docs/slides/`.

**Done when:** the sections are merged and every number in them comes from `docs/results/`.

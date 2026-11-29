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
- `pyproject.toml`: `systft*` is packaged, with `anthropic==2.14.0` and `mcp==2.3.0`. Since 2026-11-27, `anthropic` is replaced by `openai==3.50.0` and a direct `httpx2>=2.12,<3`, because Sol is OpenAI's model (D-36).
- `tests/test_harness_contracts.py`

Step 0's decisions:
- The adapter will offer `AUTO_PLACE`, and Jev also sees the raw `PLACE` actions.
- Arm S uses tft_rl's `STANDARD` strategy.
- `SimulatedClock` charges 0.5 s per action and 0 s for `END_PLANNING`.

## What Jev is

Jev is **TypeSafe's Jev decision model**, not a fast chat model (D-27). Sol is **OpenAI's GPT-6.1 Sol** (`gpt-6.1-sol`) on UNC's gateway, a reasoning model, not a Claude model (D-36). This shapes every phase that touches a model.

| | Jev (TypeSafe) | Sol (`gpt-6.1-sol`) |
|---|---|---|
| Output | Typed answers only. `choice` picks exactly one option from up to 255. `noul` gives a yes probability. `score` gives a level on an ordered scale. No free text, no tool calls. | Text, or JSON that follows a strict schema, through Chat Completions |
| Input | `state` (a string, JSON object or list of texts) plus a map of `questions`, each with `instructions` and `criteria`. Context of 262,144 tokens. | Messages and a response schema |
| Reasoning | None | Always on. `effort` is `low`, `medium`, `high` or `xhigh`. |
| Speed and cost | About 0.1 to 0.3 s per call, around $0.00002 per call | Seconds to tens of seconds. The gateway's price isn't known. |
| Extra signal | Calibrated `confidence` and `probabilities` for each answer | Reasoning token counts |
| Not documented | Caching, streaming, seeds, rate limits | Rate limits and billing on the gateway |

Source: the AI/ML API Jev reference, the Spring AI TypeSafe post and the Pydantic AI decision-model docs (D-27). Only the AI/ML API page has a full request and response schema. Confirm which endpoint we'll call before Phase 2 (D-27, open).

What this changes:
- **One action per Jev step**, picked with one `choice` question. Each condition in the plan's `replan_if` becomes a `noul` question (D-28).
- **The legal-action list has a hard limit of 255 options.** Above that, Jev chooses in two stages (D-29).
- **Bad indices can't happen** with Jev, so its fallback path only handles API errors (D-16).
- **Jev can't write a plan in text.** In arm C it builds the `Plan` from menus (D-31).
- **One executor task, written two ways.** Sol as executor (arm B) keeps the LLM `step` tool and may batch actions (D-30).
- **Tokens can't be compared across providers.** Cost and latency are the efficiency measures (D-32).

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

**Branch:** `agents/model-client`. **Files:** `systft/models.py` (D-07), `configs/pricing.toml`, `configs/arm_a.toml`, `scripts/record_fixtures.py`, `tests/test_models.py`, `tests/fixtures/replies/`.

> **Sol is `gpt-6.1-sol` on UNC's gateway** (D-36, revised). Steps 1 to 3 were first built for Claude and are reworked in step R before steps 4 to 6.

0. **Done: TypeSafe directly** (D-27), `POST https://api.typesafe.ai/v1/systemone` with `TYPESAFE_API_KEY`. The first live call is saved in `tests/fixtures/replies/typesafe_probe.json`.

   **0b. Done: Sol probe** (D-36). One live Chat Completions call to `gpt-6.1-sol` with a strict response schema, saved as `tests/fixtures/replies/openai_probe.json`. D-36 has the results.

1. **Role settings** (D-08). Keep Step 0's `model` and `prompt` keys under `[planner]` and `[executor]`, and add optional keys next to them: `provider` (`openai` or `typesafe`), `base_url`, `api_key_env`, `effort`, `max_output_tokens`, `timeout_s` and `max_retries` (D-33, D-36). The defaults are:
   - Jev's settings: `provider = "typesafe"`, `model = "jev-1.14.0"`, pinned to a version rather than the floating `jev-latest`, with `timeout_s = 3`, `max_retries = 1`, and no `effort` or `max_output_tokens`
   - Sol's settings: `provider = "openai"`, `model = "gpt-6.1-sol"`, `effort = "medium"`, `max_output_tokens = 16000`, `timeout_s = 60`, `max_retries = 2`, and `api_key_env = "OPENAI_API_KEY"`. `base_url` comes from `OPENAI_ENDPOINT` when not set.

   `provider` is inferred from the model name: `gpt-` gives `openai`, `jev-` gives `typesafe`.

   **R. Replace the Claude backend** (D-36):
   - In `systft/models.py`, rebuild `LlmClient` on the gateway's Chat Completions path, over the same plain HTTPS transport that `DecisionClient` uses.
   - Change `configs/arm_a.toml`'s planner block to Sol's settings above.
   - Replace the made-up Claude reply in the tests with the 0b probe reply.
   - Done 2026-11-27: `anthropic==2.14.0` in `pyproject.toml` is replaced by `openai==3.50.0` and `httpx2>=2.12,<3`.
2. **Two backends behind one module** (D-27, D-36):
   - `LlmClient.call(instructions, input, schema=None, schema_name="reply") -> LlmReply`, which holds `text`, `data` (the parsed JSON, or nothing if it doesn't parse), `message` (the assistant message, to send back on a retry), `usage`, `finish_reason`, `model_resolved` and `latency_s`.
   - `DecisionClient.decide(state, questions) -> DecisionReply`, which holds `answers` (by question key: the value, `confidence` and `probabilities`), `usage` (in and out), `usd_reported` (normally empty), `model_resolved` and `latency_s`. A `noul` answer has no `confidence` or `probabilities`. It uses plain HTTPS (`httpx2`) to the endpoint from step 0, with the base URL and the key's environment variable taken from config.
   - `make_client(role_table)` picks the backend from `provider`.
3. **Prompt caching applies to Sol only** (D-35, D-36). Order every Sol request so the stable parts come first: instructions plus cheat sheet, then the ledger's stable prefix (Dev 1's `render()`, split at `## Current plan` by `ledger_blocks()`), then the changing state. The instructions are cached automatically; the ledger prefix needs the `prompt_cache_breakpoint` that `ledger_blocks()` puts on it. The client also sends a `prompt_cache_key`. TypeSafe documents no caching. Jev's calls are cheap enough that this doesn't matter, but measure its latency against the size of `state` in Phase 4.
4. **Errors, shared by both backends:** `ModelTimeout`, `ModelRateLimited` and `ModelError`. Retry 429, 5xx and overloaded errors with backoff plus jitter, up to `max_retries` (D-10). Every attempt emits a `model_call` event. Each attempt has a wall-clock deadline, and clients take `role`, `tracer` and a per-call `context` (D-37). Sol calls also record `tokens_reasoning`, which is already inside `tokens_out`. TypeSafe calls set `tokens_cache_read` and `tokens_cache_write` to 0, and add `usd_reported` only if the reply has one (D-32).
5. **Record and replay** (D-09). `SYSTFT_MODEL_MODE` is `live`, `record` or `replay`, and tests force `replay`.
   - The key is the SHA-256 of the JSON of `provider` and the full request body, keys in the order sent (D-38).
   - A miss in replay mode raises.
   - `scripts/record_fixtures.py` records both backends again.
6. **`configs/pricing.toml`**: price per million tokens for each model ID, dated. `gpt-6.1-sol` lists $2 input, $0.10 cached input, $2.50 cache write and $10 output, with input and cache rates doubled and output at 1.5x above 272K input tokens, which our prompts never reach. Price Jev too, since the direct reply has no cost (`usd_reported` wins if present). Add cost to `summarize` (D-26, D-32, D-39). These are list prices; the gateway's billing isn't known.

**Tests** (replay only):
- Both backends return a stored reply unchanged.
- All usage fields are filled in; a TypeSafe reply has its cache fields set to 0.
- A fake transport that sleeps past `timeout_s` raises `ModelTimeout` within about `timeout_s` plus 1 second, on both backends.
- A fake 429 then 200 gives one `retry` event and one `ok` event.
- A replay miss raises.
- `configs/arm_a.toml` gives one `LlmClient` (planner) and one `DecisionClient` (executor).
- The Sol probe reply parses: its JSON content becomes `data`, cached tokens are moved out of `tokens_in` (D-24), reasoning tokens are recorded once, and `model_resolved` is set.
- A role table with a Claude model name or a `thinking` key is an error.

**Done when:** tests pass with the network disabled, and the endpoint decision is in D-27.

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
   - Per arm: number of games and failures, mean placement with a 95% bootstrap interval, top-4 and win rate with Wilson intervals, cost per game and latency by role (D-32), tokens by role, steps per round, timer cutoffs, denied actions, plan versions and latency percentiles.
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

The four agent classes, one per role and backend:

| | LLM backend (Sol's settings) | Decision backend (Jev's settings) |
|---|---|---|
| **Planner** | `LlmPlanner`: arms A and B | `DecisionPlanner`: arm C (D-31) |
| **Executor** | `LlmExecutor`: arm B (D-30) | `DecisionExecutor`: arms A and C (D-28) |

`make_planner(role_table)` and `make_executor(role_table)` choose the class from `provider`.

1. **Measure first** (D-13, D-29). In a seeded game, log at 2-1, 3-2, 4-2 and 5-1: the legal-action count, how many are over the 255 limit, the label sizes, and the state's size as JSON and as text. Also time a live Jev call with and without the cheat sheet in `state`. These numbers settle D-12, D-13 and D-15.
2. **Cheat sheet** (D-14, D-15). `scripts/build_cheat_sheet.py` writes from `data/`:
   - `prompts/cheat_sheet_sol.md`: champion cost, traits and role; trait breakpoints; item recipes; shop odds by level; XP per level; Lucky Chests and Elderwood; augment names by tier
   - `prompts/cheat_sheet_jev.json`: the same facts minus augments, as a JSON object, because Jev's `state` takes structured JSON (D-12)
   - `prompts/plan_menus.toml`: the menus for `DecisionPlanner` (D-31). It holds the `EconStrategy` presets from `rl/opponents.py` (`STANDARD`, `FAST8`, `SLOWROLL6`, `SLOWROLL7`, `HYPERROLL`), copied by the build script so they can't drift, plus a fixed list of `replan_if` conditions.
   - Engine gaps come from `prompts/engine_status.toml`. Output is deterministic, and a header names the `data/VERSION.json` it came from.
3. **Inputs per backend** (D-12). `render_state(state) -> str` gives compact text for the LLM backend. The decision backend sends `{"state": GameState, "plan": current plan, "rules": cheat_sheet_jev}` as a JSON object. The trace keeps the full JSON either way.
4. **One executor task, written two ways** (D-30). `prompts/executor.md` holds the task once: goals, how to follow the plan, and the timer and action budget. It's rendered into each backend's format:
   - For `DecisionExecutor`: the `instructions` of the `action` and `replan_*` questions.
   - For `LlmExecutor`: the system prompt, with the `step(actions, replan)` tool, whose schema comes from `systft/tools.py` (D-11).

   `prompts/planner.md` is handled the same way, for `LlmPlanner` and `DecisionPlanner`. The per-backend wrappers stay a few lines long and identical across arms.
5. **`DecisionExecutor`** (D-28, D-29). Each `step` is one `decide` call with these questions:
   - `action`: `choice`, with keys set to the legal action indices and `criteria` set to their labels. If more than 255 are legal, first a `category` choice (buy, sell, reroll, level, place, auto-place, items, end planning, other), then `action` within that category, two calls in all.
   - `replan_<i>`: one `noul` per condition in the current plan's `replan_if`. If any probability reaches `replan_threshold` (config, default 0.8), the condition's text becomes `StepDecision.replan`.
   - It returns `StepDecision(actions=[index], replan=...)`. The `action` event's payload also records `confidence` and the top three `probabilities`.
   - A key outside the legal list can't come back, but it's checked anyway. On an API error: one retry, then `END_PLANNING` (D-16).
6. **`LlmExecutor`** (D-30): one call with the forced `step` tool, up to `max_batch` actions (default 5). A bad index gets one retry with the error, then `END_PLANNING` (D-16).
7. **`LlmPlanner`**: `write_plan` and `pick` tools, as before (D-11). `pick` makes one short call. A plan that fails `Plan` validation gets one retry, then the previous plan is kept.
8. **`DecisionPlanner`** (D-31). `pick` is one `choice` over the offer's choices. `plan` is one `decide` call with these questions:
   - `econ`: a `choice` among the presets; its `level_targets` and `roll_floors` are copied into the `Plan`
   - `carry`: a `choice` among the champions, plus `none`
   - `unit_<id>`: one `noul` per champion. The top 8 at or above `unit_threshold` become `target_units`.
   - `item_<id>`: one `noul` per completed item. The top 4 become `item_priorities`.
   - `replan_<k>`: one `noul` per menu condition. Those at or above the threshold become `replan_if`.
   - `notes` is empty, and the version and `based_on_round` are filled in by the code.
9. **`round_line`** uses a template on every executor, with no model call (D-22).
10. **Arm configs.** Each arm swaps the full block of model settings for one role (`provider`, `model`, `effort`, `max_output_tokens`, `timeout_s`, `max_retries`) and changes nothing else. A test checks this (D-08). The decision thresholds and `max_batch` go in a shared `[agents]` table that's identical in every arm.

    | Arm | Planner | Executor |
    |---|---|---|
    | A | `LlmPlanner` (Sol) | `DecisionExecutor` (Jev) |
    | B | `LlmPlanner` (Sol) | `LlmExecutor` (Sol) |
    | C | `DecisionPlanner` (Jev) | `DecisionExecutor` (Jev) |

**Tests** (replay only):
- `DecisionExecutor`: a stored answer becomes `StepDecision([index])`; a replan probability of 0.85 sets `replan` and 0.5 doesn't; a 300-action legal list takes the two-stage path.
- `LlmExecutor`: a bad index gives one retry, then the fallback, and both are counted.
- `DecisionPlanner`: stored answers build a `Plan` that passes validation, and its econ fields equal the chosen preset.
- `LlmPlanner`: a plan that fails validation keeps the previous plan.
- `plan_menus.toml` presets equal `rl/opponents.py`'s. Tests may import `rl/`; `systft/` may not.
- The cheat sheets name every champion and trait in `data/`. Every ID in `engine_status.toml` exists. Building twice gives the same bytes.
- Arms A, B and C differ only in the blocks of model settings.

**Done when:** tests pass, and each arm's agents play the mock environment end to end through Dev 1's `run_game` in replay mode.

---

## Phase 5: arm A integration (shared)

**Branch:** `harness/arm-a`, with Dev 1.

1. `scripts/run.py configs/arm_a.toml seeds/dev.txt --games 1` runs `run_game` with the real environment, agents and tracer.
2. Play one game under `wall-paused`, then one under `wall`. Write down in the log:
   - minutes per game, and cost per game by role
   - Sol calls and their latency
   - Jev latency, as median and p95
   - steps per round
   - whether rounds end on the 50-action cap, the timer or `END_PLANNING`
   - cutoffs, and Sol's cache hit rate

   Jev is fast enough that the action cap, not the timer, may end most rounds. If so, say so in the log, because it changes what "under a round timer" means for arm A.
3. Fix what breaks. Each fix goes in the owner's files.
4. Estimate the held-out budget from those numbers: hours, tokens and cost for 4 arms × 50 games, plus the untimed control. Record it in the log, and cut scope if it doesn't fit (D-19).

**Done when:** both games finish with `status: ok` and the budget is agreed.

---

## Phase 6: tuning on dev seeds, then freeze

1. Change prompts, parsing and the cheat sheet using **dev seeds only**. Each round of changes runs arms A, B and C on 5 to 10 dev seeds.
2. Track fallback rate, denied actions, cutoffs and late plans. These are bugs to fix, not results. For Jev, also track the confidence of its `action` answers and how often a replan fires.
3. Tune the `[agents]` thresholds (`replan_threshold`, `unit_threshold`, the top-k counts) on dev seeds only. They freeze with the prompts.
4. Stop when fallbacks are under about 2% of steps and no game fails. Then freeze (D-21), pinning Jev's model version:
   - Tag `prompts-frozen-v1`.
   - Record `prompts_sha` in the log.
   - From here on, `analyze.py` flags any held-out game whose `prompts_sha` doesn't match.

**Done when:** the tag exists and the configs are frozen with it.

The freeze has been redone as the agents changed: `prompts-frozen-v1` (D-54), then D-60, then `prompts-frozen-v3` (D-64, 2026-11-29), which is current. D-64 lists what is still to do before the held-out runs.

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
3. Write the experiments and results sections of `docs/index.md`:
   - Setup, arms, seeds, clock and metrics.
   - State that Jev is a typed decision model, not a chat LLM.
   - The main table, effect sizes, and cost and latency per role (D-32).
   - Threats to validity: engine gaps, seed divergence, sample size (D-20), arm C's menu-limited planner (D-31), and the different action granularity of arms A and B (D-30).
4. Make the results slides in `docs/slides/`.

**Done when:** the sections are merged and every number in them comes from `docs/results/`.

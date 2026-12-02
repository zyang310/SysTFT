# Dev 2 decisions

Each entry gives the choice, the options that were weighed, why, and what it costs. Status is **decided**, **open** (settle at the step named) or **needs Dev 1** (a change to Dev 1's files or a shared type; goes in a small PR that Dev 1 reviews).

---

### D-01 Branch order: tracing, then whichever of the runner or model client can start
**Status:** decided

- **Choice:** `eval/tracing` comes first. Then `eval/runner-baseline` if Dev 1's `env/adapter` has merged, and `agents/model-client` if not. `agents/prompts` comes last.
- **Why:** tracing waits on nothing, and every run needs it. Getting arm S running early does two things: it starts the baseline the brief asks for first, and it measures the spread in placement that the sample-size check needs (D-20). The model client waits on nothing either, so it fills the gap while the adapter isn't ready.
- **Cost:** none. It's only the order of work within the split plan's merge steps.

### D-02 Seed lists: fixed, separate ranges, committed first
**Status:** decided

- **Choice:** held-out is 100000 to 100049 and dev is 1000 to 1019. They're committed on the first branch, before any prompt exists.
- **Options:** random seeds drawn once, or low seeds such as 0 to 49.
- **Why:** `rl/evaluate.py` defaults to `range(episodes)`, so tft_rl's scripted strategies were most likely tuned on low seeds. A range far from those, and from dev, avoids overlap. A plain range can be checked at a glance and needs no recorded random state. Committing it first proves the list was fixed before tuning.
- **Cost:** none.

### D-03 Trace detail goes in the payload, not new `kind` values
**Status:** decided

- **Choice:** keep Step 0's six `kind` values. Denied actions, retries, fallbacks, rate limits and errors are fields in `payload`, such as `action.status` and `model_call.outcome`.
- **Options:** add new kinds to the shared `TraceEvent` in a shared PR.
- **Why:** this needs no change to Step 0 types and no work from Dev 1. Each count is still one filter, for example `kind == "model_call" and payload.outcome == "fallback"`.
- **Cost:** the payload fields have to be written down, in `plan.md` Phase 1 and in the `tracing.py` docstring, because the type can't enforce them.

### D-04 `result.json` is always written and records provenance
**Status:** decided

- **Choice:** write it from a `finally`, with `status` set to `ok` or `failed`. It includes `git_sha`, `prompts_sha`, `config_sha` and the model ID for each role.
- **Why:** the split plan says failed games must be kept, and leaving them out would make the arms look better than they are. The hashes let `analyze.py` check that every held-out game used the frozen prompts (D-21).
- **Cost:** a little bookkeeping. A dirty working tree is recorded as `<sha>-dirty`.

### D-05 Tracer: a lock and a flush on every event
**Status:** decided

- **Choice:** append one line under a `threading.Lock` and flush each time.
- **Options:** a queue and a writer thread.
- **Why:** a game emits hundreds of events, not millions, so the lock never contends in practice. Flushing each event means a crash loses nothing. A writer thread would add shutdown ordering bugs for no gain.
- **Cost:** about one syscall per event, which doesn't matter next to model latency.

### D-06 Store tokens; work out cost later
**Status:** decided

- **Choice:** traces hold raw token counts by type (in, out, cache read, cache write). Cost comes from `configs/pricing.toml` in `summarize` and `analyze.py`.
- **Why:** prices change and can be wrong. Keeping cost out of the raw data means a price fix needs only a rerun of `analyze.py`, not of any games.
- **Cost:** `pricing.toml` has to be kept up to date by hand, and its date goes in the results table.

### D-07 The model client lives in `systft/models.py`
**Status:** decided

- **Choice:** split it out from the start, which the split plan allows if `agents.py` grows too large.
- **Why:** the client (transport, retries, replay) and the agents (prompts, parsing) change for different reasons and are tested separately. Tests of the client then never load prompts.
- **Cost:** one more file in Dev 2's area. Dev 1 doesn't import it.

### D-08 An arm swaps a role's whole block of model settings
**Status:** decided; revised 2026-11-27 after Step 0 merged

- **Choice:** a role's model settings are `model`, `thinking`, `max_tokens`, `timeout_s` and `max_retries`. Arm B's executor copies the planner's whole block, thinking included.
- **Options:** swap only the model ID and keep each role's other settings.
- **Why:** the question is whether a fast executor beats a reasoning one. A reasoning model with thinking turned off isn't the reasoning setup. "Change one model" means changing all of its settings.
- **How it's stored:** Step 0's `configs/arm_a.toml` puts `model` and `prompt` directly in `[planner]` and `[executor]`. The first version of this decision used named profiles in a separate `configs/models.toml`. That would have changed the shared config format, so the extra keys now sit beside `model` in the same table, and Step 0's format stays as it is. The settings are copied by hand into each arm file, so a test checks that arms A, B and C differ only in those blocks.
- **Cost:** arm B may hit timer cutoffs often. That's a result to report, not a bug to tune away. The defaults are `claude-opus-5-5` for Sol and `claude-haiku-5-5` for Jev, set only in config. Check them against the docs for `anthropic==2.14.0` when building.
- **Revised 2026-11-27 (Jev is TypeSafe, D-27):** the block gains `provider`. Jev's settings are `provider = "typesafe"` and `model = "typesafe/jev-1.14"`, with no thinking or `max_tokens`. Swapping a block now also swaps the agent class (D-30, D-31), which is the only way to "change one model" when the two models take different kinds of input.
- **Revised 2026-11-27 (Sol is GPT-6.2 Sol, D-36):** Sol's block is now `provider = "openai"`, `model = "gpt-6.2-sol"`, `effort`, `max_output_tokens`, `timeout_s` and `max_retries`. `thinking` is gone: reasoning is always on for this model, and `effort` sets its depth. Arm B's executor still copies the whole block.

### D-09 Replay keys are a hash of the full request; a miss is an error
**Status:** decided

- **Choice:** SHA-256 of the canonical JSON of model, system, messages, tools, tool_choice, thinking and max_tokens. In replay mode a miss raises, and fixtures live in `tests/fixtures/replies/`.
- **Options:** key on the prompt text only, or fall back to a live call on a miss.
- **Why:** a full-request key never serves a reply recorded for a different request. Raising on a miss guarantees that CI makes no API calls, which the split plan requires for every PR.
- **Cost:** any prompt edit invalidates the fixtures for that prompt. To soften this, client tests use small synthetic prompts, so only the agent tests depend on the real prompts, and `scripts/record_fixtures.py` records them again in one command.
- **Revised 2026-11-27:** the key is now `provider` plus the full request body, so it covers TypeSafe's `{model, state, questions}` the same way.

### D-10 Retries are bounded per profile and spend round time
**Status:** decided

- **Choice:** retry 429, 5xx and overloaded errors with exponential backoff and jitter, up to `max_retries` (default 1 for `jev`, 2 for `sol`). Timeouts aren't retried.
- **Why:** under `wall`, a retry spends the same clock the agent is playing against, which is realistic. Retrying a timeout would usually just time out again past the deadline. Jev gets fewer retries because a round has room for many of its steps.
- **Cost:** a bad stretch on the provider's side shows up as worse play. D-19 covers how that's tracked.
- **Revised 2026-11-27:** Jev's settings use `timeout_s = 3` and `max_retries = 1`. A healthy call takes about 0.1 to 0.3 s, so 3 s means something is wrong, and failing fast leaves time for the next step.

### D-11 Structured output through one tool per role
**Status:** decided; one point to check

- **Choice:** each call offers one tool (`step`, `write_plan` or `pick`) whose JSON schema comes from `systft/tools.py`. The tool is forced with `tool_choice` where the API allows it.
- **Options:** (a) JSON in the reply text, parsed afterwards; (b) a forced tool call; (c) agents drive the MCP server themselves in a multi-turn loop.
- **Why:** (b) is one call per step and the API checks the schema. It also fits the Step 0 protocols, where the round loop owns `env.act`. Option (c) adds round-trips inside a 30-second round. Sharing the schemas with `tools.py` keeps the field names in one place.
- **Check:** extended thinking may not allow a forced `tool_choice`. If not, the `sol` profile uses `auto` with a single tool and the parse-and-retry path in D-16.
- **Revised 2026-11-27:** this applies to the LLM backend only (`LlmPlanner`, `LlmExecutor`). Jev has no tools, and its typed questions take their place (D-28, D-31).
- **Revised 2026-11-27 (Sol is GPT-6.2 Sol, D-36):** the forced-`tool_choice` check now applies to OpenAI's Responses API. The model page doesn't say whether forcing works with reasoning, so the 0b probe settles it. Until then, the fallback is `auto` with a single strict function tool and D-16's parse-and-retry. Strict schemas (`"strict": true`) make a malformed plan less likely than with Claude, but they don't check `Plan`'s own rules, so validation stays.
- **Revised 2026-11-28 (D-41):** built on Chat Completions, as `models.py` is, so the "tool" is a strict `response_format` schema named `plan`, `pick` or `step`. One call per decision as before. The parse, validate and retry path is unchanged.

### D-12 State goes into prompts as compact text
**Status:** open; settle at Phase 4, step 1

- **Choice (provisional):** `render_state()` writes short labelled lines. The full JSON stays in the trace.
- **Why:** indented JSON spends many tokens on keys and punctuation, and Jev reads the state on every step. Text that names units directly is also easier for a model to read.
- **Cost:** the renderer can drop a field by mistake. A test checks that every `GameState` field shows up. If the measurement shows little saving, switch to minified JSON.
- **Revised 2026-11-27:** compact text is for the LLM backend only. TypeSafe's `state` accepts a JSON object directly, and Jev's cost per token is tiny, so Jev gets `GameState` as JSON with no rendering step. What's left to measure is whether a large `state` slows Jev down (Phase 4, step 1).
- **Settled 2026-11-28 (measurement):** at 2-1, 3-2 and 4-2 on seed 1000, the state is 1.5k to 2.8k characters as minified JSON. `render_state()` writes one `key: value` line per field, nested values as minified JSON, and skips empty fields. Jev gets the JSON object.

### D-13 Measure the legal-action list before formatting it
**Status:** open; settle at Phase 4, step 1

- **Question:** the raw `PLACE` and move actions for a full bench and board could produce hundreds of lines per step.
- **Plan:** measure at 2-1, 3-2, 4-2 and 5-1. If the list is over about 150 lines, group the placement actions onto one line per unit, listing each hex with its index. Indices are never renumbered, so validation is unchanged.
- **Why wait:** there was no environment set up when this plan was written (see the log), so the size is unknown.
- **Revised 2026-11-27:** for Jev, every legal action is a `choice` option, so its label is the whole description Jev gets. Readable labels matter more than line count, and operand labels such as `SET_ALPHA(0, 4)` will likely be chosen badly. Count them in the measurement and raise them with Dev 1. The hard limit of 255 options is handled in D-29.
- **Settled 2026-11-28 (measurement):** 38, 121 and 184 legal actions at 2-1, 3-2 and 4-2 (seed 1000; the game ended before 5-1). Most are `Equip` (18, 88 and 144). None is over 255. The labels are readable sentences (Dev 1 wrote them), longest 58 characters, so nothing is grouped or relabelled. The two-stage path (D-29) stays as a guard for late-game boards.

### D-14 Cheat sheet: generated, with one small hand-kept file
**Status:** decided

- **Finding:** `data/` doesn't record which traits pass the engine's checks (the "25 of 35" figure comes from tft_rl's migration check). Augments in `data/augments.json` have an `effect_id` and `params`, but no description text.
- **Choice:** `prompts/engine_status.toml` lists the incomplete traits and mechanics, sourced from tft_rl's check at `df605d041a7af881839cbeabac1beedb4433c444`. The build script merges it in, and a test checks that every ID in it exists in `data/`.
- **Offers:** Step 0's `OfferChoice` has a `description` field, which Dev 1's adapter fills. With no description text in `data/`, the adapter will most likely build it from `effect_id` and `params`. The Sol prompt treats `description` as the only source and doesn't try to read it more closely. Check what the adapter produces once `env/adapter` merges.
- **Options:** hard-code the list in the build script, or leave the gaps out.
- **Why:** this is the only fact not in `data/`. Keeping it in one small file with its source noted is the least hand-written approach that's still honest. Leaving the gaps out would let the agents build around traits that don't work.
- **Cost:** the file has to be updated by hand when the simulator is copied again. The split plan already says not to do that mid-experiment.
- **Revised 2026-11-28 (D-43):** there is no `engine_status.toml`. The build script asks the engine itself (`engine.trait_capabilities.trait_capability`) after building one game, which is when Coven, Elderwood and Greenfather register. With that, all 35 traits are modelled, so no trait is flagged. The flag stays in the builder in case the engine changes.

### D-15 One cheat sheet per role
**Status:** decided

- **Choice:** Sol's sheet adds augment names by tier, which is about 592 names. Jev's leaves them out.
- **Why:** only the planner picks augments. Jev reads its prompt on every step, so each token there is paid many times, even with caching, because cache writes still happen per game. The sheet goes with the role, not the model, so arms B and C still use the same prompts per role.
- **Cost:** two generated files instead of one.
- **Revised 2026-11-27:** Jev's sheet is JSON (`cheat_sheet_jev.json`), so it can go into the `state` object. The token-cost argument mostly falls away, since Jev costs about $0.00002 per call. The argument that still holds is latency. Keep the sheet in Jev's input only if the Phase 4 timing shows it doesn't slow calls much.
- **Settled 2026-11-28 (measurement):** live Jev calls at 2-1, 3-2 and 4-2 took 0.12 to 0.43 s without the sheet and 0.15 to 0.18 s with it. The sheet adds about 7.5k input tokens per call (about $0.0003 at $0.042 per million). The first call (0.43 s) was a cold start. The sheet goes in Jev's `state` as `rules`.

### D-16 Fallbacks follow the split plan
**Status:** decided

- **Choice:** if any index in a batch is outside the legal list, the whole batch is rejected. One retry is made with the error message, then Jev falls back to `END_PLANNING`, or Sol falls back to the previous plan. Each fallback is counted.
- **Options:** drop only the bad indices and run the rest.
- **Why:** a batch is an ordered intent, such as buy, buy, level. Running part of it can do something the model didn't mean. Rejecting the whole batch is simple to explain and to count.
- **Cost:** falling back to `END_PLANNING` gives up the rest of the round. Phase 6 aims to push fallbacks under about 2% of steps.
- **Revised 2026-11-27:** with Jev, a `choice` answer is always one of the keys we sent, so a bad index can't happen. Its fallback covers only API errors, timeouts and the two-stage path finding no match. The batch-rejection rule still applies to `LlmExecutor` (arm B). Fallback rates should be reported per executor class, because the two can fail in different ways.

### D-17 Arm S goes through the adapter
**Status:** needs Dev 1

- **Choice:** ask Dev 1 for a scripted-seat mode in `systft/env/tft.py`, such as `TftEnvironment(agent_strategy="STANDARD")`, which plays tft_rl's `scripted_policy(env, econ=STANDARD)` and emits the same trace and result.
- **Options:** `scripts/run.py` calls `rl.evaluate.scripted_policy` directly.
- **Why:** the README says only `tft.py` imports the simulator. Going through the adapter also means arm S's `result.json` is built by the same code as the other arms, so `analyze.py` treats all arms the same way.
- **Fallback:** if the adapter is late, use one function in `scripts/run.py`, marked temporary, that does the direct call. Remove it once Dev 1's mode lands.
- **Status 2026-11-28:** the fallback is in use (`play_scripted` in `scripts/run.py`). See `dev1-differences.md` item 2.

### D-18 Arm S runs under the `sim` clock
**Status:** decided

- **Why:** scripted seats act instantly, so every clock gives the same game. `sim` is reproducible and fastest. The clock is recorded in `result.json` anyway.

### D-19 Parallel runs: the same load for every arm, interleaved by seed
**Status:** decided

- **Problem:** under `wall`, model latency counts against the round. Provider load and our own rate limits change latency, which makes load a hidden factor.
- **Choice:** run the arms interleaved (A, B, C for seed 1, then seed 2, and so on) with the same `--workers` for all of them. Record latency and 429s on every call. Compare latency distributions per arm before reading placements.
- **Options:** run each arm in its own block, one after another.
- **Why:** running arm by arm would put each arm on a different day's provider load. Interleaving spreads drift evenly across the arms.
- **Cost:** no arm finishes early, so partial results come in for every arm at once.

### D-20 Statistics: paired by seed, bootstrap intervals, three planned contrasts
**Status:** decided; check against arm S data

- **Choice:**
  - Primary outcome: mean placement.
  - Arm comparisons: the paired-by-seed difference, with a 95% bootstrap interval (10,000 resamples, fixed RNG seed).
  - Top-4 and win rate: Wilson intervals.
  - Contrasts: A vs S, A vs B and A vs C, with Holm correction.
  - Second outcome: tokens per game.
- **Why:**
  - Placement is a bounded 1 to 8 rank, so bootstrap intervals don't assume a normal shape.
  - Games on the same seed drift apart, but they share the opening shops and opponents, so pairing can only reduce variance.
  - Fixing three contrasts in advance keeps the error rate honest.
- **Sample size:** if every placement were equally likely, the SD would be about 2.3. With 50 games per arm, the 95% interval on a difference is then about ±0.9 placement, so only effects of about 1 placement or more will show clearly. Tokens per game vary much less, so that comparison will be sharper. Recompute this with arm S's measured SD in Phase 3, and say in the writeup what size of effect could be detected.
- **Revised 2026-11-27:** the second outcome is now cost per game (USD), with latency per role alongside it, not tokens. See D-32.

### D-21 Prompt freeze is enforced, not just promised
**Status:** decided

- **Choice:** tag `prompts-frozen-v1`. `result.json` carries `prompts_sha`, and `analyze.py` flags held-out games that don't match. In `live` mode, `run.py` refuses `seeds/heldout.txt` without `--final`.
- **Why:** tuning on held-out seeds by accident is the easiest way to spoil the result, and these checks make it hard to do.
- **Cost:** a small amount of friction when running the final arms.

### D-22 The round line comes from a template, not a model call
**Status:** decided; one point **needs Dev 1**

- **Choice:** `round_line(state)` fills a fixed template, for example `3-2 L hp 72 (-6) lvl 6 gold 34 streak L2 | board: ... | plan v3`. The replan flag still comes only from Jev's `StepDecision.replan`.
- **Options:** one Jev call per round, as the split plan sketches.
- **Why:**
  - It costs no tokens.
  - It's the same in every arm. Otherwise arm B would spend a reasoning call each round writing a log line, which inflates its token count for reasons unrelated to the research question.
  - Its length is fixed, which keeps the ledger inside Dev 1's 4,000-token test.
- **Cost:** the log loses Jev's own commentary. The replan reason keeps the part that matters.
- **Revised 2026-11-27:** this is now required, not just preferred. Jev can't write text, so a model-written round line was never possible in arms A and C. The replan reason is the text of whichever `replan_if` condition fired (D-28).
- **Needs Dev 1:** Jev sees a fight's result on the first step of the next round. If it raises the flag then, the "round after the flag" trigger rule makes Sol wait one more round. Ask Dev 1 for `run_game` to start the planner straight away when the flag is raised mid-round and the planner is idle.

### D-23 Tracer: reruns keep old files; a result can't stay `ok` after a crash
**Status:** decided (Phase 1, step 2)

- **Choice:**
  - Opening a `Tracer` on a folder that already has `trace.jsonl` or `result.json` renames them with the next free number, such as `trace.1.jsonl` and `result.1.json`. The new run starts empty.
  - `Tracer` takes an optional `meta` dict of fields known before the game starts. It goes into every result, so a crashed game's result still says which arm and seed it was.
  - If an exception leaves the context, `result.json` ends up `failed` with the error, even if an `ok` result was already written. Leaving without any result also writes `failed`. The exception is re-raised.
  - `result.json` is written to a temporary file and renamed into place.
  - `emit` after the tracer is closed raises.
- **Options:** append to the old trace, or overwrite it.
- **Why:** appending would count two games as one. Overwriting would break the root README's "every run is kept", and Phase 7 reruns infrastructure failures. A half-written or wrongly `ok` result would make `run.py` skip a game that needs rerunning.
- **Cost:** run folders can collect numbered files; readers use only the unnumbered ones. A planner thread still running when the game ends would get an error from `emit`, so `run_game` should wait for it before the tracer closes.

### D-24 What the payload fields mean when counted
**Status:** decided (Phase 1, step 3); **needs Dev 1** to follow it in `runner.py`

- **Choice:**
  - `agent` is the role, `planner` or `executor`, on events an agent causes, and `None` otherwise. `model_call.role` repeats it.
  - `model_call` is one event per API attempt. `retry` is a failed attempt that will be tried again; `timeout`, `rate_limited` and `error` are failed attempts that gave up. A `retry` adds `reason`: `rate_limited`, `overloaded` or `server`.
  - `fallback` is a `model_call` event that marks a reply given up on after parsing. It isn't an API attempt, so it carries no tokens and isn't counted as a model call.
  - `tokens_in` excludes cache reads and writes, as the Anthropic API reports it.
  - `action` is one event per executor step, meaning one `env.act` batch. A pick is a `pick` event, not an `action`.
  - A timer cutoff is a round with a `timeout` event or a `late` action.
  - `pick.choice` is the action index of the choice.
- **Why:** Phase 2's test wants a 429 then a 200 to give one `retry` and one `ok`, so without `reason` the retried 429s that D-19 tracks would be lost. The rest stops a count from including the same thing twice.
- **Cost:** `reason` is one field more than the plan listed. Most `action`, `plan`, `pick`, `trigger` and `timeout` events come from Dev 1's loop, so it has to use these meanings.
- **Revised 2026-11-27 (Sol is GPT-6.2 Sol, D-36):** "as the Anthropic API reports it" no longer applies. If OpenAI's usage counts cached tokens inside input tokens, the client subtracts them, so `tokens_in` keeps meaning uncached input. Reasoning tokens go in a separate `tokens_reasoning` payload field and are never also added to `tokens_out` if output already includes them. The 0b probe settles both points.

### D-25 How the result's provenance fields are filled
**Status:** decided (Phase 1, step 4)

- **Choice:**
  - `result_meta(config_path, seed)` builds the fields known before a game, and goes to `Tracer` as `meta`.
  - `git_sha` is `HEAD`, plus `-dirty` if `git status` shows any change or untracked file.
  - `prompts_sha` hashes the paths and contents of every file under `prompts/`, skipping hidden files. It's `null` if there are none.
  - `config_sha` hashes the arm file's bytes.
  - The model IDs are `planner_model` and `executor_model`, `null` for a role the arm file doesn't have. `clock` is `[clock].mode`.
  - Every result has every field, `null` where unknown. `status` must be `ok` or `failed`. The tracer sets `started_at` and `ended_at` in UTC.
- **Options for `prompts_sha`:** hash only the prompt files the arm file names.
- **Why:** the cheat sheets and `engine_status.toml` change what a model reads, but the arm file doesn't name them. Hashing the folder catches them, and gives every arm the same value, so the freeze check compares one number. Hidden files such as `.DS_Store` would change it for no reason.
- **Cost:** any file added to `prompts/` changes the hash, notes included. All hashes are SHA-256.

### D-26 `summarize` is strict, but never blocks a result
**Status:** decided (Phase 1, step 5)

- **Choice:** `summarize` raises on an unknown `kind` or a missing payload field. `write_result` catches that and stores `{"error": ...}` as the summary. Tokens and model calls are keyed by role. Cost is left out until `configs/pricing.toml` exists (Phase 2).
- **Options:** skip events it can't read.
- **Why:** skipping would give counts that look right and aren't. Raising out of `write_result` would be worse: the crash handler calls it too, so a bad event would leave no result at all.
- **Cost:** one bad event blanks that game's summary. The trace is untouched, so `summarize` can be run again after a fix.

### D-27 Jev is TypeSafe's decision model, behind its own client
**Status:** decided, endpoint included (Phase 2, step 0); one point **needs Dev 1**

- **Finding (2026-11-27):** "Jev" is TypeSafe's Jev, a "System One" decision model, not a fast chat LLM.
  - It returns typed answers: `noul` (yes probability), `choice` (exactly one of 1 to 255 options), `score` (a level on an ordered scale of 2 to 10), and an experimental `box` for images. Each comes with `confidence` and `probabilities`.
  - It never writes text, has no tools, and doesn't stream.
  - The request is `{model, state, questions}`. The response is `{model, answers, usage: {input_tokens, output_tokens}}`, plus, at least on the AI/ML API, `meta.usage.usd_spent` and `meta.metrics.duration_ms`.
  - Context is 262,144 tokens. Calls take about 0.1 to 0.3 s and cost around $0.00002 each.
  - Pinned model IDs are `typesafe/jev-1.14` and `typesafe/jev-1.13`; `typesafe/jev` floats to the newest.
  - Caching, seeds and rate limits aren't documented.
  - Sources: the [AI/ML API Jev reference](https://docs.aimlapi.com/api-references/decision-models/typesafe/jev.md), the [Spring AI TypeSafe post](https://spring.io/blog/2026/09/21/spring-ai-typesafe-structured-judgment) and the [Pydantic AI decision models page](https://pydantic.dev/docs/ai/models/decision/). The speed and cost figures are the vendor's or third parties', not ours.
- **Choice:** a separate `DecisionClient` in `systft/models.py`, next to `LlmClient` for Claude. They share errors, retries, tracing and record and replay. `make_client` picks one from the role's `provider`. Use plain HTTPS, not a vendor SDK, because the Python SDK's package name and API aren't confirmed. Pin `typesafe/jev-1.14` so the model can't change during the experiment.
- **Options:** route Jev through an LLM-style wrapper such as Pydantic AI's `TypeSafeModel`.
- **Why:** the two APIs don't share a request shape. Hiding that would make the agents pretend Jev is a chat model, which it isn't. A thin client of our own also keeps the replay key exact (D-09).
- **Open:** which endpoint to call. TypeSafe direct (`/v1/systemone`, `TYPESAFE_API_KEY`) is what Pydantic AI and Spring use, but we found no public schema for it. The AI/ML API (`POST /v1/decisions`) has the full schema, but it's a reseller, which may add latency and has its own rate limits. Settle it with one live call and record the result here.
- **Needs Dev 1:** add `httpx` to `pyproject.toml`'s dependencies explicitly. It's already installed through `anthropic`, but we'd be importing it directly. Also, the README's "Jev, a fast model" should say "a fast decision model".
- **Checked 2026-11-27, before the live call.** These correct points above:
  - TypeSafe does publish its direct schema: [System One API](https://docs.typesafe.ai/api/system-one.md), [models](https://docs.typesafe.ai/models), [errors](https://docs.typesafe.ai/api/errors.md). So the main reason to prefer the reseller is gone.
  - Direct model IDs are `jev-1.14.0` and `jev-1.13.0`, with `jev-latest` floating. `typesafe/jev-1.14` is the reseller's name.
  - The default limit is 64k tokens per request and 32k per question. 262k needs the `TypeSafe-Danger-Zone-Long-Context` header, and the docs say it's slower and less accurate.
  - `score` takes 1 to 10 levels. Errors to retry are 429 and 529. Input costs $0.042 per million tokens and output is free. The direct response schema has no USD field, so cost would come from `pricing.toml` (affects D-32).
  - The docs list a Python SDK, `typesafe-sdk`. Plain HTTPS is still the choice.
  - `anthropic==2.14.0` installs `httpx2`, not `httpx`. Use `httpx2`, and ask Dev 1 to add that instead.
  - The [weak spots page](https://docs.typesafe.ai/model-jaggedness.md) says Jev counts and does arithmetic poorly, leans toward the first `choice` option, and loses accuracy as unrelated `state` grows. Check these in Phase 4: gold maths, the order of legal actions and the size of the state.
- **Endpoint decided 2026-11-27: TypeSafe directly**, `POST https://api.typesafe.ai/v1/systemone` with `TYPESAFE_API_KEY`, model pinned to `jev-1.14.0`. One live call returned HTTP 200 in 0.200 s (a single sample, with a new connection) and resolved to `jev-1.14.0`, using 375 input and 58 output tokens. It's saved in `tests/fixtures/replies/typesafe_probe.json`.
  - **Why direct:** the schema is published, the key we have is TypeSafe's, and there's no reseller in the path to add latency or limits.
  - **From the reply:** a `choice` answer has `choice`, `confidence` and `probabilities`. A `noul` answer has only `noul`. There is no cost or duration field.
- **Revised 2026-11-27 (Sol is GPT-6.2 Sol, D-36):** drop the `anthropic` dependency. Ask Dev 1 to replace `anthropic==2.14.0` in `pyproject.toml` with a direct pin on the HTTP client `models.py` imports, since `httpx2` arrived only through `anthropic`.

### D-28 Jev's step: one action from a `choice`, replans from `noul`
**Status:** decided

- **Choice:** each step is one `decide` call.
  - An `action` question is a `choice` over the legal list, keyed by index, with each label as its criterion.
  - Each condition in the plan's `replan_if` is one `noul` question. If any reaches `replan_threshold` (default 0.8, tuned on dev seeds), its text becomes the replan reason.
  - The step returns `StepDecision(actions=[index])`.
- **Options:**
  - (a) A batch, built from several `choice` questions in one request (`action_1`, `action_2`, ...). The answers are independent, so `action_2` can't depend on `action_1`. "Buy, then buy again" turns into two guesses about the same shop.
  - (b) One action per call, as chosen.
  - (c) A `score` per action. That costs more questions and gives no clear gain over `choice` probabilities.
- **Why:** at about 0.2 s a call, one action per step still fits about 100 steps in a 30-second round, more than the engine's 50-action cap. So batching would save time we don't need and cost coherence. `replan_if` is already a list of plain-language conditions, which is exactly a set of yes/no questions, so its probabilities can be thresholded.
- **Cost:**
  - More calls per round. That's cheap, but it puts more weight on rate limits (D-19).
  - The 0.8 threshold is a tuned setting and freezes with the prompts.
  - `confidence` isn't on the same scale for different kinds of question, so the replan threshold isn't shared with anything else.

### D-29 More than 255 legal actions: choose in two stages
**Status:** decided; the measurement in D-13 decides how often it happens

- **Choice:** when the legal list has more than 255 entries, the first call asks a `category` `choice` (buy, sell, reroll, level, place, auto-place, items, end planning, other). The second asks `action` among that category's actions. Categories come from label prefixes.
- **Options:**
  - Drop raw `PLACE` actions whenever `AUTO_PLACE` exists. That goes against Step 0, which says Jev also sees the raw actions.
  - Truncate the list. That would hide legal moves without saying so.
- **Why:** it keeps every legal action reachable and leaves Step 0 as it is. It costs one more call, about 0.2 s, only on the steps that need it.
- **Cost:** a wrong category can't be undone within that step. Log the two-stage path as its own `model_call` pair, so its rate can be seen.

### D-30 One executor task, written for each backend; Sol may batch
**Status:** decided

- **Problem:** the split plan says "the prompts are the same for each role across arms". With Jev, that can't be true word for word: Jev takes `instructions` and `criteria` per question, while Claude takes a system prompt and a tool.
- **Choice:** `prompts/executor.md` and `prompts/planner.md` each hold the role's task once. Thin per-backend wrappers render it, the same in every arm. `LlmExecutor` (Sol, arm B) may return up to `max_batch = 5` actions per step. `DecisionExecutor` returns 1.
- **Options:** force Sol to one action per step as well.
- **Why:** batching is how a slow model copes with the timer. Taking it away would handicap arm B for reasons unrelated to the research question, and make A vs B look better than it is. Each executor uses the interface its model was built for, and the wording of the task is shared.
- **Cost:** arms A and B differ in action granularity as well as model. Report actions per step and steps per round for both, and name this as a threat to validity in the writeup.

### D-31 Jev as planner (arm C) builds the plan from menus
**Status:** decided

- **Problem:** `Plan` has free-form fields (`target_units`, `replan_if`, `notes`), and Jev can't write text.
- **Choice:** `DecisionPlanner` asks typed questions over menus fixed in `prompts/plan_menus.toml`:
  - `econ`: a `choice` among the five `EconStrategy` presets, copied from `rl/opponents.py` by the build script
  - `carry`: a `choice` among the champions, plus `none`
  - `unit_<id>` and `item_<id>`: one `noul` each, keeping the top 8 units and top 4 items at or above the threshold
  - `replan_<k>`: one `noul` per condition in a fixed menu
  
  `notes` stays empty. Picks are one `choice` over the offer, which is a natural fit.
- **Options:**
  - Hold Sol to the same menus in every arm. That's fairer for A vs C, but it cripples the proposed system, arm A.
  - Leave arm C out. That loses the question "does the reasoning planner help?".
- **Why:** this is what a decision model can do as a planner, so the A vs C comparison measures the real thing: a free-form reasoning plan against the best plan a decision model can assemble. The presets come from the same `EconStrategy` shape that `Plan` mirrors, so the menu covers the economy fields exactly.
- **Cost:** in arm C, plan expressiveness and model change together. Name this as a threat to validity. If the budget allows, add a sensitivity arm, `A-menu` (Sol filling the same menus with `LlmPlanner`), to separate the two. About 70 `noul` questions per plan call is fine for Jev's context, but time it in Phase 4.

### D-32 Cost and latency, not tokens, are the efficiency measures
**Status:** decided; revises D-06 and D-20

- **Problem:** a Jev token and a Claude token aren't comparable units, by tokenizer or by price. Jev's answers are also only a few output tokens. "Fewer tokens" in the research question would then mostly measure how many Claude calls an arm makes.
- **Choice:**
  - The second outcome is **cost per game in USD**, by role, with **latency by role** (median, p95, and total model time per round) alongside it.
  - Tokens are still recorded and reported by role, but never summed across providers.
  - For Jev, store the provider's `usd_reported` in the `model_call` payload when the response has it. `pricing.toml` is the fallback, and also the only source for Claude.
- **Why:** dollars and seconds are what the research question is really asking about. "Under a round timer, using fewer tokens" means cheaper and fast enough. Using the reported USD for Jev avoids guessing at its credit-to-token rate.
- **Revised 2026-11-27 (direct endpoint, D-27):** replies carry no USD, so Jev's cost comes from `pricing.toml` too. `usd_reported` is left out of the payload, and used only if a reply ever has one.
- **Cost:** D-06 said to store tokens and work out cost later. That still holds for Claude. For Jev, a reported value is kept as it was billed, which is the more accurate number. Say in the writeup that the research question's "fewer tokens" is measured as cost.
- **Revised 2026-11-27 (Sol is GPT-6.2 Sol, D-36):** read "Claude" above as Sol on `gpt-6.2-sol`. Its cost comes from `pricing.toml` ($2 input, $0.10 cached, $2.50 cache write, $10 output per 1M), counting reasoning tokens at the output rate. Report reasoning tokens per role, because they drive Sol's cost and latency.

### D-33 Role settings: keys, defaults and checks
**Status:** decided (Phase 2, step 1)

- **Choice:**
  - A role table takes `model`, `prompt`, and optionally `provider`, `base_url`, `api_key_env`, `thinking`, `effort`, `max_tokens`, `timeout_s` and `max_retries`. `provider` is read from the model name (`claude-` or `jev-`) when left out, and the other defaults follow the provider.
  - TypeSafe: `https://api.typesafe.ai`, `TYPESAFE_API_KEY`, `timeout_s = 3`, `max_retries = 1`.
  - Anthropic: `ANTHROPIC_API_KEY`, `thinking = "adaptive"`, `effort = "medium"`, `max_tokens = 16000`, `timeout_s = 60`, `max_retries = 2`.
  - An unknown key, or a Claude-only key on a TypeSafe role, is an error.
  - No server-side refusal fallback to another model.
- **Options:** ignore unknown keys; let the API's own default pick the effort; turn on refusal fallbacks.
- **Why:**
  - A mistyped key that's ignored would silently change an arm.
  - `claude-opus-5-5` takes only adaptive thinking: a thinking budget is rejected, so "extended thinking" in the plan means adaptive, with `effort` setting the depth. `medium` is that model's default, written out so it's fixed and visible. Arm configs copy it with the rest of the block (D-08).
  - It also rejects a forced `tool_choice`, which settles D-11's open check: use `auto` with one tool.
  - A fallback would answer with a different model without the arm changing. A refusal is counted as an error instead.
- **Cost:** `timeout_s = 60` for Sol is a guess, longer than a round, because the planner runs in the background. Check it against measured latency in Phase 5.
- **Revised 2026-11-27 (Sol is GPT-6.2 Sol, D-36):** the Anthropic defaults are replaced by OpenAI ones: `OPENAI_API_KEY`, `effort = "medium"` (if 0b shows 6.2 accepts it; `none` is rejected), `max_output_tokens = 16000`, `timeout_s = 60`, `max_retries = 2`. A `gpt-` model name gives `provider = "openai"`. A `claude-` name or a `thinking` key is now an error. The points about adaptive thinking and refusal fallbacks were Claude-specific and lapse. Keeping `effort` written out still holds.

### D-34 Keys, transports and replies
**Status:** decided (Phase 2, step 2)

- **Choice:**
  - A key is read from the environment variable named by `api_key_env`, then from `.env` at the repo root, with a few lines of our own. It's looked up only when a request is sent. A missing TypeSafe key is an error; with no Anthropic key, the SDK looks for its other credentials.
  - Both clients take an optional `httpx2` transport, so tests can answer requests without a network.
  - Each backend turns the raw response, as a dict, into its reply. `LlmReply` also keeps `content`, `stop_reason` and `model_resolved`.
  - The Anthropic SDK's own retries are off.
- **Options:** add `python-dotenv`; export `.env` into the process.
- **Why:** one lookup doesn't justify a shared dependency, and leaving the environment alone keeps the key out of subprocesses. Parsing a dict means a live and a replayed reply go through the same code. `content` is what a parse-and-retry has to send back unchanged. SDK retries would hide attempts that D-10 wants traced.
- **Cost:** the `.env` reader handles only `NAME=value` lines, with optional `export` and quotes.
- **Revised 2026-11-27 (Sol is GPT-6.2 Sol, D-36):** the OpenAI client uses the same plain HTTPS transport as `DecisionClient`, not an SDK, so the "SDK retries off" point lapses. `LlmReply` keeps the raw `output` items, not Anthropic `content` blocks, because a retry has to send them back, reasoning items included. If `store: false` is set, encrypted reasoning content may have to be requested for that to work; check this against the docs in step R. A missing OpenAI key is a plain `RuntimeError`, like TypeSafe's.

### D-35 Where the two cache breakpoints go
**Status:** decided (Phase 2, step 3); **needs Dev 1** to keep the heading

- **Choice:** `LlmClient.call` puts a breakpoint after a `system` string by itself. `ledger_blocks(ledger_text)` splits the rendered ledger before `## Current plan` and puts the second breakpoint after the first part. Without that heading, the ledger is one uncached block. A caller that passes `system` as blocks places its own breakpoints.
- **Options:** ask Dev 1 for a method that returns the two parts.
- **Why:** `Planner` and `Executor` receive the ledger as one string (Step 0), so splitting it needs no change to a shared type.
- **Cost:** if Dev 1 renames the heading, caching stops without an error. Watch the cache hit rate in Phase 5. A prefix under the model's minimum cacheable length isn't cached either.
- **Revised 2026-11-27 (Sol is GPT-6.2 Sol, D-36):** the two `cache_control` breakpoints were Anthropic-only and are dropped. Keep the stable-first ordering and the `## Current plan` split, since any prefix cache needs the stable prefix to come first. Whether OpenAI caching also needs a `prompt_cache_key` or a retention setting isn't on the model page; check the prompt-caching guide in step R. The cache-write price ($2.50 per 1M, 30-minute retention) means a game shorter than 30 minutes pays for each cache write once.
- **Revised 2026-11-27 (Phase 2, step 3):** on the gateway, caching is automatic (D-36). The instructions are cached by themselves. A prefix in a user message is not, so `ledger_blocks` puts `prompt_cache_breakpoint: {mode: explicit}` on the stable part (measured: no reads without it). The client also sends `prompt_cache_key`, a hash of the instructions; games with the same instructions share a key.

### D-36 Sol is OpenAI's GPT-6.2 Sol, through the Responses API over plain HTTPS
**Status:** decided; the probe points are **open** (settle at Phase 2, step 0b); one point **needs Dev 1**

- **Finding (2026-11-27):** Sol is OpenAI's GPT Sol, not a Claude model. The original design's "Sol 6.2" is `gpt-6.2-sol`. From the [GPT-6.2 Sol model page](https://developers.openai.com/api/docs/models/gpt-6.2-sol.md) and the [GPT-6 Sol page](https://developers.openai.com/api/docs/models/gpt-6-sol.md):
  - **Interface:** text and image input, text output. Endpoints are Responses (`v1/responses`), Chat Completions and Batch. Features include function calling, structured outputs, streaming and prompt caching.
  - **Reasoning:** always on, and the API rejects `reasoning.effort = "none"`. The 6.2 page doesn't list the allowed values. GPT-6 Sol's were `none`, `low`, `medium` (its default), `high`, `xhigh` and `max`.
  - **Function calling on GPT-6 Sol:** with Chat Completions, it works only when effort is `none`. Responses supports it normally.
  - **Limits:** context of 1,050,000 tokens, up to 922,000 input and 128,000 output. Knowledge cutoff is June 1, 2026.
  - **Price per 1M tokens:** $2 input, $0.10 cached input, $2.50 cache write (30-minute retention) and $10 output. Above 272K input, input and cache rates double and output is 1.5x.
  - **Standard rate limits:** 5,000 requests and 1M tokens per minute at the Build tier.
  - **Not stated:** no dated snapshot IDs, latency, usage field names, or whether a forced `tool_choice` works with reasoning.
- **Choice:**
  - `provider = "openai"` and `model = "gpt-6.2-sol"`, through `POST https://api.openai.com/v1/responses`.
  - Requests go over the same plain HTTPS transport as `DecisionClient`, with no SDK. Function tools use `"strict": true`, with schemas from `systft/tools.py`.
  - `effort = "medium"`, the same block in every arm that uses Sol (D-08).
  - Every call records the `model` the response echoes as `model_resolved`.
- **Options:**
  - Chat Completions: ruled out, since GPT-6 Sol allows function calling there only with reasoning off, and a Sol without reasoning isn't Sol.
  - The `openai` Python SDK: another pinned dependency, with its own retries and timeouts to switch off. Plain HTTPS already works for TypeSafe, keeps the replay key the exact request body (D-09), and lets one fake transport test both backends (D-34).
  - The older `gpt-6.1-sol` or `gpt-6-sol`: no reason found to prefer them.
- **Why:**
  - It's the model the design named.
  - The Responses API is the documented way to combine reasoning with function calling.
  - Recording `model_resolved` is the only pin available without dated snapshots. `analyze.py` should flag held-out games whose resolved Sol model differs from the one frozen in Phase 6 (D-21).
- **Cost:**
  - Steps 1 to 3 of Phase 2 were built on Claude and must be reworked (plan, Phase 2, step R).
  - The Claude reply in the tests was made up, so nothing measured is lost, but the TypeSafe-only work stands.
  - Reasoning tokens are billed as output at $10 per 1M, so arm B (Sol in both roles) may cost far more than arm A. That's part of the result.
  - The model's knowledge cutoff (June 2026) is likely before our Set 18 data, which `data/VERSION.json` dates to 2026-10-24, so the cheat sheet (D-14) still matters.
- **Open (0b probe):** which effort values 6.2 accepts, whether a forced `tool_choice` works, the usage field names (whether cached tokens are inside input and reasoning tokens inside output), whether `store: false` needs encrypted reasoning content to make retries work, and how caching is switched on and keyed.
- **Done 2026-11-27:** `anthropic==2.14.0` is replaced in `pyproject.toml` by `openai==3.50.0` (released 2026-11-12, the newest at least two weeks old) and a direct `httpx2>=2.12,<3`, the same range `openai` requires, because `models.py` imports `httpx2`. `models.py` makes its calls over `httpx2` and doesn't import the `openai` SDK yet, so `openai` is declared for the project rather than used by that client. Tell Dev 1, since `pyproject.toml` came from Step 0.
- **Revised 2026-11-27 (UNC gateway; decided by the user):** this replaces the model and API in **Choice** above. Wherever this file says `gpt-6.2-sol` or the Responses API, read the following.
  - **Why:** the key we have is for UNC's Azure gateway. No `gpt-6.2` deployment or working Responses path was found there (log, "what the UNC gateway serves"). `gpt-6.1-sol` was the newest Sol it served.
  - **Model and path:** `model = "gpt-6.1-sol"`, through `POST /openai/deployments/<model>/chat/completions?api-version=2025-04-01-preview` with an `api-key` header.
  - **Structured output:** a strict `json_schema` response format, not a function tool, because Chat Completions refuses tools with reasoning on this model. This also replaces D-11's tool for Sol.
  - **Address:** the role's `base_url`, or else `OPENAI_ENDPOINT` from the environment or `.env`. There's no built-in default, so the key only goes where it's configured.
  - **Effort:** `low`, `medium`, `high` or `xhigh`; default `medium`.
  - **Replies:** a JSON reply that doesn't parse (a cut-off one, say) is returned with no data, so the agent can retry it. A refusal or content filter is a `ModelError`.
  - **Retries:** the assistant message is sent back as it came. There are no reasoning items to return.
  - **Cost:** strict schemas don't allow open-ended objects, so Phase 4 must write `Plan.level_targets` and `roll_floors` as lists of pairs. Prices and billing on the gateway aren't known to us.
- **0b results (2026-11-27, one live call plus cache checks; `tests/fixtures/replies/openai_probe.json`):**
  - The reply's `model` is `gpt-6.1-sol-2026-09-29`, a dated snapshot, recorded as `model_resolved`.
  - `prompt_tokens` includes `cached_tokens` and `cache_write_tokens` (2473 = 2470 + 3), so the client subtracts both. `completion_tokens` includes `reasoning_tokens` (prompt + completion = total).
  - The instructions' prefix is cached automatically (a prefix in a user message needs a breakpoint, D-35). With a `prompt_cache_key` a repeat hit on the second call, without one only on the third (one trial each), so the client sends a key made from a hash of the instructions.
  - Tools aren't used, so the forced-`tool_choice` question lapses.

### D-37 Deadlines, retries and what a client traces
**Status:** decided (Phase 2, step 4)

- **Choice:**
  - Each attempt runs in a background thread and is abandoned after `timeout_s` of wall time. `ModelTimeout` isn't retried (D-10).
  - 429, 529 and other 5xx replies are retried after `0.5 s × 2^n`, capped at 8 s, times a random 0.5 to 1.5. `Retry-After` is ignored. Connection errors and other 4xx replies fail at once.
  - A refusal or a reply that can't be parsed is a `ModelError`.
  - A client takes `role` and `tracer`. Each call takes an optional `context=CallContext(round, seconds_left)`.
  - A missing key stays a plain `RuntimeError`, not a `ModelError`.
- **Options:** rely on the HTTP library's timeout; let the client ask the environment for the round.
- **Why:** the library's timeout restarts with every chunk read, so a slow reply could run far past the deadline. Passing the context with the call is safe when the planner's pick and plan run at once. A missing key must stop the game, not trigger a fallback on every step.
- **Cost:** an abandoned request still runs, and may still be billed, with no token record. A rejected key (401) is a `ModelError` like any 4xx, so Phase 4's fallbacks should not hide it.

### D-38 How record and replay work
**Status:** decided (Phase 2, step 5)

- **Choice:**
  - A client's `mode` argument wins, then `SYSTFT_MODEL_MODE`, then `live`. Any other value is an error.
  - The key hashes `provider` and the request body **with its keys in the order sent**. Each reply is one file, `<key>.json`, holding the request, response and latency.
  - Replay needs no key or address, reports the recorded latency, and raises `ReplayMiss`, which isn't a `ModelError`. Only successful replies are recorded.
  - `tests/conftest.py` sets replay for every test. Tests that use a fake transport pass `mode="live"`.
- **Options:** sort the keys before hashing, as "canonical JSON" suggests.
- **Why:** Jev leans toward the first option (D-27), so a reordered `criteria` is a different request. A miss must not look like a model failure, or a fallback would hide it.
- **Cost:** building the same request with keys in another order misses. The key doesn't include the address, so a reply recorded on one gateway replays for any.

### D-39 Prices and how cost is counted
**Status:** decided (Phase 2, step 6)

- **Choice:**
  - `configs/pricing.toml` holds prices per million tokens by the model ID in the arm config, with the date they were read.
  - `summarize` adds `cost_usd` by role and counts `tokens_reasoning`. Reasoning is already in `tokens_out`, so it isn't charged twice.
  - A call with `usd_reported` uses it. A model with no price makes that role's cost `null`, and the other counts stand.
  - Above 272K input tokens, Sol's input and cache prices double and output is 1.5x, per call.
- **Options:** raise on an unpriced model (D-26's rule for bad events).
- **Why:** a missing price is a gap in our table, not a bad trace, and shouldn't blank the counts. The prices are in the traces' terms, so `analyze.py` can price them again (D-06).
- **Cost:** these are the vendors' list prices ([GPT-6.1 Sol](https://developers.openai.com/api/docs/models/gpt-6.1-sol.md), [Jev](https://docs.typesafe.ai/models)). What UNC's gateway bills isn't known, so say in the writeup that cost is at list price.

### D-40 `summarize` reads `runner.py`'s own payloads
**Status:** decided (Phase 3, setup)

- **Problem:** Dev 1's `runner.py` writes different payload fields from D-24's. For example, an applied batch has no `status`, a pick has `index` rather than `choice`, and some plans and picks have no `version` or `defaulted`. `summarize` is strict (D-26), so every real game's summary would have been an error.
- **Choice:** `summarize` reads both shapes:
  - An `action` with no `status` but with `applied` is an applied batch.
  - `late` in the payload marks a timer cutoff.
  - `timeout`, `error` and `empty` statuses are counted, as executor timeouts and errors.
  - A pick with `status: error` is a pick error.
  - Plans marked `abandoned` or `error` are counted apart from written ones.
  - An unknown status still raises.
- **Options:** ask Dev 1 to emit D-24's fields.
- **Why:** `runner.py` is the code that actually runs. Adapting the reader is a few lines in a Dev 2 file and keeps strictness for what it doesn't know. Asking Dev 1 would block Phase 3.
- **Cost:** `summarize` has two shapes to keep working. A test runs the real loop on the mock environment, so a change on Dev 1's side shows up as a failing test. See `dev1-differences.md` item 1.

### D-41 Sol's structured output is a strict response schema
**Status:** decided (Phase 4)

- **Problem:** D-11 says one forced tool per call. `models.py` talks to the gateway over Chat Completions, which accepts a strict `response_format` JSON schema directly.
- **Choice:** `LlmPlanner` and `LlmExecutor` send one strict schema per call: `plan`, `pick` (an integer `enum` of the offer's indices) or `step` (`actions` and `replan`). Plan maps are sent as lists of `{round, value}` pairs, because strict mode needs fixed keys. `plan_from_reply` turns them back into dicts and validates `Plan` strictly. A failed plan gets one retry with the error, and after that `plan` raises. The round loop then keeps the previous plan and traces the plan as `error`.
- **Options:** a single function tool with `tool_choice` forced.
- **Why:** it is the same guarantee in one fewer layer. A reply is never a tool call, so there's no "the model answered in text" case to handle.
- **Cost:** `max_batch` isn't in the schema, because strict mode may not accept `maxItems`. The executor truncates to 5 itself.

### D-42 Jev's confidence goes in a `decision` trace event
**Status:** decided (Phase 4)

- **Problem:** the plan puts Jev's `confidence` and top three probabilities in the `action` event, but `runner.py` writes that event, and agents can't add fields to it.
- **Choice:** `DecisionExecutor` emits its own `decision` event after each answered step: `action`, `confidence`, `top3` and `replan_probabilities`. `summarize` accepts the kind and doesn't count it.
- **Why:** this needs no change from Dev 1, and the analysis can join the two events by round and time.

### D-43 Engine support comes from the engine, not a hand-kept file
**Status:** decided (Phase 4); revises D-14

- **Choice:** `scripts/build_cheat_sheet.py` marks a trait `[engine: not modelled]` only if `trait_capability` says `unimplemented` after one game has been built.
- **Why:** the engine already records this, so a hand-kept list could only drift. The first build, without a game, wrongly flagged three traits, because they register lazily. A test now compares the flags with the engine after a reset.
- **Cost:** building the sheets starts one game, a few seconds. `scripts/` reaches into `engine/` for this; `systft/` still doesn't.

### D-44 The executor reads the current plan from the ledger
**Status:** decided (Phase 4)

- **Problem:** `Executor.step` gets `ledger_text`, not a `Plan`. `DecisionExecutor` needs the plan's `replan_if` list to ask one `noul` per condition, and Jev's `state` should carry the plan as JSON.
- **Choice:** `build_agents(config, ledger=...)` passes the game's `Ledger` to `DecisionExecutor`, which reads `ledger.plans[-1]`. The `Ledger` is thread-safe, and the round loop writes to it.
- **Options:** parse the rendered ledger text back into a plan.
- **Why:** parsing what we just rendered is fragile, and the `Ledger` object is already there.
- **Cost:** one agent holds a reference to shared state. It only reads it.

### D-45 Prompts are per role, not per model
**Status:** decided (Phase 4)

- **Choice:** `prompts/planner.md` and `prompts/executor.md` hold each role's task, as D-30 says. Every arm's `prompt` keys point at them. `prompts/sol.md` and `prompts/jev.md`, named in Step 0's `arm_a.toml`, are gone. Thin wrappers in `systft/agents.py` add the backend's format instructions.
- **Why:** with files named after models, arm B's Sol executor would read either the wrong file or a third copy. Per-role files make "same prompt per role in every arm" true.
- **Cost:** Step 0's `arm_a.toml` changed its two `prompt` paths. See `dev1-differences.md` item 7.

### D-46 Arm B's executor and arm C's planner copy whole blocks
**Status:** decided (Phase 4); applies D-08

- **Choice:** arm B's `[executor]` is arm A's `[planner]` block exactly: `effort = "medium"`, `max_output_tokens = 16000`, `timeout_s = 60`, `max_retries = 2`. Arm C's `[planner]` is arm A's `[executor]` block exactly, with `timeout_s = 3`. Only `prompt` differs, because it names the role. A test checks this.
- **Options:** give arm B's executor a lower effort and a shorter timeout, so it fits the 30-second round.
- **Why:** D-08. Tuning Sol to be fast would answer a different question. If arm B times out a lot, that's the result.
- **Cost:** arm C's plan is one call of about 110 questions under a 3-second timeout. That held in the mock test, and Phase 5 checks it live.

### D-47 Arm A only, for now
**Status:** decided by the user, 2026-11-28

- **Choice:** Phase 6 tunes arm A only, and arms B and C are skipped. Their code and configs stay, tested against the mock API, so they can come back later.
- **Why:** cost. Arm B was most of the estimated $40 to $70 for the held-out runs (D-19), and arm A costs about $0.10 per game.
- **Cost:** the A - B and A - C contrasts (D-20) aren't run. The writeup can claim only A against the scripted baseline (A - S), and must say that it can't separate "the split helps" from "Sol helps" or "Jev helps".


### D-48 Each action option carries a short note from the plan and state
**Status:** decided (Phase 6, tuning round 1)

- **Problem:** in Phase 5, Jev picked with about 0.25 confidence from bare labels. It rerolled at 2 gold, bought XP repeatedly, moved units by hand, rarely bought units, and then ended planning. A label like "Buy Ornn (1g) from shop slot 0" doesn't say whether Ornn is in the plan or makes an upgrade, and Jev can't look that up across the `state` JSON reliably.
- **Choice:** `agents.annotations()` adds a note in parentheses to each option's criterion. For example: "target unit", "you own 2: a third makes a 2-star", "breaks the plan's 30g roll floor", "plan says save gold: no rolling yet", "behind plan: level 6 wanted by now", "drops below 30g, losing 1 interest", "manual move; AUTO_PLACE is usually better". `LlmExecutor`'s legal list gets the same notes, so both backends see the same facts (D-30). `prompts/executor.md` now lists the economy rules in priority order.
- **Options:** (a) drop actions that break the plan (a reroll below the floor, XP when ahead). That makes the seat partly scripted and hides legal moves (D-29's argument). (b) Add a "nothing useful left?" `noul` gate before accepting END_PLANNING. Kept in reserve if notes alone don't help.
- **Why:** notes give Jev the facts it judges by and leave every decision to it. The notes are plain arithmetic on the state and plan, so they can be checked by tests.
- **Cost:** the notes are part of the executor's input, so they freeze with the prompts (D-21). A wrong note would mislead every step, so each kind has a test.

### D-49 Gold above the interest cap is called out
**Status:** decided (Phase 6, tuning round 3)

- **Problem:** on seed 188266, Jev held 92 to 148 gold from stage 3 on. The notes said XP was "not needed" and that ending planning "saves gold", which contradicted the executor prompt's rule to spend above 50.
- **Choice:** when gold is above 50 (`INTEREST_CAP_GOLD`, checked against `data/config.json` by a test), the XP, reroll and END_PLANNING notes say "92g held: 42g above the 50g interest cap earns nothing". A "not needed" XP note becomes "not required".
- **Result (6 seeds, round 3 against round 2):** on all 5 dev seeds the seat survived longer: 20 to 23 rounds became 23 to 36. Placements went from 8, 8, 8, 8, 8 to 8, 8, 7, 7, 1. Peak gold fell from about 140 to about 75. Seed 188266 went from 3rd to 4th.

### D-50 Sol gets a frozen snapshot of the live meta, not a search tool
**Status:** decided by the user, 2026-11-28 (Phase 6, tuning round 4)

- **Request:** an internet search tool for Sol, so it can look up the latest meta comps.
- **Constraints found:**
  - OpenAI's hosted web search needs the Responses API or a search-only model. The UNC gateway serves only Chat Completions for `gpt-6.1-sol`, and no Responses path was found there.
  - A custom search function would need function calling, which Sol supports on Chat Completions only at effort `none` (D-36).
  - There is no search-API key in `.env`.
- **Options offered:** (a) a frozen snapshot; (b) a live search through a third-party API at each plan; (c) a live search cached once per game.
- **Choice (user, a):** `prompts/meta_comps.toml` holds 12 comps from op.gg and mid.gg for live patch 18.7, gathered on 2026-11-28, with sources, stats, boards and (op.gg only) items. `scripts/build_cheat_sheet.py` checks every champion and item against `data/` and renders a "Meta comps" section into Sol's sheet only. `prompts/planner.md` tells Sol to steer toward a fitting comp early.
- **Why:** it needs no key and no extra latency, and the snapshot freezes with the prompts (D-21), so held-out games stay reproducible. Live results would change from day to day.
- **Cost:**
  - The snapshot is from the live game at patch 18.7. The simulator's data is from 2026-10-24 (an earlier 18.x), and its opponents are scripted bots, so a live meta comp isn't necessarily strong here. The sheet says so.
  - The file is kept by hand. Refresh it before the freeze if the patch changes.
- **Result (round 4 against round 3, dev seeds 1000 to 1004):** placements 8, 8, 7, 7, 1 became 8, 5, 5, 4, 4 (mean 6.2 to 5.2). Mean rounds survived rose from 26.2 to 29.2. Every plan's carry came from the snapshot. Seed 188266 went from 4th to 6th. Five games are noisy.
- **Cross-check 2026-11-28 (MetaTFT):** MetaTFT's top tier for 18.7 includes Rapidfire Mama Beak (3.76 average placement) and Vanguard Alune (4.13), both already in the snapshot. It also lists Vanguard Morgana, Adaptor Master Yi, Flora Fatalis Azir and Invoker Teemo, which are missing from it. Its boards weren't available: the page is drawn by JavaScript, and reading its internal data service wasn't permitted. The user chose to keep the snapshot as it is.

### D-52 A board snapshot in the trace each round
**Status:** decided by the user, 2026-11-28 (Phase 6)

- **Why:** the 8th-place analysis could only infer weak boards from the round log; the trace had no board, bench or shop.
- **What:** DecisionExecutor emits a `board` event at the start of each planning phase (shop, bench, board, gold, items, traits, opponents' HP and level) and `LlmExecutor` and `DecisionExecutor` emit one after combat from `round_line` (the board that fought, HP after). `decision` events now carry the chosen action's `label`. `summarize` ignores both kinds, so counts and costs are unchanged.
- **Reading it:** `scripts/show_game.py <game folder>` prints each round's start state, Jev's actions, plans and the board that fought.
- **Cost:** no model calls; about 1 KB of trace per round.
- **Dev 1 difference:** none in `runner.py`; the events come from the agents.

### D-53 Board units keep their hex, and a browser replay draws them
**Status:** decided by the user, 2026-11-28 (Phase 6)

- **Why:** a basic picture of the game, to read positioning and the board quickly. D-52's snapshots had everything except where units stood.
- **What:** `board_snapshot()` keeps each board unit's `hex` (axial `[q, r]` from `env.state()`; bench units have none). `scripts/view_game.py` (`systft view ARM SEED [--open]`) turns `trace.jsonl` and `result.json` into one self-contained `view.html` in the game's folder: the 7×4 board (combat rows 4 to 7, front row on top), bench, shop, HP, gold, level, traits, item bag, lobby HP and the round's actions and plans. Unit colours come from costs in `data/champions.json`. A plan is listed under its `recorded_round`, the round Jev first had it.
- **Not drawn:** games from before D-53 list board units instead of placing them; arm S and games from before D-52 have no snapshots, so the command refuses them.
- **Live view later:** the trace is flushed per event (D-05), so a `--live` mode could serve the folder and re-read `trace.jsonl` every few seconds. The page's `render()` already redraws from the round list.
- **Cost:** no model calls; about 10 bytes of trace per board unit.

### D-54 Prompts frozen for the held-out runs
**Status:** decided by the user, 2026-11-28 (recorded by Dev 1). **Superseded by D-60**, which freezes the prompts again after D-56 to D-59.

- **Choice:** freeze `prompts/` and the shared `[agents]` settings as they are on `main` at `7267ff1`. The local tag `prompts-frozen-v1` marks that commit, and the frozen `prompts_sha` is `37e47a24c1a140e0ecd9b20d950a77a33a5b9ae2f649295659eeecfc6489db7e`. Pass it to `scripts/analyze.py --frozen-prompts-sha` for the held-out tables (D-21).
- **Why:** the re-check on the resynced engine (log, 2026-11-28) kept arm A's lead over arm S: A - S -3.25 (95% CI -4.40 to -2.10) on 20 check seeds, against -2.90 before the resync, with no fallbacks or failed games.
- **Not frozen by this:** harness fixes outside `prompts/` and `configs/`. Two land after the re-check and change arm A's conditions, so held-out arm A games should run with both: the wall clock no longer counts the simulator's compute time (`env/engine-time-off-clock`), and arm S counts rounds as planning phases (`eval/scripted-seat-events`).
- **Still open:** whether arms B and C come back (D-47). The arm S2 baseline is D-55.

### D-55 Arm S2: the opponents' greedy policy as a stronger scripted baseline
**Status:** decided by the user, 2026-11-28 (recorded by Dev 1)

- **Choice:** add arm S2 (`configs/arm_s2.toml`): tft_rl's `greedy_action_policy`, the action-space form of the `GreedyPolicy` the opponents use, with the same `STANDARD` economy plan as arm S. Keep arm S, and add the A - S2 contrast to `scripts/analyze.py`.
- **Why:** arm S (`scripted_policy`) is close to the floor. On the 20 dev seeds every `STRATEGIES` preset placed 7.70 to 7.90 with it, so A - S mostly measures how often an agent avoids 8th. With `greedy_action_policy` the presets placed 4.05 (FAST8) to 6.33 (SLOWROLL7), and STANDARD placed 5.32.
- **Why STANDARD and not FAST8:** FAST8 was best on the same dev seeds, so choosing it would be choosing on noise. STANDARD is the plan arm S already uses, so S and S2 differ only in the policy.
- **Result on the 20 check seeds (sim):** S2 4.60 (95% CI 3.75 to 5.50), SD 2.04, top 4 in 9 games, one win, no 8th. **A - S2 = 0.00 (95% CI -1.35 to 1.35)**: arm A was better on 9 seeds, the same on 3, worse on 8. Arm A ties the stronger baseline; its lead over arm S is about arm S being weak.
- **Cost:** `greedy_action_policy` hit the engine's `native artifact occurrence inventory is not a bijection` error (as in `dev1-differences.md` item 11) in 5 of 100 dev-seed games, all presets counted, and in none of the 20 check games. `scripts/run.py` records such a game as failed. Report S2's failure count beside its placement.

### D-56 Trigger rounds wait for Sol's plan; other rounds end when Jev is done
**Status:** decided by the user, 2026-11-28 (Phase 6)

- **Problem:** in the 20-seed check run, 129 of 143 plans arrived after the round they were asked for, and 101 triggers were skipped because Sol was still busy. Jev ends planning early (median executor round 3.4 s) while Sol takes 9.0 s median, 20.4 s p95 and 23.1 s at most (272 calls). The D-51 experiment held every round open 10 s: plans then lagged one round instead of 3 to 6, but 10 s is shorter than about half of Sol's calls.
- **Choice (user):** hold only the rounds that ask Sol for a plan, and hold them until the plan lands instead of for a fixed time. `[agents] hold_for_plan = true` in arms A, B and C.
  - A trigger round is one `TriggerSchedule.reasons()` names (stage start, augment, carousel), or one where Jev raises a replan.
  - On such a round, Jev's END_PLANNING waits until the ledger holds a plan it didn't have when the wait began. Then Jev decides again with the new plan. The wait never runs past 1 s before the round timer, and lasts at most 30 s with no timer.
  - A replan that comes with END_PLANNING returns an empty step first, because the runner asks Sol only after the step returns. A replan raised again while the round already waits doesn't restart the wait.
  - Other rounds end when Jev chooses to, as before. `min_round_s` (D-51) stays for the experiment config but is off in the arm configs.
- **Why:** the 30 s timer is the game's own, so nothing gets more time than a real player would, and the rule is the same in every arm. It holds about 12 to 15 rounds a game instead of every round.
- **Limits:**
  - `LlmExecutor` (arm B's executor) has no hold, as with D-51. Arm B is paused (D-47); add the same rule there before it runs.
  - If a trigger is skipped because Sol is busy and the in-flight plan lands before Jev's first step, the round waits for a plan that isn't coming, up to the timer. Rare once plans land in their own round.
  - A Sol call longer than about 29 s still misses its round.
- **Dev 1 difference:** none in `runner.py`; the wait is inside `DecisionExecutor`.

### D-57 A strategy primer and the gold and HP rules in Sol's sheet
**Status:** decided by the user, 2026-11-28 (Phase 6)

- **Problem:** Sol's sheet was all data (units, traits, items, odds) with no strategy, and left out rules in `data/config.json` that decide gold and HP. Observed play hoarded gold to the end, held components unused, and kept one carry all game (D-52 game, seed 149905).
- **What:** three new sections in `prompts/cheat_sheet_sol.md`, all from `scripts/build_cheat_sheet.py`:
  - **Gold and HP rules**, generated from `config.json`: income and its stage 1 ramp, interest breakpoints and when interest is paid, streak gold (win and loss pay the same, `engine/economy.py`), the PvP win bonus, player damage (stage base plus 1 per surviving enemy unit), round structure, augment and carousel rounds, passive XP, bench and item slots.
  - **Strategy primer**, hand-kept in `prompts/strategy_primer.md` and copied in: gold (interest floors, rolldowns, a standard leveling curve, slow-rolling for reroll comps), HP triggers (below 50 in stage 4 roll down; below 30 all in), tempo and items (strongest early board, finish items early, a fielded item holder as the carry until the real carry is fielded), flexing by 3-2, and augment and carousel picks. It names no champion or item, and says it's rules of thumb, not simulator facts.
  - **Utility items**, generated from `data/native_items183.json`: what Item Remover, Golden Item Remover, Reforger and the three Champion Duplicators do in this engine (their `InstantUse`, cost limits and reuse). The build fails if one is missing.
  - `prompts/planner.md` points Sol at the two new sections and asks it to write them into the plan's fields.
- **Why:** the numbers can't drift from the engine, and the judgement part is in one file that's easy to review and freezes with the prompts (D-21).
- **Not changed:** Jev's sheet (`cheat_sheet_jev.json`), to keep its input size and latency as measured (D-15). Jev still doesn't know what an Item Remover does; that belongs with the executor-rule changes.
- **Cost:** about 4,400 more characters (18.0K to 22.4K) in Sol's cached prefix, so little extra per call after the first.

### D-58 One fixed schema for Sol's picks, so picks hit the prompt cache
**Status:** decided by the user, 2026-11-28 (Phase 6)

- **Problem:** the pick schema listed the offer's own indices (`"enum": sorted(choices)`). OpenAI caches the response schema ahead of the instructions, so an offer whose indices differed from earlier picks missed the cache and wrote the whole 7-10K-token prefix again at $2.50/M instead of reading it at $0.10/M. In four arm A games (`runs/hold`, `runs/primer` on seeds 1013 and 149905), 8 of the 11 cache misses were picks, mostly carousels, costing $0.04 to $0.08 a game, 15 to 25% of Sol's spend.
- **Choice:** `PICK_SCHEMA` is the same for every pick: `{"index": integer}` with no enum. The message lists the choices and asks for an index. `pick()` already falls back to the first choice and logs a fallback on an index not in the offer.
- **Why:** no change to what Sol sees about the offer, and the validity check was already in code.
- **Cost:** Sol can now return an index outside the offer; that shows up as a pick fallback (Phase 6 tracks fallbacks). Check the fallback count and cache misses on the next dev run.

### D-59 Executor rules for spending and items, and cheaper agent calls
**Status:** decided by the user, 2026-11-28 (Phase 6)

- **Problem:** with the primer (D-57), Jev still held 70g on average in stages 3 to 5 (seed 1013) and left components in the bag. Separately, Jev's sheet was 43 to 73% of every Jev request.
- **Spending** (`prompts/executor.md` rule 5, `annotations()`):
  - Spend gold above the plan's roll floor; before the first floor, roll only gold above 50; below 30 HP (`LOW_HP`, as in the primer), roll down whatever the floor says.
  - A reroll's note says how much gold is above the floor, or that low HP overrides it. The END_PLANNING note lists gold above the floor, or unspent gold at low HP.
- **Items** (rule 6, `item_holder()`, `_equip_note()`):
  - The item holder is the carry if it's on the board, else the first target unit on the board, else the fielded unit with the most stars, then items. This stands in for a plan field, so the Plan contract shared with Dev 1 is unchanged.
  - An Equip note says "on the carry" or "on the item holder", and "completes <item>" (and whether it's a priority) when the unit already holds the matching component. Utility items get what they do; a Duplicator notes a third copy. Other Equip options get no note: naming the holder on each of up to 144 options cost more than the cut sheet saved.
  - The END_PLANNING note counts ways to equip a component on the board and names the item holder once.
- **Arm B** (D-56's open point): `LlmExecutor` uses the same plan wait through `_PlanWait`. A batch keeps its actions before END_PLANNING; the END waits. The wait now looks for the END_PLANNING label itself, so a pending choice (which hides END) is never held.
- **Cost:**
  - `rules_in_play()`: Jev's sheet is cut to the champions on the board, bench, shop or in the plan, their traits, items held or planned (with recipes), and the shop odds for this level and the next. The Equip notes say when an equip completes an item, so the full recipe list isn't needed. A first version kept every item buildable from held components: 54 items at 4-2 in seed 1013.
  - Two-stage steps (D-29) ask the replan questions with the category, and skip the second call when the category has one action.
  - `planner.md`: notes at most 40 words. They ran 90 to 120.
  - Tested and not changed: without the ledger breakpoint, the gateway still writes the whole new prompt to the cache (4 calls, 2026-11-28), so removing it saves nothing. A saving is possible by putting the append-only round log before the current plan in `Ledger.render()`, which is Dev 1's file.
- **Not changed:** arm C's `DecisionPlanner` still gets the full sheet.

### D-60 Prompts frozen again, after D-56 to D-59
**Status:** decided by the user, 2026-11-28 (Phase 6). Replaces D-54's freeze. **Superseded by D-64**, which freezes the prompts again after D-63. The `prompts-frozen-v2` tag was never created.

- **Choice:** the held-out runs use the improved agents: the plan hold (D-56), the strategy primer and Sol's sheet (D-57), the fixed pick schema (D-58) and the executor rules (D-59). Freeze `prompts/`, the shared `[agents]` settings and `configs/arm_*.toml` as they are on `main` at the commit that merges this decision. Tag it `prompts-frozen-v2`. The frozen `prompts_sha` is `6d17937b1f97aaa3b326950397a6b777ca22e76d45ba889fc51246b70425c61f`. Pass it to `scripts/analyze.py --frozen-prompts-sha` for the held-out tables (D-21).
- **Why:** D-56 to D-59 were built on dev seeds after D-54's freeze and change how arms A, B and C play. Freezing the earlier prompts would test a system we no longer mean to report.
- **How this came about:** D-56 to D-59 were numbered D-55 to D-58 on a local branch while Dev 1 recorded D-54 and D-55 on `main`. They were renumbered when the branches were merged, along with every reference in code, configs, prompts and `BUGS.md`.
- **Still to do before the held-out runs:** D-54's justification, the arm A re-check, used the old prompts. Re-run the 20-seed check (arms A, S and S2, `seeds/check-dev.txt` and `seeds/check-random.txt`) with these prompts, and record the result here. Tell Dev 1, who recorded D-54.
- **Not frozen by this:** harness fixes outside `prompts/` and `configs/`, as in D-54.

### D-61 A live view of a game while it plays
**Status:** decided by the user, 2026-11-28 (Phase 6)

- **Why:** to watch a game as it happens instead of only after it ends (D-53 left room for this).
- **Board after every step:** both executors (`DecisionExecutor`, `LlmExecutor`) call `_Agent.snapshot()` when a step begins. It writes a `start` snapshot on a round's first step and a `step` snapshot on later steps. It writes nothing when the board hasn't changed since the last snapshot. The page shows the latest `step` as **Now**.
- **Arm S:** Dev 1's `run_scripted` (`systft/runner.py`, from `eval/scripted-seat-events`) records `start` and `end` snapshots for each round, so a free arm S game can test the live view. It has no `step` snapshots, so it has no **Now** board. This branch's own arm S change to `scripts/run.py` was dropped in the merge with `main`.
- **Server:** `scripts/view_game.py` `live_server()` is a stdlib `ThreadingHTTPServer` bound to `127.0.0.1` only. `GET /` returns the page. `GET /data?v=V` returns 204 when nothing has changed, and otherwise the game data with a new version. The version is the trace's size plus whether `result.json` exists, and the data is cached by version. A half-written last trace line is left for the next read. A game without `result.json` has status `running`.
- **Page:** it polls every second (every 5 seconds after an error). It follows the newest round until you move away, and **Jump to live** resumes. The badge shows the round and the seconds left, then the placement once the game ends. The final **Fought** board of an eliminated player is empty, because the engine clears it, and the page says so.
- **CLI:** `systft play ARM SEED --watch` serves the first seed's folder and opens the browser. When the game ends, it waits 2.5 seconds for the page's last poll, then writes `view.html`. `systft view ARM SEED --live [--port N]` watches from another terminal, naming the folder as `play` will.
- **Cost:** no model calls. Trace grows by about 1 KB per step that changes the board. Each poll costs one `stat`, plus a re-read of the trace when it has grown.
- **Prompt freeze (D-60):** `prompts/` and `[agents]` are unchanged. Step snapshots only write to the trace, and what Jev and Sol are sent is the same.
- **Dev 1 difference:** none; `systft/runner.py` and `systft/env/` are untouched.

### D-62 The view names the augments taken
**Status:** decided by the user, 2026-11-28 (Phase 6)

- **Why:** the live view and replay didn't show which augments the seat held. Game state has no augment list, and the runner's `pick` event records only the applied action index.
- **What:** both planners (`LlmPlanner`, `DecisionPlanner`) emit an `offer` event before each pick: the kind and every choice's index, name and description. `scripts/view_game.py` names the runner's `pick` from it, using the applied `choice`, so a defaulted pick is named correctly. Arm S's picks are named from the scripted seat's `Pick augment ...` decision labels. The page has an **Augments** card listing each augment taken so far, with the round it was taken in; hovering shows the description.
- **Not changed:** game state and every model request are the same, so the D-60 freeze holds. Augments aren't added to `env.state()`, because Jev's payload sends the whole state. `summarize` ignores `offer`, so counts and costs don't change.
- **Older games:** agent games played before this have no `offer` events. Their picks show as "augment pick" without a name, and the card stays empty. Arm S games with action labels are named.
- **For Dev 1:** `systft/replay.py` could name Sol's picks from `offer` events the same way, if the blinded replays should show them.

### D-63 Fixes from seeds 148295 and 88888: plan wait, board housekeeping, selling, fewer replan flags
**Status:** decided by the user; built on `feature/play-fixes` 2026-11-28 and merged into `main` 2026-11-29 (`7cd1f00`, Phase 6). Numbered D-63 because D-62 was taken by the augments in the view. It changes `prompts/`, so the prompts are frozen again in D-64.

- **Why:** two free arm A games on `main` (`runs/play/a/arm_a/148295`, 8th, and `.../88888`, 4th) showed six problems, logged as bugs #9 to #13 in `BUGS.md`:
  - The plan wait (D-56) let Jev play three rounds on an old plan: the 5-4 replan in 88888 ("Cancel level nine; roll now") was recorded at 6-1, after Jev spent 52g on XP at 38 HP.
  - Jev ended rounds at level 9 with 8 units fielded.
  - AUTO_PLACE's swap path left tanks in the back and ranged units in front (40% and 26% of fielded units on the wrong row).
  - Jev almost never sold, so the bench stayed full, and rerolled into shops it couldn't buy from (56 of 78 rerolls in 148295 were with 8 or 9 units on the bench).
  - Jev flagged the same replan_if condition on every step (27 flags skipped as `planner_busy` in 88888), keeping Sol busy with plans that called the flag premature.
- **Plan wait (`_PlanWait`):**
  - A plan is due from the round it was asked for until a plan written since the request has a `based_on_round` of that round or later. The old test was "the plan count moved", so an older plan landing ended the wait. Counting only plans written since the request (added 2026-11-29) also keeps a replan flagged after the round's own plan landed from being answered by that plan.
  - When an older plan lands during a hold, Sol was busy when the newer request came and the runner skipped it, so the executor asks again through the replan flag: "A plan was asked for at R while you were busy; plan for the current state."
  - The wait carries into later rounds while the plan is due, so every round's END_PLANNING waits, not only the trigger round's.
  - Per round, holds share one deadline (`MAX_HOLD_S` from the first hold, capped by the round timer). A due plan stops holding after `DUE_TTL_S = 60` s (Sol's timeout), so a failed or never-started request doesn't hold every later round.
- **Housekeeping steps (`_Housekeeping`, both executors, no model call):**
  - AUTO_PLACE is taken whenever the board has fewer units than the level and the bench has units, once per board size per round (in case nothing fits).
  - Before a decision that ends the round, a misplaced unit is moved: melee (attack range 1, from `data/champions.json`) on rows 6 or 7, or ranged on rows 4 or 5 (the seat's own frame, `engine/hexgrid.py`). A melee and a ranged unit on the wrong rows swap hexes; a lone one moves to a free hex in its rows, nearest column first. It's a Select then a Move, at most 6 per round, only with 3 or more actions left. The trace marks these decisions `"forced": true`.
  - Done in `systft/agents.py` rather than the adapter or `rl/opponents.py`, which are Dev 1's and tft_rl's.
- **Selling and the bench (notes):** a bench unit that isn't a target or the carry, is a 1-star, and isn't one of a pair is "not in the plan: sell" (", the bench is full" when it is). With a full bench, the reroll note says a new shop can only merge copies and to sell first, and the END_PLANNING note lists the units to sell when the bench has at most one free slot.
- **Replan flags:** `DecisionExecutor` asks each replan_if condition at most once a stage. After Jev flags it, the noul question for it is dropped until the next stage. Arm B's executor returns free text, so this doesn't apply to it.
- **Prompts:**
  - `executor.md`: rule 7 sells units the notes mark, or the plan's notes name, most of all with a full bench. The manual-move line now says the harness fixes rows.
  - `planner.md`: replan_if conditions name facts the executor can check now, not future steps, and are flagged at most once a stage; notes name the units to sell.
- **Freeze:** the prompt edits change `prompts_sha` from D-60's `6d17937b…` to `fd486bc6…`. D-64 freezes them. The code changes alone would count as harness fixes under D-60's last point, but they change how the agents play just as much.

### D-64 Prompts frozen again, after D-63
**Status:** decided by the user, 2026-11-29 (Phase 6). Replaces D-60's freeze.

- **Choice:** the held-out runs use the agents with D-63's fixes. Freeze `prompts/`, the shared `[agents]` settings and `configs/arm_*.toml` as they are on `main` at the commit that records this decision. The local tag `prompts-frozen-v3` marks that commit. The frozen `prompts_sha` is `fd486bc6475eccf6e6cce44d59342ef516f0b9b3879b3979c2d76ab61a854c0d`. Pass it to `scripts/analyze.py --frozen-prompts-sha` for the held-out tables (D-21).
- **What changed since D-60:** only `prompts/executor.md` (the sell rule, and the harness moving units) and `prompts/planner.md` (checkable replan_if conditions, flagged once a stage; notes name the units to sell). `[agents]` and `configs/` are unchanged. The tag is `v3`, not `v2`, because D-60's `v2` was never created.
- **Why:** D-63 fixed bugs that decided games (the plan wait, open board slots, unit rows, a full bench). On 7 dev games with the fixes, arm A placed 1, 7, 4, 2, 1, 2, 1 (log, 2026-11-28 and 2026-11-29). Freezing D-60's prompts would test a system we no longer mean to report.
- **Still to do before the held-out runs** (carried over from D-60): re-run the 20-seed check (arms A, S and S2, `seeds/check-dev.txt` and `seeds/check-random.txt`) with these prompts, and record the result here. Tell Dev 1, who recorded D-54. Rerunning a few dev seeds would also confirm D-63's plan-wait follow-up, which the five games on 1000 to 1004 predate.
- **Not frozen by this:** harness fixes outside `prompts/` and `configs/`, as in D-54 and D-60. D-63's code changes are part of this system; later code changes that alter how the agents play should be recorded and judged the same way as a prompt change.
- **Open with it:** bug #14 (AUTO_PLACE fields duplicate copies) is a harness fix, so it can land after this freeze; it changes play, so record it as above.

### D-65 Structured directives for the next board and economy

Sol writes sales, spend mode and roll-down target, completed items by holder, the next board and HP overrides as plan fields. Arm C uses empty directives and save mode with its existing economy schedule. Old plans receive the same defaults.

Both executors can read the same directives. The lowest matching HP threshold overrides the mode and floor, so advice can still apply when the plan arrives several rounds later.

### D-66 Legal actions carry plan-specific notes

Both executors see the active spend target, sale and board priorities, and recipes that finish on the chosen holder. When both components for an assigned item are in the bag, the note also identifies the first equip. Notes explain the effect of consumables and warn when AUTO_PLACE could undo board_now. At most one option receives a recommendation based on the shared executor priorities.

Options stay available through Jev's category and action group menus even when a category exceeds the provider's option limit.

### D-67 Full plans run on their own schedule

Request a full plan at the opening, at each stage change and on executor replans. The single-seat adapter starts stage requests as the previous fight begins. Augment and carousel picks run independently. A busy planner keeps one pending request, using fresh state when it starts. The same replan reason can trigger once every three planning phases.

Trace the target round alongside the state round and recorded round. The analysis reports both the original late definition, which measures the age of the snapshot, and whether a plan missed its intended round.

### D-68 Benchmark meta lineups in the Set 18 simulator

Compare the live-meta lineups on dev seeds against the default scripted field. Use the opponents' GreedyPolicy with STANDARD economy throughout. From 3-2, prioritize the lineup when buying, keeping bench units and breaking ties within each star tier when fielding. Use normal bot item choices. Report completed games and failures by comp alongside the simulator base git SHA.

D-55 and the standalone evaluation in dev1-differences.md item 10 reproduce the weak original policy without the SysTFT adapter. Keep Arm S for historical comparisons and base this sweep on the stronger opponent policy.

By 3-2, the planner should choose the direction from upgraded units and current items. The live lineups and scripted results serve as guides.

### D-69 Opponent scouting and contested targets

Planners get active traits, up to four main units with star levels, and each living opponent's overlap with the current targets. Executors get a count per targeted champion and a contest note on relevant Buy options.

A living opponent counts once per target champion held on board or bench. The replan condition holds when at least two opponents hold the same target. Main units are ranked by completed items, stars and cost.

### D-70 Manual placement keeps its board notes

Manual Select and Move options keep their board_now notes and stay available to both executors. They are ineligible for the recommended tag. The funded Arm A run spent 128 of 817 executor decisions on manual placement and recorded 12 sequences where AUTO_PLACE immediately benched the unit Jev had just fielded.

Compare this change with the funded run on seeds 1010–1013 using the same prompts and arm config. Measure manual steps, immediate reversals and placement.

The four-game rerun placed 5th, 7th, 2nd and 3rd, for a mean of 4.25 versus 6.50 in the funded control. Manual placement fell from 128 of 817 decisions to 83 of 961. Immediate reversals rose from 12 to 34, with 33 in seed 1010. Sol timed out once on seed 1012. The executor had zero fallbacks in both runs.

### D-71 AUTO_PLACE previews its first move

The AUTO_PLACE label identifies the unit it would field, its hex, and any unit it would bench on the first move. The label flags when that move would undo the last successful manual placement of this planning phase. The preview uses the same simulator choice as execution and leaves all action indices available.

Compare the preview with the D-70 run on seeds 1010–1013. Count immediate reversals and manual placement decisions, then compare placement.

The preview run recorded zero immediate reversals, down from 34. Manual placement fell from 83 of 961 decisions to 24 of 902. Placements were 2nd, 5th, 3rd and 5th, for a mean of 3.75 versus 4.25 in D-70. Both runs had two top-four finishes. All 32 plans written in the preview run missed their intended round. The preview run had zero model fallbacks.

### D-72 Hold a round open only while its plan is on its way

In the D-71 run, rounds lasted about 8 s of wall time (median), and full plans took 23 s (median), up from 15 s on main. The D-65 fields raised Sol's output from about 700 to 1,100 tokens, and latency grows by about 20 ms per token. A plan therefore always landed two or three rounds after its snapshot, and all 32 plans missed their target round. D-67's early stage requests save one round, about 8 s.

With `[agents] hold_for_plan = true`, the runner holds Jev's END_PLANNING while a plan request aimed at this round or an earlier one is in flight. When the plan lands, Jev decides again with it. The hold stops 3 s before the phase deadline (`HOLD_MARGIN_S`) or when the request fails. Requests aimed at a later round never hold the current one. Rounds without a pending plan stay fast. Each hold writes a `hold` trace event (seconds, plan_arrived), and the result summary counts holds, answered holds and seconds held.

- **Why not `min_round_s` (D-51):** a fixed hold slows every round, and 10 s no longer covers a 23 s plan. The plan-aware hold costs time only in rounds that wait for Sol.
- **Why this is fair:** a real planning phase lasts 30 s and combat adds more, so Sol never gets more time than in a live game. The simulator stays stricter than the live game because its combat takes no wall time.
- **Config:** built and measured as `configs/arm_a_hold.toml` on a branch that predated D-56. In the merge (D-74) it replaced D-56's wait in the executors, under the same `[agents] hold_for_plan = true` that D-56 set in arms A, B and C, and the experiment config was removed.
- **Measure:** missed-target fraction, plan lag, holds and seconds held, game wall time, cost, then placement.
- **Result, seeds 1010–1013 against D-71** (`runs/harness-improvements/comparison-hold.json`): plans that missed their target round fell from 32 of 32 to 1 of 33. Plan lag went from 1–6 rounds to 0 rounds for 12 plans and 1 round for 21; a 1-round lag is a combat-phase request landing in its target round. 29 of 30 holds ended with a plan, and holds averaged 98 s per game. Games took 8.0 minutes instead of 5.0, and cost stayed at $0.37. Placements were 3rd, 1st, 3rd and 1st (mean 2.00 against 3.75). Arm A's own run-to-run swing on these seeds is 1.75 places, so the placement change needs the 20 check seeds. An earlier attempt lost the network about 21 s into every game and is kept in `after-hold-network-outage/`; it isn't evidence either way.
- **Result on the 20 check seeds** (`seeds/check-dev.txt` and `seeds/check-random.txt`; `runs/harness-improvements/check-hold/`, `comparison-check-hold.json`). This was the branch as a whole (D-65 to D-73) under `arm_a_hold.toml`, against main's arm A and S2 from `runs/check-resync/`. Mean placement was 3.80 against 4.60 and 4.60, with 11 top-four finishes (against 9 and 9), 7 wins and one 8th. Hold - main A = -0.80 (95% bootstrap CI -2.15 to +0.55), better/same/worse on 9/6/5 seeds. Hold - S2 = -0.80 (95% CI -1.85 to +0.30), 12/3/5. On the 16 seeds not used to tune this branch (all but 1010–1013), the means were 3.75 against 4.69 and 4.38. Both intervals include zero, so the gain is likely but not established. Mechanical changes against main's arm A: missed-target plans fell from 82% to 5%, rounds ending stage 3+ with 55+ gold from 88% to 30%, loose components from 5.7 to 2.8 per round, and Item Remover equips from 57 to 34. Games took 6.4 minutes instead of 5.2. There were no failed games and no model fallbacks, and the 20 games cost $5.89. Five games interrupted when the run was stopped for a laptop close are kept in `check-hold-interrupted/` and excluded.

### D-73 Keep completed items on their holders

In the D-71 run, Sol's plans moved Sterak's Gage from Scuttlecrab (v4) to Brambleback, then on the bench (v5), and back to Scuttlecrab (v6). Jev followed each plan with an Item Remover. Item Remover equips rose from 3 on main to 16.

- The planner prompt now says to leave a completed item on its holder unless that unit is being sold or the new holder will be fielded next fight.
- The Item Remover note on a fielded unit says when every recipient is unfielded ("X is not fielded"), and that option is not recommended. The transfer stays legal.
- **Measure:** Item Remover equips, and transfers from fielded to unfielded units.
- **Result (same run as D-72):** Item Remover equips fell from 16 to 5. Both changes shipped in one run, so this drop can't be credited to D-73 alone. Faster plans also mean fewer stale assignments.

### D-74 Merging the harness branch with main: one plan hold, one set of notes
**Status:** decided by the user, 2026-11-29 (Phase 6). Merges `harness/actionable-plans` (D-65 to D-73) with `main` at `45fee00` (D-55 to D-64). `feature/live-view` was already in `main`.

- **Numbering:** the branch recorded its decisions as D-56 to D-64 while `main` used the same numbers. They were renumbered D-65 to D-73, along with the references in code and tests. Main's numbers are unchanged.
- **Plan hold:** main had D-56's wait in both executors (`_PlanWait`, revised in D-63), and the branch had D-72's in the runner, both under `[agents] hold_for_plan`. Running both would hold twice. The user kept D-72's: the runner knows which request is in flight and its target round, and D-67's queue keeps one pending request, so the skipped-trigger case D-63 worked around doesn't arise. On the 20 check seeds, D-72 cut plans that missed their round from 82% to 5%; D-56 has no comparable count.
  - `_PlanWait` keeps only round bookkeeping and D-51's `min_round_s` hold. `MAX_HOLD_S`, `DUE_TTL_S`, the re-ask on an older plan, and the executors' `triggers` field are gone. Their tests were replaced by runner tests: a replan that comes with END_PLANNING, an older plan landing first, a failed request, and an arm B batch.
  - The runner now also holds arm B: a batch's actions before END_PLANNING are played, and the END waits on a later step. It finds END_PLANNING by label (`_end_index`, with or without the underscore), so a pending choice is never held.
- **Notes (`annotations`):** one function. The plan's directives (D-65) drive the notes when the plan has them. Main's rules fill in where it doesn't: the item holder and utility-item notes when there are no `item_assignments` (D-59), "not in the plan: sell" for clutter (D-63), the full-bench reroll warning, and the low-HP override (D-59). At most one option is recommended (D-66). Where both sides noted the same thing, main's wording was kept: the Reforger note, and selling a 1-star single instead of the branch's "bench full, not a target: safe to sell", which also fired on pairs.
- **Executor steps:** main's structure is kept (housekeeping, replan questions on the first call, the single-option shortcut, once-a-stage flags). The branch adds groups past 255 options (D-66) instead of truncating, and the recommended tag on the category or group that holds it.
- **Fix found in the merge:** D-63's housekeeping looked up the exact label `AUTO_PLACE`. D-71's adapter labels it `AUTO_PLACE — first move …`, so the forced AUTO_PLACE would never have fired. Both now use `_is_auto_place()`.
- **Prompts:** `planner.md` keeps the branch's directive fields and the item-holder rule (D-73) with main's replan_if and notes rules and its pointers to the primer and rules sections. `executor.md` keeps main's "don't move by hand" rule but allows hand placement to field a board_now unit that AUTO_PLACE leaves on the bench; the harness still fixes rows before the round ends.
- **Freeze:** the merged prompts change `prompts_sha`, so D-64's freeze no longer holds. Don't freeze again until the 20-seed check (arms A, S and S2, `seeds/check-dev.txt` and `seeds/check-random.txt`) has run on the merged `main`. The branch's 3.80 on those seeds (D-72) predates main's D-56 to D-63 and doesn't carry over.
- **For Dev 2:** `rl/env.py` (a `before_combat` hook for D-67) and `rl/opponents.py` (an overridable `_field_board` for D-68) changed in tft_rl's copied code. Both are small and are listed in `dev1-differences.md`.

### D-75 Eight harness seats in one match, a lobby replay page, and augment descriptions from the engine
**Status:** decided by the user, 2026-11-29. Built on `feature/agent-game` from `main` at `d956e51` (D-74). The handoff notes are in `docs/dev2/agent-game-handoff.md`.

- **Lobby configs:** a config with `seats = [...]` (one arm name per seat) plays those seats as external players in one match through `Lobby` (`systft/env/multi.py`); its length sets how many seats are external, and the rest are tft_rl's bots. `configs/lobby_s.toml` is eight arm S seats, `configs/lobby_a.toml` eight arm A seats, `configs/lobby_a_two.toml` two arm A seats. Ordinary arm configs still take the single-seat path, and the held-out seed check applies to every model seat.
- **Folders:** `<out>/arm_<lobby>/<seed>/lobby.json` holds each seat's arm, status and placement, and `seat<N>/` holds that seat's `trace.jsonl`, `result.json` (with `"seat"`) and, for model seats, `ledger.md`. `show`, `view` and `inspect` work on a seat folder. `analyze.py` leaves lobby seats out of single-seat statistics. A failed lobby is retried as a whole; finished seats are kept.
- **Per seat:** arm A seats each get their own planner, executor, ledger, tracer and `hold_for_plan`. Fixes needed for several seats: lock waits no longer charge a seat's clock (BUGS.md #15), each seat registers its external policy at reset (#16), action labels are read under the lobby lock (#17), scripted seats wait for combat and readiness and fall back to the final placement (#18), and every live seat gets D-67's combat-phase plan request (#19).
- **Speed (#20):** `TFTEnv(info_mask=False)` skips the action mask in step and reset info, which SysTFT never read; RL callers keep it by default. One mask build reuses the player fingerprint across its read-only candidate previews; applying a transition still fingerprints the live player. A single-seat arm S game is event for event the same as before (1.2 min against 2.1). These are local changes to tft_rl's code, listed in `dev1-differences.md` #13.
- **Results, seed 149905 and 1000:** eight scripted seats took 6.6 min, with placements 1 to 8 and every seat `ok`. Eight live arm A seats took 12.1 min against the 10-minute target, cost $2.02, and missed 19 of 78 plans' target rounds; rounds holding for a plan took 9.4 of the 10.2 min of planning time. Two arm A seats took 6.1 min and $0.55. A single-seat arm A control on the same tree missed 2 of 10 plans the same way, so that pattern (BUGS.md #23) comes from the merged `main`, not the lobby. Fix #23 and time the eight-seat game again before changing the timer or the target. Lobby games aren't reproducible from the seed, because seats share `match.rng` and the pool in lock order (#21).
- **Replay page:** `scripts/view_game.py` draws a lobby as one page with a button per seat (also the number keys, another seat's Lobby HP row, and `#round/phase/seat` in the address), keeping the round when switching. `--live` follows every seat. Hovering a unit shows its traits with the board count and breakpoints, and hovering an augment shows its description.
- **Augment descriptions:** the pinned data has no tooltip text, so `systft/augment_text.py` writes each of the 592 augments' description from the parameters the engine reads (board stats, grant programs, owned lifecycle rules, combat rules, player-level keys) and says when an effect isn't modelled. It replaces the adapter's old text, which listed ignored parameters and left grant champions blank. **This changes Sol's input** when it picks an augment, so arm A results from before and after D-75 aren't strictly comparable on augment choice. The replay page uses the same text.
- **Data fix (#24):** five augments gave whole-number damage amp (35 for +35%), so a seat that picked one dealt 8 to 36 times its damage. They're rescaled in `data/augments.json` to match the `DA_` versions, with a test against any percentage stat of 1 or more. Dev 1's data, so it's listed in `dev1-differences.md` #14.
- **Freeze:** D-74's freeze is still lifted; the 20-seed check on the merged `main` should now run on this tree.

### D-76 Show sampling uncertainty in the simulator comp table
**Measured 2026-11-29.**

- Use the 1010–1019 comp sweep for Sol's generated sheet. Show mean placement, its sample standard error, top-four rate, completed games and failures. Describe the estimates as rough tiers and choose from the actual board, items and shop.
- The `39e0b4db…` prompt hash in all 20 check-hold runs matches `prompts/` at `1c334dc`, where the two-seed table gives Brambleback a 3.50 mean and 100% top four. The ledger histories name it in 19 games and end on it in eight. Those eight average 5.38, and the remaining 12 average 2.75. Several games switched away from Brambleback earlier, so measure both exposure and persistence.
- In the sweep, 119 of 120 games completed. Juggernaut Ashe averaged 3.20 (SE 0.80), and Riftbeast Brambleback averaged 5.10 (SE 0.57). Juggernaut Maokai & Draven had nine completed games and one Fishbones error. The aggregate, original per-game log and reconstructed attempts are under `runs/knowledge-ablation-dev/`.
- Use the merged `d956e51` harness for a fresh control, then change only the table shown to Sol. Pair the live comparisons on dev seeds 1010, 1012, 1014, 1016 and 1018 to fit the Jev budget. Compare placement, top four, planned comp at 4-5, ever-planned carry and fielded 2-star carry. For the comp distribution, use the carry plus the largest unique overlap of at least two other target units with a listed lineup. Use the last available round for games ending before 4-5.
- The control in `runs/knowledge-ablation-dev/00-control/` placed 8, 6, 1, 7 and 1 (mean 4.60). Two of four eligible games fielded the planned 2-star carry by 4-5. Two games were planning for Riftbeast Brambleback at that checkpoint. Jev cost $0.34 and Sol cost $0.95 at the configured rates.
- The table trial in `01-sim-table/` placed 8, 3, 7, 7 and 1 (mean 5.20). Top four stayed at 2 of 5. The paired difference was +0.60 places (95% bootstrap CI −1.80 to +3.60). Brambleback went from two games to zero as a planned carry at any point, and 4-5 carry hits rose from 2 of 4 to 4 of 5 eligible games. Keep the correction for factual accuracy and the carry-selection change. The placement interval is too wide to establish an effect.
- A fresh scripted S2 repeat matched the historical results seed for seed, with places 5, 7, 5, 7 and 4 (mean 5.60). Its mean level was 7.0 at 4-2 and 8.0 at 4-5. The simulator's STANDARD schedule targets 8 at 4-5.

### D-77 Ask Sol to reassess a missing or unupgraded carry at 4-1
**Measured 2026-11-29.**

- With `replan_missing_carry`, check board and bench at the 4-1 transition. If the last planned carry is absent or only 1-star, add that fact to the stage plan request and ask Sol to consider an upgraded unit it can field this round. In the single-seat adapter the check joins the existing early request before the preceding fight.
- A carry can appear in the plan for several rounds without reaching the board as an upgrade. The checkpoint gives Sol an ownership fact and asks for an immediate alternative while there is still time to stabilize.
- Compare with the D-76 cohort on the same seeds. Count checkpoint requests, carry switches, unique carries per game, fielded 2-star carries at 4-5 and placement. The carry-hit denominator requires a named carry and a 4-5 board snapshot that survived combat.
- The checkpoint fired in three of five games. Each 4-1 stage plan changed its carry (Karma to Cassiopeia, Sivir to Tristana, and Aphelios to Kayle). Across the full games, switches rose from 9 to 16, distinct carries per game from 2.6 to 3.2, and 4-5 carry hits from 4 of 5 to 5 of 5. Mean 4-2 HP was 62.8, up from 53.8.
- The trial in `02-carry-pivot/` placed 4, 1, 1, 4 and 1 (mean 2.20). Paired differences were −3.00 places against D-76 (95% bootstrap CI −4.80 to −1.20) and −3.40 against S2 (−4.80 to −2.00). The trial averaged $0.30 per game at the configured rates. These five games are dev evidence and the checkpoint fired in only three.

### D-78 Use loose components before Jev closes planning
**Measured 2026-11-29.**

- With `equip_loose_components`, an END_PLANNING decision starts a bounded pass over legal component equips on fielded units. Prefer the planned recipe and holder, then the carry or current item holder, with a completion and unit strength as tiebreakers. Re-read legal indices for each equip and leave time and one action to close the round.
- Components left in the bag add no combat strength. A single pass keeps the extra actions bounded and uses the same simulator legality and item-combination rules as Jev's other steps.
- Compare with D-77. Count applied fallback equips, mean loose components and items equipped at 4-1 and 4-5, and mean placement.
- `03-component-pass/` applied 53 fallback equips. Mean loose components went from 2.4 to 0.2 at 4-1 and from 2.0 to 0.0 at 4-5. Board items rose from 4.4 to 5.0 and 5.6 to 7.0 at those rounds. This cohort averaged 4.00 placement (6, 1, 5, 7, 1), up from 2.20 with the checkpoint alone. The paired difference was +1.80 places (95% bootstrap CI +0.40 to +3.20). Mean 4-2 HP fell from 62.8 to 47.8 and mean level from 8.0 to 7.2. The trial establishes the inventory change on these seeds. Placement, level and HP also varied.

### D-79 Ask Sol to budget XP for level 8 by 4-2
**Measured 2026-11-29.**

- The component cohort averaged level 7.2 at 4-2 against a planned 7.5, and level 7.4 at 4-5 against a planned 7.5. S2 averaged 8.0 at 4-5. Under the carry checkpoint alone, Sol planned level 8 and Jev reached it at 4-2 on all five seeds.
- Require an explicit 4-2 target for a standard curve. Budget XP across 4-1 and 4-2, spending below interest floors when needed. Keep an exception for early survival and for credible low-cost 3-star lines backed by copies already owned. Put this in `prompts/strategy_primer.md` and rebuild the generated sheet.
- Measure planned and actual levels at 4-2 and 4-5, HP at 4-2, placement, and 4-5 carry hits against D-78 on the same seeds.
- `04-level-curve/` planned and reached level 8 by 4-2 in all five games, averaging 8.0 at 4-5 as well. Mean 4-2 HP rose from 47.8 to 66.8. Carry hits held at 4 of 5 and all five placements were top four (2, 3, 2, 3, 1). The mean of 2.20 matched the checkpoint-only trial and improved on the component trial by 1.80 places (95% paired bootstrap CI −3.80 to +0.40). The checkpoint did not fire in this cohort because each planned carry was already owned at 2-star or better.

### D-80 Show augment options when offered
**Measured 2026-11-29.**

- Drop the static augment catalogue from the generated planner sheet. Pick requests already name and describe each current option. Preserve those descriptions and the fixed response schema.
- The pre-trim sheet was about 23.7 KB and included nearly 400 names. Removing the list cuts more than 6 KB from the stable prompt prefix while preserving the information needed for each augment pick.
- Compare full-plan input tokens, including cache reads and writes, and median full-plan request latency against D-79. Use the trace schema name to exclude picks. Pair placement on the same seeds and report top four and 4-5 carry hits.
- `05-trim-augments/` lowered mean full-plan input from 10,638 to 8,966 tokens (−15.7%) and median full-plan latency from 19.62 to 18.69 seconds. The cohorts each had five top-four finishes and four 4-5 carry hits. The trimmed cohort placed 1, 1, 3, 3 and 1 (mean 1.80). Its paired placement difference against D-79 was −0.40 (95% bootstrap CI −1.40 to +0.40), within pilot noise. Its paired difference against S2 was −3.80 (−5.00 to −2.80), at $0.28 per game at the configured rates.

### D-81 Confirm the combined arm A on the remaining dev seeds
**Confirmed on dev seeds 2026-11-29.**

- Use `configs/arm_a_knowledge.toml` for the corrected comp table, carry checkpoint, component pass, explicit level targets and shorter sheet measured together in D-80. The component pass alone worsened mean placement. The combined build matched or improved on the checkpoint-only pilot and retained the inventory and input-size gains.
- Run that exact combination and S2 on the remaining dev seeds (1011, 1013, 1015, 1017 and 1019). Compare the paired placements and cost on this cohort and all 10 dev seeds. The confirmation adds no prompt or harness change.
- Arm A won all five confirmation games. S2 averaged 5.00 on those seeds (7, 3, 3, 7, 5). The paired difference was −4.00 places (95% bootstrap CI −5.60 to −2.40). Mean level reached 8.0 at 4-2 and 4-5, with no loose components at either checkpoint.
- Across 1010–1019 the combined build averaged 1.40 and S2 averaged 5.30. The paired difference was −3.90 places (95% bootstrap CI −4.90 to −3.00). Arm A had eight wins, ten top-four finishes and eight fielded carry hits at 4-5. It averaged $0.27 and 7.67 minutes per game. The highest recorded cost was $0.396. The pooled interval describes dev performance and includes the five seeds used to select the build.
- Jev usage totaled $2.53 across all 35 live dev games. The meter was corrected to handle fallback records during D-76, and spend was reconciled against the raw traces. The combined report and per-seed results are archived in `runs/knowledge-ablation-dev/phase1-summary.json`.
- The selected ten games match prompt SHA `aa2719070104e04ff7f4feca3690b376beea2a9d1ae53cac9ff492cf33847600` and config SHA `d5be0b10e34a094a7b3f7026b3cca5edc421333f9eec0fc6ade109040b0273f5`. Successful calls across all seven cohorts resolved to GPT-6.1 Sol `2026-09-29` and Jev `1.14.0`.
- The research freeze and paid held-out run require user approval. The proposed held-out target is a mean placement at or below 3.5 at a mean cost of at most $0.40 per game. Measure S2 on the same held-out seeds.

### D-82 Freeze the planner sheet experiment for 25 held-out seeds
**Approved and run 2026-11-30.** Results in D-83.

- Use the first 25 seeds of the fixed `seeds/heldout.txt` list, 100000–100024, for every condition and scripted S2. The user approved the $9–11 Jev estimate. The runner monitors trace usage across batches and stops for a provider limit or near the $11 ceiling.
- Keep the D-81 config, models, task prompts, simulator and executor rules fixed across the five LLM conditions. Select the planner sheet with `[agents] cheat_sheet_sections`. K-full uses the byte-identical D-81 sheet and serves as the frozen Arm A. K-no-meta removes both sources of meta information. K-sim-only keeps the existing simulator results table and removes the ranked-game lineup section. K-no-primer removes the strategy primer. K-min keeps champions, traits, items, shop odds, XP and economy, gold and HP rules, utility items and actionable mechanics.
- Record each game's selected sections and the effective planner sheet SHA in `result.json`. The archived study manifest records the seed list, config and prompt hashes, and resolved models. The full source prompt hash stays `aa271907…` across conditions.
- Compare placement paired by seed against K-full and S2 with percentile bootstrap intervals. Compare K-sim-only to K-no-meta for the simulator table's contribution and K-no-meta to K-min for the primer's contribution without meta. The specified five conditions estimate the live-meta increment given the simulator table. A direct live-only versus sim-only comparison would use a sixth arm.
- All four S2 failures reproduced with the frozen settings. Seeds 100000, 100002 and 100020 raised a native artifact inventory error. Seed 100017 raised a Fishbones error. The diagnostic replays live under `runs/knowledge-ablation-heldout/s2-retry/`. The placement analysis uses the available seed pairs from the original attempts.

### D-83 Held-out result for the planner sheet ablation
**Measured 2026-11-30.**

- All 150 scheduled attempts are recorded. Nine attempts raised a Fishbones error and four raised an artifact inventory error, leaving 137 placements. Seed 100017 failed in S2 and in four LLM conditions. Replays reproduced all four S2 errors. The original experiments and diagnostic replays retain their own results and traces.
- Removing the primer from the full sheet worsened placement by 1.10 places on 21 paired seeds (95% bootstrap CI +0.24 to +2.00). The estimate without meta was smaller and uncertain. Removing live meta from the full sheet changed paired placement by −0.05 (−0.67 to +0.57), and adding the simulator table to the no-meta sheet changed it by −0.18 (−0.86 to +0.50). The arms all retain mechanics. [Held-out results and full contrasts](../results/knowledge-heldout.md)
- K-full averaged 1.65 over 23 placements, and S2 averaged 4.10 over 21. K-full placed 2.35 places better on their 20 completed pairs (95% CI 1.40 to 3.35). Assigning eighth place to both missing K-full outcomes as a sensitivity check gives a 25-seed mean of 2.16, below the 3.5 target. K-full averaged $0.291 per completed game and $0.277 per attempt. One K-full game cost $0.412, above the $0.40 threshold for individual games. Jev cost $8.84 across all 125 LLM attempts at the configured rates.
- A live-meta-only arm would identify the direct comparison with K-sim-only. A mechanics ablation would identify the contribution of the shared mechanics. Repair the simulator artifact paths using dev cases before a future evaluation on fresh seeds. Replicate with other simulator snapshots or planner/executor pairs before generalizing.
- The report contains every result and four diagnostic replays, including timing, tokens, costs, placements and effective sheet hashes. The raw trace and ledger files remain under `runs/knowledge-ablation-heldout/`. [Per-game data and study provenance](../results/knowledge-heldout.json)

### D-84 Isolate the 4-1 carry checkpoint in eight-agent lobbies

**Protocol recorded 2026-11-30 before the paid pilot.** Use the D-83 runtime, prompts and sheet. The checkout's `main` is `bb4bcbb`, which matches `5d3c8a5` on the frozen study inputs.

- **Question and hypothesis.** Does K-full place better when it plays against otherwise identical agents with the checkpoint disabled? The checkpoint can redirect Sol from a carry that has stalled by 4-1. Shared champion pools could make stalled carries more common and increase the benefit when several seats contest the same unit.
- **Conditions and assignment.** Four seats use the original `configs/knowledge_ablation/k-full.toml`. Four use `configs/lobby/k-no-checkpoint.toml`, which changes only the arm name and `replan_missing_carry = false`. All eight run Sol and Jev on identical `wall` clocks. Rotate seat order because shops roll in seat order. The first and other even lobbies use `KNKNKNKN`, and odd lobbies use `NKNKNKNK`. Use fresh labels 200000, 200001 and onward. Thread order can change shared pool and RNG draws, so labels do not make games reproducible ([BUGS #21](https://github.com/zyang310/SysTFT/blob/main/BUGS.md#21-lobby-games-arent-reproducible-from-the-seed)).
- **Pilot and cap.** Run 200000 alone. Validate eight `ok` seats, placements 1 through 8, zero control checkpoint triggers, wall time and trace-derived Jev cost. Size the remaining attempts as `min(12, floor(($7.00 − Jev spent) / pilot Jev cost))`, and describe fewer than six planned additional lobbies as a pilot. Use at most two concurrent lobbies. Reconcile spend after each and reserve the highest observed lobby cost for new attempts and any outstanding portion of active attempts. Start no lobby whose projected cost could reach the $7.00 cutoff. Meter live traces and exclude fallback markers from billed attempts.
- **Stop rules.** Stop paid work immediately at $7.00 of Jev usage or on any provider credit or rate limit. Also stop for a new lobby failure, two consecutive failures, a pilot over 25 minutes or $1.00 of Jev, or a required change to the frozen harness, prompts or sheet. Keep all attempts, including known Fishbones and artifact-inventory failures, with no reruns. Leave BUGS #23 in place.
- **Primary analysis.** Compute mean K-full placement minus mean K-no-checkpoint placement once per valid lobby. Negative favors K-full. Placements sum to 36. Report the mean, a 95% percentile interval from 10,000 bootstrap resamples of lobbies, and counts favoring each arm or tied.
- **Trace analysis.** Compare 4-1 checkpoint triggers and on-time carry changes, fielded 2-star-or-better planned carry at 4-5, persistent unupgraded listed carry by the D-83 definition, HP and level at the end of 4-2, and level at the end of 4-5. Count written plans that miss their target, held seat-rounds, repeated holds, repeated holds with #23's same-round queued replan, and hold seconds. Measure costs and model outcomes from all attempts with traces and wall time per lobby. Use completed lobbies for placement and mechanism summaries.
- **Contesting.** For each seat with a named carry before its 4-1 stage request, count distinct other seats that planned the same carry before their stage request or fielded it on their first 4-1 board snapshot. Report contested and uncontested contrasts within lobbies containing both arms in that group. Compare those contrasts within lobbies containing both groups for both arms. Treat this as exploratory and report the number of lobbies contributing to each comparison.

### D-85 Measure the carry checkpoint in eight-agent lobbies

**Measured 2026-11-30.** 11 of 13 lobbies completed. The known artifact inventory error ended seeds 200003 and 200009.

- The pilot (seed 200000) took 15.28 minutes, used $0.4864 of Jev and validated all eight placements and zero control triggers. That budgeted 12 more lobbies. Every attempted seed is in the archive. The study paused between lobbies after 200010 and resumed from the same trace ledger.
- K-full minus K-no-checkpoint averaged +0.18 places across completed lobbies (95% lobby bootstrap CI −0.82 to +1.18). K-full led 5, trailed 6 and tied 0. The interval spans zero, so the placement benefit suggested by the five-seed dev pilot remains unconfirmed in this lobby mix.
- All six K-full checkpoint triggers changed the planned carry on time. The control recorded zero triggers. A 2-star planned carry was fielded at 4-5 in 38 of 41 K-full seats and 31 of 40 control seats. Persistent unupgraded listed carries occurred in 1 of 41 K-full seats and 4 of 40 control seats. In seed 200002, seat 2 switched from Kog'Maw to Karma while seat 7 fielded Kog'Maw. [Trace](https://github.com/zyang310/SysTFT/blob/main/runs/lobby-checkpoint/arm_lobby_checkpoint_even/200002/seat2/trace.jsonl)
- In the 7 lobbies with both arms in both groups, the contested minus uncontested contrast was +2.24 places (95% interval +0.57 to +4.10), indicating a smaller K-full advantage on contested carries in these lobbies. This exploratory comparison depends on the carries the seats happened to plan or field.
- Repeated holds with the #23 pattern affected 58 of 441 held K-full seat-rounds and 49 of 429 in the control. Lobby wall time averaged 15.55 minutes over all attempts (13.26 to 19.23). Traces recorded Jev $6.4797 and Sol $21.8346. [Results and execution trace](../results/lobby-checkpoint.md) · [Per-seat data](../results/lobby-checkpoint.json)

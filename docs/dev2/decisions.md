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

### D-09 Replay keys are a hash of the full request; a miss is an error
**Status:** decided

- **Choice:** SHA-256 of the canonical JSON of model, system, messages, tools, tool_choice, thinking and max_tokens. In replay mode a miss raises, and fixtures live in `tests/fixtures/replies/`.
- **Options:** key on the prompt text only, or fall back to a live call on a miss.
- **Why:** a full-request key never serves a reply recorded for a different request. Raising on a miss guarantees that CI makes no API calls, which the split plan requires for every PR.
- **Cost:** any prompt edit invalidates the fixtures for that prompt. To soften this, client tests use small synthetic prompts, so only the agent tests depend on the real prompts, and `scripts/record_fixtures.py` records them again in one command.

### D-10 Retries are bounded per profile and spend round time
**Status:** decided

- **Choice:** retry 429, 5xx and overloaded errors with exponential backoff and jitter, up to `max_retries` (default 1 for `jev`, 2 for `sol`). Timeouts aren't retried.
- **Why:** under `wall`, a retry spends the same clock the agent is playing against, which is realistic. Retrying a timeout would usually just time out again past the deadline. Jev gets fewer retries because a round has room for many of its steps.
- **Cost:** a bad stretch on the provider's side shows up as worse play. D-19 covers how that's tracked.

### D-11 Structured output through one tool per role
**Status:** decided; one point to check

- **Choice:** each call offers one tool (`step`, `write_plan` or `pick`) whose JSON schema comes from `systft/tools.py`. The tool is forced with `tool_choice` where the API allows it.
- **Options:** (a) JSON in the reply text, parsed afterwards; (b) a forced tool call; (c) agents drive the MCP server themselves in a multi-turn loop.
- **Why:** (b) is one call per step and the API checks the schema. It also fits the Step 0 protocols, where the round loop owns `env.act`. Option (c) adds round-trips inside a 30-second round. Sharing the schemas with `tools.py` keeps the field names in one place.
- **Check:** extended thinking may not allow a forced `tool_choice`. If not, the `sol` profile uses `auto` with a single tool and the parse-and-retry path in D-16.

### D-12 State goes into prompts as compact text
**Status:** open; settle at Phase 4, step 1

- **Choice (provisional):** `render_state()` writes short labelled lines. The full JSON stays in the trace.
- **Why:** indented JSON spends many tokens on keys and punctuation, and Jev reads the state on every step. Text that names units directly is also easier for a model to read.
- **Cost:** the renderer can drop a field by mistake. A test checks that every `GameState` field shows up. If the measurement shows little saving, switch to minified JSON.

### D-13 Measure the legal-action list before formatting it
**Status:** open; settle at Phase 4, step 1

- **Question:** the raw `PLACE` and move actions for a full bench and board could produce hundreds of lines per step.
- **Plan:** measure at 2-1, 3-2, 4-2 and 5-1. If the list is over about 150 lines, group the placement actions onto one line per unit, listing each hex with its index. Indices are never renumbered, so validation is unchanged.
- **Why wait:** there was no environment set up when this plan was written (see the log), so the size is unknown.

### D-14 Cheat sheet: generated, with one small hand-kept file
**Status:** decided

- **Finding:** `data/` doesn't record which traits pass the engine's checks (the "25 of 35" figure comes from tft_rl's migration check). Augments in `data/augments.json` have an `effect_id` and `params`, but no description text.
- **Choice:** `prompts/engine_status.toml` lists the incomplete traits and mechanics, sourced from tft_rl's check at `bf0ddd3`. The build script merges it in, and a test checks that every ID in it exists in `data/`.
- **Offers:** Step 0's `OfferChoice` has a `description` field, which Dev 1's adapter fills. With no description text in `data/`, the adapter will most likely build it from `effect_id` and `params`. The Sol prompt treats `description` as the only source and doesn't try to read it more closely. Check what the adapter produces once `env/adapter` merges.
- **Options:** hard-code the list in the build script, or leave the gaps out.
- **Why:** this is the only fact not in `data/`. Keeping it in one small file with its source noted is the least hand-written approach that's still honest. Leaving the gaps out would let the agents build around traits that don't work.
- **Cost:** the file has to be updated by hand when the simulator is copied again. The split plan already says not to do that mid-experiment.

### D-15 One cheat sheet per role
**Status:** decided

- **Choice:** Sol's sheet adds augment names by tier, which is about 592 names. Jev's leaves them out.
- **Why:** only the planner picks augments. Jev reads its prompt on every step, so each token there is paid many times, even with caching, because cache writes still happen per game. The sheet goes with the role, not the model, so arms B and C still use the same prompts per role.
- **Cost:** two generated files instead of one.

### D-16 Fallbacks follow the split plan
**Status:** decided

- **Choice:** if any index in a batch is outside the legal list, the whole batch is rejected. One retry is made with the error message, then Jev falls back to `END_PLANNING`, or Sol falls back to the previous plan. Each fallback is counted.
- **Options:** drop only the bad indices and run the rest.
- **Why:** a batch is an ordered intent, such as buy, buy, level. Running part of it can do something the model didn't mean. Rejecting the whole batch is simple to explain and to count.
- **Cost:** falling back to `END_PLANNING` gives up the rest of the round. Phase 6 aims to push fallbacks under about 2% of steps.

### D-17 Arm S goes through the adapter
**Status:** needs Dev 1

- **Choice:** ask Dev 1 for a scripted-seat mode in `systft/env/tft.py`, such as `TftEnvironment(agent_strategy="STANDARD")`, which plays tft_rl's `scripted_policy(env, econ=STANDARD)` and emits the same trace and result.
- **Options:** `scripts/run.py` calls `rl.evaluate.scripted_policy` directly.
- **Why:** the README says only `tft.py` imports the simulator. Going through the adapter also means arm S's `result.json` is built by the same code as the other arms, so `analyze.py` treats all arms the same way.
- **Fallback:** if the adapter is late, use one function in `scripts/run.py`, marked temporary, that does the direct call. Remove it once Dev 1's mode lands.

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

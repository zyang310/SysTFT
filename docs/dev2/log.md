# Dev 2 log

The newest entry goes at the top. Each entry gives the date, the branch, what was done, test results, decisions made or changed, and anything that changes the plan.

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

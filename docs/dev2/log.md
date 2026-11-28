# Dev 2 log

The newest entry goes at the top. Each entry gives the date, the branch, what was done, test results, decisions made or changed, and anything that changes the plan.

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

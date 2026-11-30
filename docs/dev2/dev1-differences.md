# Differences from Dev 1's implementation

Places where Dev 2's code or plan and Dev 1's `origin/harness/core` (`0882475`) don't match. They're collected here so all of them can go to Dev 1 at once before merging. Each item says what differs, what Dev 2 did about it, and what Dev 1 is asked to do, if anything.

Status: **handled** (Dev 2 adapted; Dev 1 only needs to know), **ask** (needs a change or an answer from Dev 1), or **info** (no action).

| # | Area | Status |
|---|---|---|
| 1 | Trace payload shapes | handled |
| 2 | Scripted seat for arm S | ask |
| 3 | Cheat sheet inside the ledger | ask |
| 4 | Replan raised mid-round | ask |
| 5 | Agent exceptions end the game | handled |
| 6 | Dependencies in `pyproject.toml` | info |
| 7 | Prompt paths in `configs/arm_a.toml` | info |
| 8 | Executors get no `Plan`, only ledger text | handled |
| 9 | Traits register only when a game is built | info |
| 10 | The scripted seat places 8th every game | ask |
| 11 | tft_rl's scripted flags crash in the engine | info |
| 12 | Two hooks in tft_rl's copied code | info |
| 13 | Action masks for external seats | info |
| 14 | Five augments' damage amp rescaled | ask |

---

### 1. Trace payload shapes (handled)

- **Dev 2 planned (D-24):** `action` with `status` `applied`, `denied` or `late`; `pick` with `offer_kind` and `choice`; `timeout` with `closed_by_harness`.
- **Dev 1 wrote (`runner.py`):**
  - `action`: `actions` plus the `ActResult` fields with no `status`, or `status` `timeout`, `error` or `empty`
  - `pick`: `kind` and `index`; an error pick has no `defaulted`
  - `plan`: `status` `written`, `abandoned` or `error`, and the last two have no `version`
  - `timeout`: `source`
- **What Dev 2 did:** `summarize` now reads both shapes (D-40), and it also counts executor timeouts and errors, pick errors, and abandoned or failed plans. A test plays the mock game through `run_game` into a real `Tracer` and checks that the summary has no error.
- **Ask:** keep these payload shapes stable, or tell Dev 2 before changing them. `runner.py` never emits a `denied` action; Dev 2's agents reject a bad batch before it reaches `env.act` (D-16), so a denial shows up as a `fallback` `model_call` instead.

### 2. Scripted seat for arm S (ask)

- **Dev 2 asked (D-17):** a scripted-seat mode in the adapter, for example `TftEnvironment(agent_strategy="STANDARD")`, so `scripts/` never imports `engine/` or `rl/`.
- **Dev 1's adapter** has no such mode.
- **What Dev 2 did:** D-17's fallback. One function in `scripts/run.py`, marked temporary, drives the adapter's `TFTEnv` with tft_rl's `scripted_policy(econ=STANDARD)`.
- **Ask:** add the mode, or confirm that the temporary function can stay.

### 3. Cheat sheet inside the ledger (ask)

- **Dev 1:** `Ledger(cheat_sheet)` puts one cheat sheet in the ledger's stable prefix, so every agent sees the same sheet.
- **Dev 2 (D-15):** each role has its own sheet. Sol's includes augments, and Jev's is JSON for its `state`.
- **What Dev 2 does:** builds `Ledger(cheat_sheet="")` and puts each role's sheet in that agent's own instructions, which also keeps it in the cached prefix.
- **Ask:** confirm the cheat-sheet slot can stay empty, or make it per role.

### 4. Replan raised mid-round (ask)

- **Dev 2 asked (D-22):** when Jev raises the replan flag mid-round and the planner is idle, start Sol at once.
- **Dev 1's loop:** keeps the latest `StepDecision.replan`, flags it after the round, and the trigger fires at the start of the next round. Sol therefore replies about one round later than it could.
- **Ask:** optional. Dev 2 can live with it, but it delays Sol by one round each time Jev asks.

### 5. Agent exceptions end the game (handled)

- **Dev 1's loop** re-raises any exception from `executor.step` or `planner.pick`/`plan` (a plan error is caught and traced; a step or pick error ends the game).
- **What Dev 2 does:** agents catch model errors and fall back themselves (D-16), so only a bug or a missing key ends a game. Such a game is recorded as `failed`.

### 6. Dependencies in `pyproject.toml` (info)

- `anthropic==2.14.0` is replaced by `openai==3.50.0` and `httpx2>=2.12,<3`, because Sol is OpenAI's GPT Sol (D-36). `pyproject.toml` came from Step 0, so Dev 1 should know.
- The README still calls Jev "a fast model"; "a fast decision model" would be accurate (D-27).

### 7. Prompt paths in `configs/arm_a.toml` (info)

- **Step 0:** `[planner] prompt = "prompts/sol.md"` and `[executor] prompt = "prompts/jev.md"`.
- **Dev 2 (D-45):** prompts are per role, so the paths are now `prompts/planner.md` and `prompts/executor.md`. Arms B and C use the same two files. Arm A also gained a shared `[agents]` table (thresholds and `max_batch`). The table is identical in every arm, and `TftEnvironment.from_arm_config` ignores it.
- **Ask:** nothing, unless Dev 1's code reads `prompt`. It doesn't today.

### 8. Executors get no `Plan`, only ledger text (handled)

- **Dev 1's protocol:** `Executor.step(state, legal, ledger_text)`.
- **Dev 2 needs:** the current plan's `replan_if` list, because Jev asks one yes/no question per condition (D-28).
- **What Dev 2 did (D-44):** `build_agents(config, ledger=...)` hands the game's `Ledger` to `DecisionExecutor`, which reads `ledger.plans[-1]`. The protocol isn't changed.
- **Ask:** nothing. If Dev 1 would rather pass the current `Plan` to `step`, that would also work.

### 9. Traits register only when a game is built (info)

- `engine.trait_capabilities.trait_capability` says Coven, Elderwood and Greenfather are `unimplemented` until a game exists, because `engine/set18_*.py` register their hooks lazily. After `TftEnvironment().reset()`, all 35 traits are modelled.
- **What Dev 2 did (D-43):** the cheat-sheet builder resets one game before asking. This is engine behaviour, so it's only a note; no change is asked for.

### 10. The scripted seat places 8th every game (ask)

- **Seen:** arm S (tft_rl's `scripted_policy` with `STANDARD`) placed 8th in 19 of 20 dev games (mean 7.95) and in 36 of 50 held-out games (mean 7.36, SD 1.54; two wins). tft_rl's own `evaluate_scripted_parallel` gives the same 8th on seeds 1000 to 1003. So the cause is the policy against these opponents in this engine, not the adapter or `run.py`.
- **Why it matters:** arm S is the floor that the agents are compared to (A - S). A floor that is nearly always 8th has little spread, so A - S mostly measures how often the agents avoid 8th.
- **Ask:** is this expected from tft_rl? If a stronger scripted baseline exists (another `EconStrategy`, or the seat's improvement flags in item 11), Dev 2 can add it as arm S2 before the freeze.

### 11. tft_rl's scripted flags crash in the engine (info)

- `evaluate_scripted_parallel(..., buy_synergy=True, match_items=True, corner_carry=True, sell_bench=True)` on seeds 1000 to 1003 failed with `ValueError: native artifact occurrence inventory is not a bijection`. With the flags off, the same seeds play to the end.
- Not used by any arm, so nothing is blocked. Worth knowing if item 10 leads to a stronger baseline.

### 12. Two hooks in tft_rl's copied code (info)

- `rl/env.py`: `TFTEnv.before_combat`, an optional callback run just before the combat phase. The adapter uses it to start a stage's plan request as the previous fight begins (D-67).
- `rl/opponents.py`: `GreedyPolicy._field_board()`, a method wrapping the old `_fill_board` call, so `scripts/evaluate_meta_comps.py` can field a lineup's units first (D-68). Default behaviour is unchanged.
- Re-copying `rl/` from tft_rl would drop both; reapply them, or upstream them.

### 13. Action masks for external seats (info)

`TFTEnv(info_mask=False)` lets SysTFT skip the unused action mask in step and reset info. The default still provides the mask for RL callers. The action executor also reuses the player fingerprint across the read-only candidate previews of a single mask. Applying a transition still checks its fingerprint against the live player. Preserve both changes when updating the simulator copy.

### 14. Five augments' damage amp rescaled (ask)

- **Dev 1's data:** `data/augments.json` gave five augments `damage_amp` as a whole-number percentage. Combat multiplies damage by `1 + damage_amp`, and `board_bonuses` gives it to every fielded unit, so a seat that picked one dealt 8 to 36 times its damage (BUGS.md #24).
- **What Dev 2 did:** rescaled the five to fractions, matching the `DA_` versions of the same augments: Ascension (`TFT9_Augment_Commander_Ascension`) 35 to 0.35, Final Ascension and Partial Ascension (`TFT9_Augment_Commander_*`) 20 to 0.2, Charge Transfer I (`TFT_Augment_ChargeTransfer1`) 7 to 0.07, and Charge Transfer II 10 to 0.1. `tests/test_augment_text.py` fails if any augment gives a percentage stat of 1 or more.
- **Ask:** fix the scaling where `augments.json` is generated, so a re-fetch doesn't bring the whole numbers back. Seven augments also give a flat `health` of under 5 (Glass Cannon I and II, Find Your Center, Late Game Scaling, Quality Over Quantity, Upward Mobility, Care Package), which looks like a Riot multiplier or per-stack value read as HP. Those are left as they are, because they do almost nothing.

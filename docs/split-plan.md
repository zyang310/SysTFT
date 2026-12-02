# Work split

This plan splits the harness build between two developers, **Dev 1** and **Dev 2**, so both can work at the same time on separate branches. It covers steps 1 to 7 of the build order in the [architecture draft](https://claude.ai/artifact/PJNGwf5fPJgeiBrDjH16Np). File paths follow the layout in the README's [Project structure](https://github.com/zyang310/SysTFT/blob/main/README.md#project-structure).

**Already done:** the Set 18 simulator, the round timer (`engine/clock.py`), `TFTEnv.legal_actions()` and `TFTEnv.step_batch()`.

**Harness foundation:** Phase 1 includes the TFT adapter and mock, ledger, MCP tools, background planner and round loop, tracing and results, model clients with offline replay, generated Set 18 references, arms A/B/C and scripted arm S, fixed seeds, and the run and analysis scripts.

## Ownership at a glance

| | Dev 1: environment and harness core | Dev 2: agents and evaluation |
|---|---|---|
| Files | `systft/env/`, `systft/ledger.py`, `systft/triggers.py`, `systft/tools.py`, `systft/runner.py` | `systft/agents.py`, `systft/tracing.py`, `prompts/`, `configs/`, `seeds/`, `scripts/` |
| Phase 1 branches | `env/adapter`, `harness/ledger`, `harness/tools`, `harness/round-loop` | `agents/model-client`, `agents/prompts`, `eval/tracing`, `eval/runner-baseline` |
| Phase 2 | Multi-seat lobby (engine work), replay export | Experiment runs for arms A, B and C, statistics |
| Both | Step 0 interfaces, arm A integration, writeup and slides | |

Each developer works only in their own files, so the two branches shouldn't conflict when merged. Changes to the shared types from Step 0 go in their own small PR, and the other developer reviews it.

## Step 0: shared interfaces (one branch, both developers)

**Branch:** `harness/contracts`. Dev 1 writes it and Dev 2 reviews it. Merge it before any Phase 1 branch.

This branch writes down every interface the two developers share, as stub files, so each of them can build against a fake version of the other's half. Each owner fills in their stub later.

**Files**

- `pyproject.toml`: add `systft*` to the package list. Add the `openai` and `mcp` dependencies, at current pinned versions checked against Python 3.12. (Originally `anthropic`; switched to `openai==3.50.0`, plus `httpx2`, on 2026-11-27 because Sol is OpenAI's GPT Sol.)
- `systft/env/base.py`: the environment interface.

  ```python
  class Environment(Protocol):
      def reset(self, seed: int) -> GameState: ...
      def state(self) -> GameState: ...              # newest state, incl. seconds_left
      def legal_actions(self) -> list[LegalAction]:   # (index, label)
      def act(self, indices: list[int]) -> ActResult: ...
      def offers(self) -> Offer | None: ...           # pending augment or carousel choice
      def close_round(self) -> ActResult: ...         # sends the one action that ends an expired round
      @property
      def done(self) -> bool: ...

  @dataclass(frozen=True)
  class ActResult:
      applied: int; dropped: list[int]; illegal: bool; late: bool
      phase_ended: bool; game_over: bool; placement: int | None
  ```

  `GameState` is a plain JSON-ready `dict`. Its fields are listed under `env/adapter` below. An `Offer` has a `kind` of `augment` or `carousel` and a list of `choices`. Each choice carries the action `index` accepted by `act()`, a `name` and a `description`. State includes the same offer as a nested dict under `pending_offer`.
- `systft/ledger.py`: the `Plan` type.

  ```python
  @dataclass(frozen=True)
  class Plan:                      # mirrors rl/opponents.py EconStrategy
      version: int; based_on_round: str
      level_targets: dict[str, int]       # "3-2" -> 6
      roll_floors: dict[str, int]         # "4-1" -> 10
      target_units: list[str]; carry: str | None
      item_priorities: list[str]
      replan_if: list[str]                # plain-language conditions
      notes: str = ""
  ```
- `systft/agents.py`: the agent roles.

  ```python
  @dataclass(frozen=True)
  class StepDecision:              # what the executor returns for one step
      actions: list[int]; replan: str | None = None

  class Planner(Protocol):         # Sol, or Jev in arm C
      def pick(self, offer: Offer, state: GameState, ledger_text: str) -> int: ...
      def plan(self, state: GameState, ledger_text: str) -> Plan: ...

  class Executor(Protocol):        # Jev, or Sol in arm B
      def step(self, state: GameState, legal: list[LegalAction], ledger_text: str) -> StepDecision: ...
      def round_line(self, state: GameState) -> str: ...
  ```

  It also has `ScriptedPlanner` and `ScriptedExecutor`, which return fixed answers. Dev 1 tests the round loop with them.
- `systft/tracing.py`: the trace event type.

  ```python
  @dataclass(frozen=True)
  class TraceEvent:
      game_id: str; round: str; kind: str   # "model_call" | "action" | "plan" | "pick" | "trigger" | "timeout"
      agent: str | None; t_wall: float; seconds_left: float | None
      payload: dict                          # tokens_in/out/cached, latency_s, model, actions, ...
  ```
- `systft/env/mock.py`: a stub mock environment, three rounds long, with one augment round. It returns fixed states and accepts any legal index. Dev 1 finishes it in `env/adapter`, but the stub is enough for Dev 2 to start.
- An arm config format, with `configs/arm_a.toml` as the example: each role's model and prompt, which seats are agents, the clock mode, and the `SimulatedClock` costs.

**Step 0 decisions**

1. **Positioning.** The adapter will offer `AUTO_PLACE` using tft_rl's `_fill_board` and `_preferred_hex` logic. Jev will also see the raw `PLACE` actions. The draft notes that tft_rl's positioning search was worth about 0.23 placement on Set 17, and that models handle hex coordinates poorly.
2. **Arm S strategy.** Use tft_rl's `STANDARD` `EconStrategy` in the agent seat.
3. **`SimulatedClock` costs.** The arm config charges 0.5 seconds per action by default and 0 seconds for `END_PLANNING`. This gives the engine room to reach its 50-action cap within a 30-second round.

Already settled in the README: on augment and carousel rounds, Sol picks first and replans after, because a pick still pending when time runs out takes the first option.

**Done when:** the types import, the mock environment and scripted agents pass a single smoke test, and `ruff` is clean.

## Phase 1: Dev 1

### `env/adapter`

`systft/env/tft.py`: `TftEnvironment(Environment)`, which wraps `TFTEnv(clock=...)`. This is the only module in `systft/` that imports `engine/` or `rl/`.

- **`state()`** returns a compact JSON-ready dict with these fields:
  - Round and timing: `round`, `seconds_left`, `actions_left`
  - Player: `hp`, `gold`, `level`, `xp`, `xp_to_next_level`, `streak`
  - Units: `shop` (name, cost, traits), `bench` and `board` (name, star level, items, hex), `item_bag`, `active_traits` (count and breakpoint)
  - Opponents: a summary of each (hp, level, top traits)
  - `pending_offer`

  It reads `PlayerState` directly, not the RL observation vector.
- **`legal_actions()`** passes through `TFTEnv.legal_actions()` and adds `AUTO_PLACE`. Give readable labels to the actions that still use the engine's operand form (Alpha, Emerald, anvils, Sprykin, artifacts, chests, Elderwood), at least for chests and Elderwood, which the draft names.
- **`act()`** maps `step_batch` info onto `ActResult`.
- **`close_round()`**: the timer is checked only when an action arrives. After the deadline, this sends one `END_PLANNING`, which is dropped as late and ends the round.
- **`offers()`** detects a planning phase where `PICK_AUGMENT` or `PICK_OFFERING` is legal, and returns the choices with names and descriptions.
- **Clock modes**, set by the arm config:
  - `wall`: `WallClock`
  - `wall-paused`: `WallClock` paused during model calls; this is the untimed control
  - `sim`: `SimulatedClock`, for tests
- **Finish `systft/env/mock.py`:** a seeded mock with a shop, gold and an augment round, enough to test the round loop without the engine.

**Tests:**
- `state()` round-trips through `json.dumps`.
- An index from `legal_actions()` passes through `act()`.
- A late action reports `late=True`.
- `close_round()` after the deadline ends the round.
- A seeded game run with `END_PLANNING` every round reaches a placement.

### `harness/ledger`

`systft/ledger.py`: `Ledger`.

- Fields:
  - `plans`: append-only, each entry with a version and the round it was based on
  - `journal`: Sol's reasons for each plan
  - `rounds`: one line per round, written by the executor
  - `replan`: a reason, or `None`
- **`render()`** returns text with a stable prefix, so prompt caching hits:
  1. Header and cheat-sheet slot, which never change
  2. Current plan
  3. Round log
  4. Flag
- **`save(path)`** writes `runs/<arm>/<seed>/ledger.md`. Together with the seed and the trace, this file is the replay log.
- Writes are thread-safe, because Sol writes while Jev reads.

**Tests:**
- Plan versions increase.
- A late plan (one based on an older round) is marked as late.
- `render()` keeps its prefix the same across appends.
- A 35-round ledger renders in under about 4,000 tokens, estimated as characters divided by 4.

### `harness/tools`

`systft/tools.py`: an MCP server built on the `mcp` SDK that exposes the environment and the ledger as tools.

| Tool | Sol | Jev |
|---|---|---|
| `get_state` | yes | yes |
| `legal_actions` | | yes |
| `act` (one action or a batch) | | yes |
| `pick_augment` / `pick_offering` | yes | |
| `read_ledger` | yes | yes |
| `write_plan` | yes | |
| `flag_replan(reason)` | | yes |
| `append_round(line)` | | yes |

- Each agent connects with its own role, which sets the tool list it sees. For arms B and C, the role follows the job (planner or executor), not the model.
- An `act` call with an index not in the current legal list is refused and counted as a denied action.
- `write_plan` checks the input against the `Plan` schema.

**Tests:**
- The executor role can't see `write_plan`, and the planner role can't see `act`.
- An illegal index is denied and logged.

### `harness/round-loop`

**Trigger rule** (`systft/triggers.py`): a round triggers Sol if it is

- in `config.augments.rounds` (2-1, 3-2, 4-2),
- in `config.realm.rounds` except 1-1 (2-4, 3-4, 4-4 and later x-4),
- the first round of a stage, or
- the current round as soon as the executor raises the replan flag, if the planner is idle.

Read these from `data/config.json`, never hard-code them.

**Game loop** (`systft/runner.py`): `run_game(env, planner, executor, ledger, tracer, seed) -> GameResult` plays one game.

- **Each round:**
  1. If an offer is pending, call `planner.pick` first and send the pick, before anything else. A pick still pending at the deadline takes the first option.
  2. If the round triggers, start `planner.plan` in a background thread.
  3. Loop: call `executor.step` with the newest state, the legal actions and the rendered ledger, then `env.act`. Stop when the phase ends or the game is over. As soon as Sol's new plan lands, the next step uses it.
  4. If the deadline passes while both agents are still thinking, call `env.close_round()`.
  5. Handle any executor replan request in the current planning phase. After the fight, append the template round line to the ledger.
- Cap executor steps at the engine's 50-action budget. Handle a planner that is still thinking when the next trigger fires: don't start a second call; record the trigger as skipped.
- Emit a `TraceEvent` for every pick, trigger, plan, step and timeout.

Looping over seeds and arms is Dev 2's `scripts/run.py`. This module plays exactly one game.

**Tests**, using the scripted agents and the mock environment:
- Triggers fire on the right rounds.
- On an augment round, the pick happens before the plan call starts.
- A slow scripted planner doesn't block steps.
- A plan written mid-round is used on the next step.
- An expired round with no pending action is closed.
- A full mock game ends with a result.

## Phase 1: Dev 2

### `agents/model-client`

In `systft/agents.py`: `ModelClient.call(system, messages, tools=None) -> ModelReply`, with the text, the tool calls and usage (input, output and cached tokens, latency). If the file grows too large, split the client out into `systft/models.py`.

- Calls OpenAI's API for Sol (and TypeSafe's for Jev), with the model ID set in the arm config and never hard-coded. Sol and Jev are roles; the model behind each role is config.
- Uses prompt caching on the system prompt, the cheat sheet and the ledger prefix.
- Timeouts and retries with backoff; rate-limit errors are logged as trace events.
- **Record and replay mode:** stores replies keyed by a hash of the request, so tests and CI run with no API calls.

**Tests:**
- Replay returns the stored reply.
- Usage fields are filled in.
- A timeout gives a typed error, not a hang.

### `agents/prompts`

`systft/agents.py`: one agent loop, configured for Sol or Jev, that implements `Planner` and `Executor`.

- **Cheat sheet:** `scripts/build_cheat_sheet.py` writes `prompts/cheat_sheet.md` from `data/`, with:
  - Champion cost and traits
  - Trait breakpoints
  - Item recipes
  - Augment names by tier
  - Shop odds by level
  - The Set 18 mechanics the agent can act on (Lucky Chests, Elderwood)

  It is generated, never hand-written, so it can't drift from the engine. It must also mark the traits that don't pass the engine's checks yet (28 of 35 traits pass the pinned migration check). Keep the earlier partial Elder Dragon audit and the later base-ability pass distinct.
- **Sol prompt** (`prompts/sol.md`): game state plus ledger in; a `Plan` out, as a tool call or strict JSON. Also picks augments and carousel units from the offer, quickly, since the pick comes before the plan.
- **Jev prompt** (`prompts/jev.md`): state, numbered legal actions and current plan in; `StepDecision` out, meaning a list of action indices and an optional replan reason. Also writes the one-line round report.
- **Parsing:**
  - Check that every index is in the current legal list.
  - Retry once with the error.
  - After that, fall back to `END_PLANNING` for Jev, or to the previous plan for Sol, and count the fallback.
- **Arm configs:** `configs/arm_a.toml`, `configs/arm_b.toml` and `configs/arm_c.toml`.

  | Arm | Planner | Executor |
  |---|---|---|
  | A | Sol | Jev |
  | B | Sol | Sol |
  | C | Jev | Jev |

  Each arm changes one model and nothing else. The prompts are the same for each role across arms.

**Tests** (recorded replies only):
- A well-formed reply parses.
- A bad index triggers a retry, then the fallback.
- The cheat sheet includes every champion in `data/champions.json`.

### `eval/tracing`

`systft/tracing.py`: `Tracer`.

- Writes `TraceEvent`s to `runs/<arm>/<seed>/trace.jsonl`, and the final result to `result.json` in the same folder. Failed games are written too.
- Thread-safe, since Sol's background calls also write.
- Summarises one game:
  - Tokens and cost by agent
  - Model calls
  - Steps per round
  - Timer cutoffs
  - Picks defaulted at the deadline
  - Denied actions
  - Plan versions
  - Late plans
  - Planner calls skipped

**Tests:** a summary computed from a hand-written trace matches the expected counts.

### `eval/runner-baseline`

**`scripts/run.py`**: runs one arm over a list of seeds.

```bash
python scripts/run.py configs/arm_s.toml seeds/dev.txt --games 50 --workers 4
```

- Arguments:
  - The arm config file
  - The seed list
  - `--games`
  - `--workers`: number of parallel games, kept under the API rate limits
- Seed lists: `seeds/dev.txt` and `seeds/heldout.txt`.
  - Commit the held-out list now, before any prompt work.
  - Never tune on it.
- **Arm S** (`configs/arm_s.toml`): the Step 0 scripted strategy plays the agent seat, with no model calls.
  - Start these runs as soon as the runner works. They are the baseline the brief says to run first.

**`scripts/analyze.py`**: the results report. It writes summary tables into `docs/`, since `runs/` is gitignored. Per arm:

- Placement: mean and 95% interval
- Top-4 rate
- Win rate
- Tokens and cost per game
- Steps per round
- Timer cutoffs
- Denied actions
- Plan versions

Between arms, it reports effect sizes, the difference in mean placement with a confidence interval. Reuse the placement helpers in `rl/evaluate.py` where they fit.

**Tests:**
- Arm S plays two seeded games under `sim` and both reach a placement.
- The report runs on those two games.

## Merge order

1. `harness/contracts` (both)
2. In any order, as each one is ready: `env/adapter`, `harness/ledger`, `agents/model-client`, `eval/tracing`
3. `harness/tools`, `agents/prompts`, `eval/runner-baseline`
4. `harness/round-loop`

Arm S can run once step 3 is merged, without waiting for the round loop.

Each PR is ready to merge when:
- `pytest -m 'not slow'` passes.
- `ruff check .` is clean.
- No test calls a live model; tests use replay mode.
- The other developer has reviewed it.

## Phase 2

### Both: `harness/arm-a`

Connect the pieces for arm A:

- `scripts/run.py configs/arm_a.toml` calls `run_game` with the real environment, the real agents and the real tracer.
- Play one full game under `wall-paused`, then one under `wall`.
- Fix what breaks.

The Phase 2 work below can't start until this branch is merged.

### Dev 1

- **`env/multi-seat`**: up to 8 agent seats in one game. This is engine work.
  - The env times one agent seat, and the match plans the other seats one after another, instantly.
  - Timed lobbies with several agents need the match to let seats plan at the same time, each with its own clock.
  - Start with 2 seats, then 8. A full lobby costs about 8 times the tokens of a one-seat game, so budget for it before running.
- **Replay export**: turns a game's `ledger.md` and `trace.jsonl` into a round-by-round text replay with the arm hidden, for the blinded human ratings.

### Dev 2

- **Dev-seed tuning:** prompt and parsing fixes on dev seeds only, then freeze the prompts.
- **Held-out runs:** about 50 games for each of arms S, A, B and C, under `wall`, plus `wall-paused` runs for the untimed control.
  - At about 15 to 20 minutes per game, this needs parallel workers.
  - Record latency on every call.
- **Final report:** effect sizes and intervals.

### Writeup and talk

| Part | Owner |
|---|---|
| System and environment sections of `docs/index.md` | Dev 1 |
| Experiments and results sections of `docs/index.md` | Dev 2 |
| Introduction, related work (Wei et al. 2026, Saha et al. 2024), discussion | Shared |
| Slides in `docs/slides/` | Shared |

## Risks to watch

- **Engine gaps:** Seven of the 35 Set 18 traits miss the pinned migration check. Elder Dragon was partial in the earlier audit, and its base ability passes the check at `df605d041a7af881839cbeabac1beedb4433c444`. Level 11, summons and native PvE still have coverage gaps.
- **Frozen simulator copy:** `engine/`, `rl/` and `data/` stay at tft_rl `df605d041a7af881839cbeabac1beedb4433c444` until someone copies them again. Don't copy them again mid-experiment.
- **Run time:** held-out runs are long. Start arm S early, and measure how long one arm A game takes before scheduling the rest.
- **Same seed, different games:** two runs on the same seed diverge after their first different action. Plan around a sample size of about 50 games per arm.

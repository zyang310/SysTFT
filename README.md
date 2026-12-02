# SysTFT
Multi-Agent System that plays TFT

**Writeup:** [zyang310.github.io/SysTFT](https://zyang310.github.io/SysTFT/) (source: [docs/index.md](docs/index.md); figures: `python scripts/build_figures.py`)

**Slides:** [zyang310.github.io/SysTFT/slides.html](https://zyang310.github.io/SysTFT/slides.html) (source and controls: [presentation/](presentation/README.md))

## Overview

SysTFT is a multi-agent harness in which two models share one seat of Teamfight Tactics (TFT):

- **Jev**, a fast model, is the **executor**. It plays every step of every round: buying, selling, rerolling, leveling and placing units.
- **Sol**, a reasoning model, is the **planner**. It runs only at key moments and sets the game plan, such as fast 8 or slow roll at level 6, and which composition to play.

The two coordinate through one shared **ledger**. The game runs in a copy of the [tft_rl](https://github.com/calebyhan/tft_rl) simulator with its Set 18 data, which plugs into the harness through an adapter. The harness doesn't depend on TFT, so another environment can use the same interface.

**Research question:** under a round timer, does a fast executor paired with a reasoning planner place better, using fewer tokens, than either model filling both roles?

The idea comes from the fast and slow planning split in Wei et al. (2026), *A Survey of Agentic Reasoning for Large Language Models*, and the study it cites, Saha et al. (2024), *System-1.x*.

```mermaid
flowchart LR
    Sim["Simulator (TFTEnv)<br/>state and seconds_left"]
    Jev["Jev (executor)<br/>every step"]
    Sol["Sol (planner)<br/>at triggers"]
    Ledger[("Ledger<br/>plan, round log, replan flag")]
    Sim -- "state" --> Jev
    Jev -- "actions" --> Sim
    Sim -- "augment and carousel offers" --> Sol
    Sol -- "picks" --> Sim
    Sol -- "writes plan" --> Ledger
    Ledger -- "plan" --> Jev
    Jev -- "round line, replan flag" --> Ledger
    Ledger -- "round log" --> Sol
```

### Parts of the harness

| Part | What it does |
|---|---|
| Agents | Sol and Jev, each with its own model, prompt and tools |
| Ledger | The only channel between the agents: Sol's plan, a decision journal, one line per round, and a replan flag |
| MCP tool server | Exposes the environment as tools and gives each agent its own tool list |
| Tracing | Records every model call and action, with tokens and time |
| Experiment runner | Chooses the experiment arm, the seeds, and which seats are agents |
| Adapter | Connects the harness to an environment: tft_rl first, and a mock for tests |

The simulator owns the game rules, the round timer, which actions are legal, the random seed, and the scripted strategies that fill seats without an agent.

### Rounds and steps

- A **round** is one planning phase on the game clock, then one fight. Rounds are labelled stage-round, so 3-2 is stage 3, round 2.
- A **step** is one Jev call: read the newest state and the ledger, then send one action or a short batch. A round usually has several steps.

### How a round runs

1. The harness requests a background plan at the opening, at stage changes, and when Jev flags a reason to replan. In single-seat games it can start a stage request during the preceding fight. Sol handles augment and carousel offers separately.
2. Jev takes a step using the newest state, including the time left.
3. Jev repeats until it ends planning or time runs out. If Sol writes a new plan in the meantime, the next step uses it.
4. The fight plays. Jev adds a line for the round to the ledger and raises the replan flag if the plan calls for it.

### Evaluation

| Arm | Planner | Executor | Question |
|---|---|---|---|
| S | Scripted strategy | Scripted strategy | Baseline |
| A | Sol | Jev | The proposed setup |
| B | Sol | Sol | Does the fast executor help? |
| C | Jev | Jev | Does the reasoning planner help? |

Every arm plays the same held-out seeds, about 50 games each, and we record placement, top-4 rate, tokens and time. Testing starts with one agent seat against seven scripted ones; the goal is up to eight agent seats in one game. That needs engine work first: the env times one agent seat, and the match plans the other seats one after another.

Everything runs in the simulator. Nothing sends input to a live TFT client, which would break Riot's terms of service.

## Status

The simulator and round timer are in place. The harness has shared interfaces, a three-round mock game, scripted agents and an example arm config.

## Playing a game

One command plays games and reads them back. Run `uv sync --extra dev` once first (see [Setup](#setup)); `uv run` then uses the project's environment, so there's nothing to activate.

```bash
uv run systft play s 149905           # scripted baseline: free, about 1.5 minutes
uv run systft play a 149905           # Sol plans, Jev acts: about $0.40, 6 to 7 minutes
uv run systft play lobby_a 1000       # eight arm A seats in one match: about $2, 12 minutes
uv run systft play a 149905 --watch   # play and follow the game live in the browser

uv run systft view a 149905 --open    # browser replay: board, bench, shop, traits and augments on hover
uv run systft view lobby_a 1000 --open      # one page for the whole lobby, a button per seat
uv run systft view a 149905 --live --open   # follow a game being played in another terminal
uv run systft show a 149905           # round by round in the terminal
uv run systft list                    # every game played, with placement and cost
```

Less often: `--workers 2` plays several seeds at once, `show --rounds 3-1 3-2` limits the rounds shown, and `inspect` reports timing, cost and model latency.

| Arm | Config | What plays the seat |
|---|---|---|
| `s` | `configs/arm_s.toml` | the scripted STANDARD strategy, no model calls |
| `a` | `configs/arm_a.toml` | Sol plans, Jev acts; a round waits while a plan aimed at it is being written (D-72) |
| `b`, `c` | `configs/arm_b.toml`, `configs/arm_c.toml` | Sol in both roles; Jev in both roles |
| `lobby_s`, `lobby_a` | `configs/lobby_s.toml`, `configs/lobby_a.toml` | eight arm S or arm A seats in one match (D-75); see [Multi-seat lobby](#multi-seat-lobby) |

The knowledge-ablation study has a separate [arm A config](configs/arm_a_knowledge.toml) with the dev-tested carry checkpoint and component pass. Use it with `scripts/run.py` and a dev seed list. [Dev decisions and results](docs/dev2/decisions.md#d-76-show-sampling-uncertainty-in-the-simulator-comp-table)

- **Seeds:** any number works, and the same seed gives the same shops and opponents. Pass several separated by commas, or a seed file such as `seeds/dev.txt`. Held-out seeds are refused for agent arms without `--final`.
- **Output:** each game is saved in `runs/play/<arm>/arm_<x>/<seed>/` with `trace.jsonl` (every event), `ledger.md` (Sol's plans and a line per round) and `result.json` (placement and cost).
- **Replaying a seed:** a seed that already has a game is skipped. Add `--again` to play it anyway; the earlier game is kept as `<seed>.1`, `<seed>.2`, and so on.
- **Repeatability:** agent games vary from run to run even on one seed, because the models' answers vary. Arm S games don't.
- **Keys:** agent arms read `OPENAI_API_KEY`, `OPENAI_ENDPOINT` (the UNC gateway, not api.openai.com) and `TYPESAFE_API_KEY` from the environment or `.env`; copy `.env.example` to `.env` to start. Arm S needs none.
- **Arm S games:** the scripted seat records a board snapshot each round and a label for every action, like Jev's executor, so `show` and `view` work for it too. It has no plans or confidences. Arm S games played before this change have neither.

Without uv, `python3 -m systft ...` does the same, as long as `.venv` exists: it restarts itself with `.venv`'s Python. The longer forms still work, for seed files and folders outside `runs/play`: `scripts/run.py CONFIG... SEEDS --out DIR`, `scripts/show_game.py FOLDER`, `scripts/view_game.py FOLDER` and `scripts/inspect_game.py FOLDER`.

`view` writes `view.html` into the game's folder: one self-contained page, with no network access, that has a round slider (or ← and →), a toggle between the start of the round, the board after Jev's latest step (Now) and the board that fought, a card with each unit's traits (its count on the board and the breakpoints, lit when active) and items when you hover or tap it, the augments taken so far (hover for what each does), and Jev's and Sol's actions for the round. Add `#4-1/end` to the page's address to open a given round. For a lobby, switch seats with the seat buttons, the number keys or another seat's row under Lobby HP; `#4-1/end/3` opens seat 3 at round 4-1. Games from before D-53 list board units instead of placing them on hexes. Arm S games played before the scripted seat recorded boards can't be drawn. Arm S records a board only at the start and end of each round, so it has no Now.

**Live view.** `play --watch` serves the page on `127.0.0.1` while the game plays, and opens it in the browser. The page re-reads the trace every second, follows the newest round, and shows a badge with the round and the seconds left. Moving to another round stops following, and **Jump to live** resumes it. When the game ends, the badge shows the placement, and `view.html` is written for the replay. Only the first seed is watched. To watch from a second terminal, use `view ARM SEED --live`; it waits for the game's folder if the game hasn't started yet. A seed that already has a finished game isn't played again without `--again`, so `--watch` says so and doesn't open the page.

### Reproduce the knowledge ablation

The [held-out profiles](configs/knowledge_ablation) share the same model settings, task prompts and executor rules. Each sets `[agents] cheat_sheet_sections` for Sol. K-full uses the full improved sheet. The other profiles remove the content specified in the [study protocol](docs/dev2/decisions.md#d-82-freeze-the-planner-sheet-experiment-for-25-held-out-seeds). Run S2 and the five paid conditions on the first 25 held-out seeds. The original study interleaved all five paid conditions by seed in five-seed batches with ten workers.

```bash
uv run python scripts/run.py configs/arm_s2.toml seeds/heldout.txt \
  --games 25 --workers 2 --out runs/knowledge-reproduction
for first in 100000 100005 100010 100015 100020; do
  cohort=$(seq "$first" "$((first + 4))" | paste -sd , -)
  uv run python scripts/run.py configs/knowledge_ablation/k-full.toml \
    configs/knowledge_ablation/k-no-meta.toml configs/knowledge_ablation/k-sim-only.toml \
    configs/knowledge_ablation/k-no-primer.toml configs/knowledge_ablation/k-min.toml \
    "$cohort" --workers 10 --final --out runs/knowledge-reproduction
done
cp docs/results/knowledge-study.json runs/knowledge-reproduction/study.json
uv run python scripts/analyze_knowledge.py runs/knowledge-reproduction
```

The per-game results record placement, UTC start and end times, input and output tokens, cost, and the rendered sheet hash. The analysis reads the frozen study manifest and produces paired confidence intervals and per-condition results. [Analysis script](scripts/analyze_knowledge.py) · [Course write-up evidence](docs/dev2/log.md#2026-11-30--comp-590h-final-project-evidence)

## Round timer

The game is turn based unless `TFTEnv` gets a clock. A clock gives the agent's planning phase a time limit, set in `data/config.json` under `planning_timer`. The default is 30 seconds and is flagged unverified, because no Set 18 source gives the real figure.

| Clock | Time passes when | Reproducible | Use for |
|---|---|---|---|
| `WallClock()` | real seconds go by, so model latency counts | no | timed runs |
| `SimulatedClock(action_costs, default_cost)` | an action is taken, or the caller calls `advance(seconds)` | yes | untimed runs and tests |

```python
from engine.clock import SimulatedClock, WallClock
from rl.env import TFTEnv

env = TFTEnv(clock=WallClock())
obs, info = env.reset(seed=0)
info["seconds_left"]          # also env.seconds_left; None without a clock
```

`WallClock` also has `pause()` and `resume()`, so a run can stop the clock during model calls and count only the rest. That gives the untimed control arm on real time.

When time runs out, the round ends. An action sent after the deadline is dropped and reported as `info["late_action"] = True`. The one exception is a required native artifact choice, which still has to be made, just as when the action budget runs out. Only the agent's seat is timed; scripted seats act instantly.

The harness has to handle three things:

- **The timer is checked only when an action arrives.** If both agents are still thinking at the deadline, nothing happens until the next action, which is dropped as late and closes the round. So after the deadline the harness sends one action to end the round.
- **A pick still pending when time runs out takes the first option.** That applies to augments and carousel offerings. A background plan request can run during the pick.
- **`SimulatedClock` costs set the action budget.** At the default of 1 second per action and a 30-second round, a round allows about 30 actions, below the engine's cap of 50. Set per-action costs on purpose.

## Multi-seat lobby

`systft/env/multi.py` puts up to eight agent seats in one game, and `systft/runner.py: run_lobby` plays them. Scripted seats fill the rest.

Run eight copies of arm S with `uv run systft play lobby_s 149905`. Use `lobby_a` for eight arm-A seats on the standard wall clock. Each entry in the lobby TOML's `seats` list names an arm config. Two entries run two external seats and six scripted opponents.

The seed folder contains `lobby.json` with all external placements and one folder per seat. `view lobby_s 149905` (or the seed folder, or a `seat<N>` folder) draws the whole lobby on one page, opened on seat 0 (or seat N); switching seats keeps the round. `--live` and `play --watch` follow every seat. Model seats also save their own `ledger.md`. A failed match can be retried with the same command.

```python
from systft.env.multi import Lobby
from systft.runner import SeatAgents, run_lobby

lobby = Lobby([0, 4], clock_mode="sim")       # or Lobby.from_arm_config(config)
results = run_lobby(lobby, {0: SeatAgents(planner, executor, ledger, tracer), 4: ...}, seed)
results[4].placement
```

- **Clocks:** every agent seat has its own planning clock. All agent seats' planning phases open together, and the round's fight runs once the last of them ends planning, whether by `END_PLANNING`, the action cap or the timer.
- **Concurrency:** each seat plays `run_game` in its own thread against its own `SeatEnvironment`, so seats think at the same time. One lock serialises every read and action on the shared match, so actions land one batch at a time.
- **Planning order:** shops are rolled in seat order. Scripted seats before the last agent seat plan before the agents act, and the rest plan after them. With one agent seat, this is the single-seat order, so the game is the same.
- **Carousel:** the draft stays sequential in HP order. A seat waits for its turn, picks with an action, then waits until the draft is over and its shop is rolled. A seat whose phase has already closed when its turn comes takes the first legal offering.
- **Failures:** if one seat raises, `run_lobby` aborts the lobby so the other seats stop waiting, then raises the first error.
- **Cost:** a full eight-agent lobby costs about eight times the tokens of a one-seat game. Under `sim`, a scripted eight-seat game takes about an hour, mostly in the engine's per-action checks.

## Action interface

These are the env calls the tool server's `legal_actions` and `act` tools use.

- `env.legal_actions()` returns every legal action as `(index, label)`, for example `(3, "Buy Lux (2g) from shop slot 3")`. Labels name the units and items in the current state, so rebuild the list after every action. A few Set 18 mechanics (Alpha, Emerald, anvils, Sprykin, artifacts, chests, Elderwood) still use the engine's operand form, such as `SET_ALPHA(0, 4)`.
- `env.step_batch(actions)` applies an ordered batch and never lets it spill into the next round. It stops when planning ends (by `END_PLANNING`, the action budget or the timer), when the game ends, or after an illegal action. Pass `stop_on_illegal=False` to continue past illegal actions instead. `info["applied"]` and `info["dropped"]` report what ran.

## Simulator

`engine/`, `rl/` and `data/` are copied from tft_rl at commit `df605d041a7af881839cbeabac1beedb4433c444`. `data/` is tft_rl's `data/set18/`, with `config.json` copied in as a real file (in tft_rl it's a symlink to the shared config). These were left out: Set 17 data, the reference match archives, the live-game `bridge/`, research `scripts/`, training `runs/`, and the 545 MB of test fixtures.

`rl/policy.py` and `rl/scout_policy.py` are tft_rl's learned policies. They're the only modules that need torch, which installs with the `learned` extra.

## Setup

The project uses [uv](https://docs.astral.sh/uv/). `uv.lock` pins every package version, and `.python-version` pins Python 3.12, which uv installs if it's missing.

```bash
uv sync --extra dev                 # create .venv with the dev tools (add --extra learned for torch)
uv run pytest -m 'not slow'         # quick checks
uv run pytest                       # adds full-game checks, a few minutes
uv run ruff check .
```

After changing dependencies in `pyproject.toml`, run `uv lock` and commit `uv.lock`. Without uv, the old way still works:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m pytest -m 'not slow'
```

## Project structure

This layout includes the simulator, the shared harness interfaces and the planned production modules.

```
SysTFT/
├── README.md
├── pyproject.toml          # Python 3.12; torch only with the "learned" extra
├── uv.lock                 # pinned versions: uv sync
├── .python-version         # 3.12, for uv
├── engine/                 # simulator, copied from tft_rl at df605d041a7af881839cbeabac1beedb4433c444, plus clock.py
├── rl/                     # TFTEnv, actions, labels and scripted strategies
├── data/                   # tft_rl's Set 18 data; planning_timer is in config.json
├── systft/                 # the harness
│   ├── agents.py           # one agent loop, configured for Sol or Jev
│   ├── ledger.py           # plan, decision journal, round log, replan flag
│   ├── triggers.py         # the rule for when Sol runs
│   ├── tools.py            # MCP tool server and each agent's tool list
│   ├── tracing.py          # logs every model call and action
│   ├── models.py           # model clients with record and replay
│   ├── runner.py           # plays one game: picks, plans and steps
│   ├── cli.py              # uv run systft: play, show, inspect, list
│   └── env/
│       ├── base.py         # the interface every environment implements
│       ├── tft.py          # adapter around TFTEnv and its clock
│       ├── multi.py        # several agent seats in one game, each with its own clock
│       └── mock.py         # fake environment for tests
├── prompts/
│   ├── planner.md          # the planner's task, for Sol or Jev
│   ├── executor.md         # the executor's task, for Sol or Jev
│   ├── plan_menus.toml
│   ├── meta_comps.toml     # frozen live-meta snapshot for Sol
│   ├── cheat_sheet_sol.md  # generated from data/
│   └── cheat_sheet_jev.json  # generated from data/
├── configs/                # one file per experiment arm
│   ├── arm_s.toml          # scripted baseline
│   ├── arm_a.toml          # Sol plans, Jev acts
│   ├── arm_b.toml          # Sol in both roles
│   └── arm_c.toml          # Jev in both roles
├── seeds/
│   ├── dev.txt             # for prompt work
│   └── heldout.txt         # final runs only
├── scripts/
│   ├── run.py              # run an arm: config file plus seed list
│   ├── show_game.py        # one game round by round
│   ├── view_game.py        # one game in the browser: a replay (view.html) or live
│   ├── inspect_game.py     # one game's timing, cost and round endings
│   ├── build_cheat_sheet.py
│   └── analyze.py          # placement, tokens, time and effect size per arm
├── tests/                  # simulator tests now; harness tests use the mock
├── runs/                   # one folder per game: trace, ledger, result (gitignored)
└── docs/                   # design notes; also the GitHub Pages site
    ├── original-approach.md
    ├── index.md            # the final writeup
    └── slides/             # the talk
```

- **The simulator and the harness stay apart.** `engine/`, `rl/` and `data/` are the simulator, and only `systft/env/tft.py` and `systft/env/multi.py` import them. To pick up tft_rl fixes, copy those folders again and update the commit noted above.
- **Arms are config, not code.** An arm file sets each role's model and prompt, which seats are agents, and the clock. A new arm is a new file.
- **Every run is kept.** Each game writes `runs/<arm>/<seed>/` with `trace.jsonl`, `ledger.md` and `result.json`, failed games included. `runs/` is gitignored because traces get large, so `scripts/analyze.py` writes its summary tables into `docs/`, which is committed.
- **Held-out seeds are fixed first.** `seeds/heldout.txt` is written before any prompt tuning and used only for final runs.
- **Prompts are not frozen right now.** D-64 froze them as tagged `prompts-frozen-v3` (`prompts_sha` `fd486bc6…`), but the D-74 merge changed `prompts/`. Freeze again, recorded in `docs/dev2/decisions.md`, after the 20-seed check on the merged `main`. Every `result.json` records its `prompts_sha`, and `scripts/analyze.py --frozen-prompts-sha` flags games that don't match a freeze.

## Docs

- [Original approach and trade-offs](docs/original-approach.md): the first design, what changed and why, and the trade-offs of the current design.
- [Work split](docs/split-plan.md): how the build is divided between two developers, branch by branch.

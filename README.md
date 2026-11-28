# SysTFT
Multi-Agent System that plays TFT

## Overview

SysTFT is a multi-agent harness in which two models share one seat of Teamfight Tactics (TFT):

- **Jev**, a fast decision model, is the **executor**. It plays every step of every round: buying, selling, rerolling, leveling and placing units.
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

1. Planning starts. On a trigger round, the harness calls Sol, which works in the background. Trigger rounds are augment rounds (2-1, 3-2, 4-2), carousel rounds (2-4 and every later x-4), stage starts, and the current round when Jev raises the replan flag. The augment and carousel rounds come from the engine's config. On an augment round, Sol makes the pick before it replans.
2. Jev takes a step using the newest state, including the time left.
3. Jev repeats until it ends planning or time runs out. If Sol writes a new plan in the meantime, the next step uses it.
4. The fight plays. The executor adds a template round line to the ledger.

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

Phase 1 includes the simulator adapter, the round loop and trace, model-backed
agents with offline replay, and the scripted Arm S baseline. Run two dev
games and generate a local report.

```bash
source .venv/bin/activate
python scripts/run.py configs/arm_s.toml seeds/dev.txt --games 2 --workers 2
python scripts/analyze.py runs/arm_s --out docs/results/local-dev
```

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
- **A pick still pending when time runs out takes the first option.** That applies to augments and carousel offerings, so on augment rounds Sol picks first and replans after.
- **`SimulatedClock` costs set the action budget.** At the default of 1 second per action and a 30-second round, a round allows about 30 actions, below the engine's cap of 50. Set per-action costs on purpose.

## Action interface

These are the env calls the tool server's `legal_actions` and `act` tools use.

- `env.legal_actions()` returns every legal action as `(index, label)`, for example `(3, "Buy Lux (2g) from shop slot 3")`. Labels name the units and items in the current state, so rebuild the list after every action. A few Set 18 mechanics (Alpha, Emerald, anvils, Sprykin, artifacts, chests, Elderwood) still use the engine's operand form, such as `SET_ALPHA(0, 4)`.
- `env.step_batch(actions)` applies an ordered batch and never lets it spill into the next round. It stops when planning ends (by `END_PLANNING`, the action budget or the timer), when the game ends, or after an illegal action. Pass `stop_on_illegal=False` to continue past illegal actions instead. `info["applied"]` and `info["dropped"]` report what ran.

## Simulator

`engine/`, `rl/` and `data/` are copied from tft_rl at commit `bf0ddd3`. `data/` is tft_rl's `data/set18/`, with `config.json` copied in as a real file (in tft_rl it's a symlink to the shared config). These were left out: Set 17 data, the reference match archives, the live-game `bridge/`, research `scripts/`, training `runs/`, and the 545 MB of test fixtures.

`rl/policy.py` and `rl/scout_policy.py` are tft_rl's learned policies. They're the only modules that need torch, which installs with the `learned` extra.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m pytest -m 'not slow'   # quick checks
.venv/bin/python -m pytest                 # adds a full 8-seat game, about 1 minute
.venv/bin/ruff check .
```

## Project structure

The harness and simulator are organized as follows.

```
SysTFT/
├── README.md
├── pyproject.toml          # Python 3.12; torch only with the "learned" extra
├── engine/                 # simulator, copied from tft_rl at bf0ddd3, plus clock.py
├── rl/                     # TFTEnv, actions, labels and scripted strategies
├── data/                   # tft_rl's Set 18 data; planning_timer is in config.json
├── systft/                 # the harness
│   ├── agents.py           # one agent loop, configured for Sol or Jev
│   ├── ledger.py           # plan, decision journal, round log, replan flag
│   ├── triggers.py         # the rule for when Sol runs
│   ├── tools.py            # MCP tool server and each agent's tool list
│   ├── tracing.py          # logs every model call and action
│   ├── runner.py           # plays one game
│   └── env/
│       ├── base.py         # the interface every environment implements
│       ├── tft.py          # adapter around TFTEnv and its clock
│       └── mock.py         # fake environment for tests
├── prompts/
│   ├── sol.md
│   ├── jev.md
│   └── cheat_sheet.md      # generated from data/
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
│   ├── build_cheat_sheet.py
│   └── analyze.py          # placement, tokens, time and effect size per arm
├── tests/                  # simulator, harness, replay and baseline tests
├── runs/                   # one folder per game: trace, ledger, result (gitignored)
└── docs/                   # design notes; also the GitHub Pages site
    ├── original-approach.md
    ├── index.md            # the final writeup
    └── slides/             # the talk
```

- **The simulator and the harness stay apart.** `engine/`, `rl/` and `data/` are the simulator, and only `systft/env/tft.py` imports them. To pick up tft_rl fixes, copy those folders again and update the commit noted above.
- **Arms are config, not code.** An arm file sets each role's model and prompt, which seats are agents, and the clock. A new arm is a new file.
- **Every run is kept.** Each game writes `runs/<arm>/<seed>/` with `trace.jsonl`, `ledger.md` and `result.json`, failed games included. `runs/` is gitignored because traces get large, so `scripts/analyze.py` writes its summary tables into `docs/`, which is committed.
- **Held-out seeds are fixed first.** `seeds/heldout.txt` is written before any prompt tuning and used only for final runs.

## Docs

- [Original approach and trade-offs](docs/original-approach.md): the first design, what changed and why, and the trade-offs of the current design.
- [Work split](docs/split-plan.md): how the build is divided between two developers, branch by branch.

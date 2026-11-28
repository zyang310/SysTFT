# SysTFT
Multi-Agent System that plays TFT

## Overview

SysTFT is a multi-agent harness in which two models share one seat of Teamfight Tactics (TFT):

- **Jev**, a fast model, is the **executor**. It plays every step of every round: buying, selling, rerolling, leveling and placing units.
- **Sol**, a reasoning model, is the **planner**. It runs only at key moments and sets the game plan, such as fast 8 or slow roll at level 6, and which composition to play.

The two coordinate through one shared **ledger**. The game runs in the [tft_rl](https://github.com/calebyhan/tft_rl) simulator, which plugs into the harness through an adapter. The harness doesn't depend on TFT, so another environment can use the same interface.

**Research question:** under a round timer, does a fast executor paired with a reasoning planner place better, using fewer tokens, than either model filling both roles?

The idea comes from the fast and slow planning split in Wei et al. (2026), *A Survey of Agentic Reasoning for Large Language Models*, and the study it cites, Saha et al. (2024), *System-1.x*.

```mermaid
flowchart LR
    Sim["tft_rl simulator<br/>state with time left, every second"]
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

1. Planning starts. On a trigger round, the harness calls Sol, which works in the background. Trigger rounds are augment rounds (2-1, 3-2, 4-2), carousel rounds (2-4 and every later x-4), stage starts, and any round after Jev raises the replan flag. The augment and carousel rounds come from the engine's config.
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

Every arm plays the same held-out seeds, about 50 games each, and we record placement, top-4 rate, tokens and time. Testing starts with one agent seat against seven scripted ones; the goal is up to eight agent seats in one game.

Everything runs in the simulator. Nothing sends input to a live TFT client, which would break Riot's terms of service.

## Status

Design draft. The simulator is copied in and has a round timer (see below); the harness isn't built yet.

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

## Docs

- [Original approach and trade-offs](docs/original-approach.md): the first design, what changed and why, and the trade-offs of the current design.

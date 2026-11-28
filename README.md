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

1. Planning starts. On a trigger round (an augment or carousel round, a stage start, or after Jev raises the replan flag), the harness calls Sol, which works in the background.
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

Design draft. The simulator rewrite, which adds time to the game state, is in progress.

## Docs

- [Original approach and trade-offs](docs/original-approach.md): the first design, what changed and why, and the trade-offs of the current design.

# Dev 2: agents and evaluation

Working notes for Dev 2's half of the build in the [work split](../split-plan.md). Dev 2 owns `systft/agents.py`, `systft/tracing.py`, `prompts/`, `configs/`, `seeds/` and `scripts/`.

| File | What's in it |
|---|---|
| [plan.md](plan.md) | The phases, in order, with each phase's tasks, tests and exit check |
| [decisions.md](decisions.md) | Each trade-off: the options, the choice and the reasons |
| [log.md](log.md) | A dated log of each step as it's done: what changed, test results, what was learned |

## Phase map

Solid arrows are the order of Dev 2's phases. Dashed arrows are work Dev 2 waits on from Dev 1. See [plan.md](plan.md) for each phase's tasks.

```mermaid
flowchart TD
    S0["Step 0: harness/contracts<br/>merged (90b5c5d)"]

    S0 --> P1["1. Tracing and seeds<br/>eval/tracing"]
    S0 --> P2["2. Model client<br/>agents/model-client"]

    P1 --> P3["3. Arm S runner<br/>eval/runner-baseline"]
    P2 --> P4["4. Agents and prompts<br/>agents/prompts"]

    P3 --> P5["5. Arm A integration (shared)<br/>harness/arm-a"]
    P4 --> P5
    P5 --> P6["6. Tune on dev seeds, then freeze"]
    P6 --> P7["7. Held-out runs: arms A, B, C"]
    P7 --> P8["8. Analysis and writeup"]

    P3 -. "arm S results, can run early" .-> P8

    ADAPT["Dev 1: env/adapter"] -.-> P3
    LOOP["Dev 1: harness/round-loop"] -.-> P5

    classDef dev1 stroke-dasharray: 5 5
    class ADAPT,LOOP dev1
```

How to use them:

- Before starting a phase, read its section in `plan.md` and the decisions it links to.
- When a choice comes up that the plan doesn't settle, add a decision to `decisions.md` (next `D-` number) before writing the code, and link it from the log entry.
- After each step, add a log entry. If the step changes the plan, edit `plan.md` in the same commit.
- Decisions marked **needs Dev 1** touch Dev 1's files or the Step 0 types. Raise them in a small shared PR for Dev 1 to review; never edit Dev 1's files directly.

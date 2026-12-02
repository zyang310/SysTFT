# Original approach and trade-offs

This document records the first SysTFT design, what changed on the way to the current harness, and the trade-offs behind each change. The current design is summarized in the [README](https://github.com/zyang310/SysTFT/blob/main/README.md).

## The original design

```mermaid
flowchart LR
    Engine["TFT engine (server)"]
    Jev["Jev<br/>handles every input"]
    Sol["Sol 6.2 or Astra<br/>long-term plan"]
    Mem[("Memory<br/>vector DB or RAG?")]
    Engine -- "JSON state, every second" --> Jev
    Jev -- "decision" --> Engine
    Engine -- "JSON at key moments" --> Sol
    Jev -- "summary, every round" --> Sol
    Sol -- "choices" --> Jev
    Sol <--> Mem
```

- **Jev** is a fast model acting as System 1. Every input goes through it: buying, selling and positioning.
- **Sol** (Sol 6.2, or Astra if that's what's available) is a reasoning model acting as System 2. It sets the long-term plan, such as fast 8, slow roll at level 6, fast 9, or which composition to play, and tells Jev what to do.
- **The engine** sends Jev a JSON snapshot of the game every second, and sends Sol a snapshot at key moments such as carousel rounds and augment picks.
- **Jev sends Sol a summary after every round**, so Sol stays current without reading the raw stream.

**Why the split:** a reasoning model alone is too slow for TFT's round timer, and a fast model alone has no long-term plan. The idea comes from the fast and slow planning split described in Wei et al. (2026), *A Survey of Agentic Reasoning for Large Language Models*, which cites Saha et al. (2024), *System-1.x*.

**Open questions at the time:**
- What to do with the other seven players.
- How Sol keeps a memory of the game without resending the whole history on every call, which would get expensive.

## What held up

- Splitting the work fits TFT. A game has roughly 10 to 15 strategic decisions and hundreds of small ones.
- Sending Sol a summary each round, instead of the raw stream, keeps Sol current at a low cost.
- Leaving the other seven seats to scripted players was the right first cut.

## What changed, and why

| Area | Original | Now | Why |
|---|---|---|---|
| Framing | A wrapper around the simulator | A multi-agent harness; the simulator is one environment behind an adapter | The project is the multi-agent system. Swapping the environment shouldn't touch agent code, and every experiment arm runs in the same harness. |
| Time | Assumed, as in live TFT | `TFTEnv` takes a clock (`WallClock` or `SimulatedClock`) and reports `seconds_left`. The round length is `planning_timer` in the game config | tft_rl is turn-based and waits for each seat, so model latency never counted. The timer belongs to the environment, not the harness. |
| State delivery | JSON to Jev every second | Jev reads the newest state at each step. `seconds_left` is worked out when asked, so it's always current | Calling Jev every second would overlap calls that take longer than a second, and comes to roughly 1,000 calls per game per seat. |
| Jev's actions | One decision per input, free-form | A step is one Jev call that sends one action or a short batch (`env.step_batch`), picked from a numbered list of legal actions (`env.legal_actions`) | Batching cuts calls. A legal-action list means Jev can't invent units or make illegal moves. |
| When Sol runs | "Key moments", timing open | A trigger rule: augment rounds (2-1, 3-2, 4-2), carousel rounds (2-4, 3-4, 4-4 and every later x-4), stage starts, and Jev's replan flag | The harness reads the augment and carousel rounds from `config.augments` and `config.realm`, so the trigger list can't drift from the game. 1-1 is left out because in Set 18 it's the opening encounter, which the engine resolves before the agent's first turn. About 10 to 15 Sol calls per game. |
| What Sol outputs | Choices for Jev | A versioned plan: level targets, roll-down gold, target units and carry, item priorities, and conditions for a new plan | tft_rl's scripted players already describe strategies with these fields (`EconStrategy`). A structured plan can be checked and logged. |
| Memory | Vector DB or RAG | A plain-text ledger, sent in full: plan, decision journal, one line per round, replan flag | A game is about 30 to 35 rounds, so the whole ledger is around 2,000 to 4,000 tokens. Sending it all is cheaper and more reliable than retrieval. |
| How the agents talk | Direct messages between Sol and Jev | Only through the ledger | One shared record is simpler to build and debug, and it's also the replay log. Jev keeps playing the old plan while Sol thinks. |
| The other seven players | Open question | Predetermined strategies from tft_rl while testing; up to eight agent seats later | tft_rl already fills empty seats with scripted strategies (standard, fast 8, slow roll at 6 or 7, hyper roll). More agent seats need engine work: the env times one agent seat, and the match plans seats one after another. |
| Set knowledge | The models' own training | A cheat sheet built from the engine's data | The simulator runs Set 18, which is newer than what the models are likely to have learned. |

## Ideas we tried and dropped

- **A solo agent baseline** (one model playing both roles). Dropped because the goal is several agents in one game. The baseline is now a predetermined strategy in the agent's seat, and arms B (Sol in both roles) and C (Jev in both roles) cover the model questions.
- **A harness clock.** Added while tft_rl had no timer, then dropped once the simulator got its own clocks in `engine/clock.py`.
- **A message bus** for plans, replan requests and round reports. Dropped; the ledger carries all three.
- **A seat manager component.** Folded into the experiment runner's config.

## Trade-offs of the current design

**What it gains**
- Far fewer model calls than one call per input or per second.
- No illegal or invented moves, since Jev picks from the legal list.
- Results that can be compared: the plan is structured, so arms differ by one model at a time on the same seeds.
- Memory that's easy to read and debug. With the seed and the timestamped actions, the ledger lets you replay a game.
- A small harness: two agents, a ledger, a tool server, tracing, a runner and an adapter.

**What it costs**
- **Sol has less freedom.** A structured plan limits what Sol can say. A free-text notes field helps.
- **Jev can act on an old plan.** While Sol thinks, Jev follows the previous plan. Plans carry a version and the round they were based on, so a late plan is easy to spot.
- **Jev can't ask Sol a question mid-round.** The replan flag is its only way to get Sol's attention.
- **Real-time runs are slow and noisy.** At about 30 seconds of planning per round, one game is roughly 15 to 20 minutes of planning time. Three agent arms at 50 games each is around 40 hours before untimed runs, unless games run in parallel, which API rate limits cap. Model latency also varies with provider load, so record it for every call.
- **Seeded comparisons drift.** Agents draw from the game's random generator, so two runs on the same seed diverge after their first different action. That's why each arm needs about 50 games.
- **The baseline is weaker than "one strong model."** A predetermined strategy shows whether the agents play well, but not whether two models beat one strong model.
- **Full lobbies are expensive.** Eight agent seats cost roughly eight times the tokens of a one-seat game.
- **A slow augment pick loses the choice.** If time runs out with an augment or carousel pick pending, the env takes the first option. Sol has to pick before it replans.
- **The timer is checked only when an action arrives.** If both agents are still thinking at the deadline, the harness has to send one action to close the round, and that action is dropped as late.
- **The copied simulator doesn't update itself.** `engine/`, `rl/` and `data/` stay at tft_rl `bf0ddd3` until someone copies them again.
- **Set 18 is still being finished.** By tft_rl's migration check, 25 of 35 traits pass and Elder Dragon is partial, and level 11, summons and native PvE are still open. Results can shift as those land.

## Still open

- **Positioning.** Should Jev place units itself, or should code handle placement? An earlier draft suggested code, because models struggle with hex coordinates and tft_rl found positioning search worth about 0.23 placement on Set 17.
- **More than one agent seat.** The env times one agent seat and plans the other seats one after another, instantly. Timed lobbies with several agents need the match to let seats plan at the same time.
- **Readable labels for every action.** Alpha, Emerald, anvils, Sprykin, artifacts, chests and Elderwood still show engine operands such as `SET_ALPHA(0, 4)`.
- **Untimed mode.** Resolved: `SimulatedClock` charges a fixed cost per action, so thinking time is free unless the harness charges it with `advance()`.
- **Which predetermined strategy** to use as the baseline seat.

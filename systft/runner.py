"""Play one game with a background planner and a deadline-aware executor."""

from collections.abc import Callable, Mapping
from concurrent.futures import FIRST_EXCEPTION, Future, ThreadPoolExecutor, wait
from contextlib import nullcontext
from dataclasses import asdict, dataclass, replace
from time import time
from typing import Protocol

from systft.agents import Executor, Planner, StepDecision, board_snapshot
from systft.env.base import ActResult, Environment, GameState, Offer
from systft.ledger import Ledger, Plan
from systft.tracing import TraceEvent
from systft.triggers import TriggerSchedule

MAX_EXECUTOR_STEPS = 50
MAX_SCRIPTED_ACTIONS = 5000
_POLL_SECONDS = 0.02


class TraceSink(Protocol):
    def emit(self, event: TraceEvent) -> None: ...


@dataclass(frozen=True)
class GameResult:
    game_id: str
    seed: int
    placement: int
    rounds: int


def run_game(
    env: Environment,
    planner: Planner,
    executor: Executor,
    ledger: Ledger,
    tracer: TraceSink,
    seed: int,
    *,
    game_id: str | None = None,
    triggers: TriggerSchedule | None = None,
) -> GameResult:
    """Reset the environment, play its planning phases, and return a placement."""
    game = _Game(
        env,
        planner,
        executor,
        ledger,
        tracer,
        game_id or str(seed),
        triggers or TriggerSchedule.load(),
    )
    try:
        return game.play(seed)
    finally:
        game.pool.shutdown(wait=True, cancel_futures=True)


class ScriptedEnvironment(Environment, Protocol):
    def scripted_action(self) -> int: ...

    def action_label(self, index: int) -> str: ...


def run_scripted(
    env: ScriptedEnvironment,
    tracer: TraceSink,
    seed: int,
    *,
    game_id: str | None = None,
    max_actions: int = MAX_SCRIPTED_ACTIONS,
) -> GameResult:
    """Play a game whose seat is scripted by the environment (D-17).

    Each scripted action goes through ``env.act`` and gets its own ``action``
    event, in the same payload shape as ``run_game``, so steps per round count
    real actions. Like Jev's executor, the seat also records a ``board`` event
    at the start of each planning phase and after each fight, and a
    ``decision`` event with each action's label (D-52), so show, view and the
    replay export read arm S games the same way.
    """
    game_id = game_id or str(seed)
    state = env.reset(seed)
    phases = 0
    result = None
    started = None

    def emit(state: GameState, kind: str, payload: dict, round_id: str) -> None:
        tracer.emit(
            TraceEvent(
                game_id,
                round_id,
                kind,
                "executor",
                time(),
                state["seconds_left"],
                payload,
            )
        )

    for _ in range(max_actions):
        if env.done:
            break
        round_id = state["round"]
        if started != round_id:
            started = round_id
            emit(state, "board", board_snapshot(state, "start"), round_id)
        index = env.scripted_action()
        emit(
            state,
            "decision",
            {"action": index, "label": env.action_label(index)},
            round_id,
        )
        result = env.act([index])
        tracer.emit(
            TraceEvent(
                game_id,
                round_id,
                "action",
                "executor",
                time(),
                state["seconds_left"],
                {
                    "indices": [index],
                    "status": "late"
                    if result.late
                    else "denied"
                    if result.illegal
                    else "applied",
                    **asdict(result),
                },
            )
        )
        phases += result.phase_ended
        state = env.state()
        if result.phase_ended:
            # The state after the fight, filed under the round that fought.
            emit(state, "board", board_snapshot(state, "end"), round_id)
    else:
        if not env.done:
            raise RuntimeError(
                f"seed {seed}: scripted game exceeded {max_actions} actions"
            )
    if result is None or result.placement is None:
        raise RuntimeError("the environment ended without a placement")
    # Planning phases, as run_game counts rounds. The match's own count also
    # includes the 1-1 opening, which has no planning phase.
    return GameResult(game_id, seed, result.placement, phases)


@dataclass(frozen=True)
class SeatAgents:
    """What plays one external seat of a lobby, and where it records."""

    planner: Planner
    executor: Executor
    ledger: Ledger
    tracer: TraceSink


class LobbyLike(Protocol):
    views: Mapping[int, Environment]

    def reset(self, seed: int) -> None: ...

    def abort(self, error: BaseException) -> None: ...


def run_lobby(
    lobby: LobbyLike,
    seats: Mapping[int, SeatAgents],
    seed: int,
    *,
    game_id: str | None = None,
    triggers: TriggerSchedule | None = None,
) -> dict[int, GameResult]:
    """Play one game with several agent seats, each planning on its own clock.

    Every seat runs ``run_game`` in its own thread against its own view of
    the lobby, with its own planner, executor, ledger and tracer. If one seat
    fails, the lobby is aborted so the others stop waiting for it, and the
    first error is raised.
    """
    if set(seats) != set(lobby.views):
        raise ValueError(
            f"agents for seats {sorted(seats)}, lobby has {sorted(lobby.views)}"
        )
    lobby.reset(seed)
    game_id = game_id or str(seed)
    triggers = triggers or TriggerSchedule.load()
    with ThreadPoolExecutor(len(seats), thread_name_prefix="systft-seat") as pool:
        futures = {
            pool.submit(
                run_game,
                lobby.views[seat],
                agents.planner,
                agents.executor,
                agents.ledger,
                agents.tracer,
                seed,
                game_id=f"{game_id}-seat{seat}",
                triggers=triggers,
            ): seat
            for seat, agents in seats.items()
        }
        done, _ = wait(futures, return_when=FIRST_EXCEPTION)
        failed = [future for future in done if future.exception() is not None]
        if failed:
            lobby.abort(failed[0].exception())
        wait(futures)
    if failed:
        raise failed[0].exception()
    return {futures[future]: future.result() for future in futures}


class _Game:
    def __init__(
        self,
        env: Environment,
        planner: Planner,
        executor: Executor,
        ledger: Ledger,
        tracer: TraceSink,
        game_id: str,
        triggers: TriggerSchedule,
    ) -> None:
        self.env = env
        self.planner = planner
        self.executor = executor
        self.ledger = ledger
        self.tracer = tracer
        self.game_id = game_id
        self.triggers = triggers
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="systft")
        self.plan_call: tuple[str, Future[Plan]] | None = None
        self.step_call: Future[StepDecision] | None = None

    def play(self, seed: int) -> GameResult:
        state = self.env.reset(seed)
        rounds = 0
        placement = None
        while not self.wait_ready():
            state = self.env.state()
            result = self.play_round(state)
            rounds += 1
            placement = result.placement
            # In a lobby the fight runs once every seat ends planning.
            self.wait_ready()
            state = self.env.state()
            self.collect_plan(state)
            self.complete_round(state, finished_round=self.round_id)
            state = self.env.state()
        self.collect_plan(state)
        if self.plan_call is not None:
            round_id, future = self.plan_call
            try:
                future.result()
            except Exception as error:
                payload = {"status": "error", "error": str(error)}
            else:
                payload = {"status": "abandoned"}
            self.emit(state, "plan", "planner", payload, round_id=round_id)
        if placement is None:
            # A lobby seat's game can end on another seat's action.
            placement = getattr(self.env, "placement", None)
        if placement is None:
            raise RuntimeError("the environment ended without a placement")
        return GameResult(self.game_id, seed, placement, rounds)

    def wait_ready(self) -> bool:
        """Wait until the seat may act (a lobby seat); True once the game is over."""
        wait = getattr(self.env, "wait_ready", None)
        if wait is not None:
            wait()
        return self.env.done

    def play_round(self, state: GameState) -> ActResult:
        self.round_id = state["round"]
        self.collect_plan(state)
        result = (
            self.pick(state, offer)
            if (offer := self.env.offers()) is not None
            else None
        )
        if result is not None and result.phase_ended:
            self.trigger(state, phase_ended=True)
            return result

        self.trigger(self.env.state())
        for _ in range(min(MAX_EXECUTOR_STEPS, state["actions_left"])):
            state = self.env.state()
            self.collect_plan(state)
            if self.expired(state):
                break
            if self.step_call is not None:
                # A timed-out request can finish later, but its reply belongs
                # to the round it was created in.
                if not self.ready(self.step_call):
                    break
                self.step_call = None
                state = self.env.state()
                self.collect_plan(state)
                if self.expired(state):
                    break

            legal = self.env.legal_actions()
            self.step_call = self.submit(
                self.executor.step, state, legal, self.ledger.render()
            )
            if not self.ready(self.step_call):
                self.emit(
                    self.env.state(),
                    "action",
                    "executor",
                    {"status": "timeout", "indices": [], "applied": 0, "dropped": []},
                )
                break
            step, self.step_call = self.step_call, None
            try:
                decision = step.result()
            except Exception as error:
                self.emit(
                    state,
                    "action",
                    "executor",
                    {
                        "status": "error",
                        "error": str(error),
                        "indices": [],
                        "applied": 0,
                        "dropped": [],
                    },
                )
                raise
            if decision.replan:
                self.ledger.flag_replan(decision.replan)
                self.trigger(self.env.state(), mid_round=True)
            if not decision.actions:
                self.emit(
                    self.env.state(),
                    "action",
                    "executor",
                    {"status": "empty", "indices": [], "applied": 0, "dropped": []},
                )
                continue

            result = self.env.act(decision.actions)
            self.emit(
                state,
                "action",
                "executor",
                {
                    "indices": decision.actions,
                    "status": "late"
                    if result.late
                    else "denied"
                    if result.illegal
                    else "applied",
                    **asdict(result),
                },
            )
            if result.late:
                self.emit(
                    state,
                    "timeout",
                    None,
                    {"source": "action", "closed_by_harness": False},
                )
            if result.phase_ended or result.game_over:
                return result

        return self.finish_round()

    def pick(self, state: GameState, offer: Offer) -> ActResult:
        legal = {choice.index for choice in offer.choices}
        first = offer.choices[0].index
        if self.expired(state):
            pick = None
        else:
            pick = self.submit(self.planner.pick, offer, state, self.ledger.render())
        if pick is None or not self.ready(pick):
            self.emit(
                self.env.state(),
                "pick",
                "planner",
                {
                    "offer_kind": offer.kind,
                    "choice": first,
                    "defaulted": True,
                    "reason": "timeout",
                },
            )
            return self.finish_round()

        try:
            index = pick.result()
        except Exception as error:
            self.emit(
                state,
                "pick",
                "planner",
                {
                    "offer_kind": offer.kind,
                    "choice": None,
                    "defaulted": False,
                    "status": "error",
                    "error": str(error),
                },
            )
            raise
        valid = index in legal
        result = self.env.act([index if valid else first])
        defaulted = not valid or result.late
        payload = {
            "offer_kind": offer.kind,
            "choice": first if defaulted else index,
            "defaulted": defaulted,
            **asdict(result),
        }
        if defaulted:
            payload["reason"] = "timeout" if result.late else "invalid_index"
        self.emit(state, "pick", "planner", payload)
        if result.late:
            self.emit(
                state, "timeout", None, {"source": "pick", "closed_by_harness": False}
            )
        return result

    def trigger(
        self, state: GameState, *, phase_ended: bool = False, mid_round: bool = False
    ) -> None:
        replan = self.ledger.replan
        reasons = (
            (["replan"] if replan else [])
            if mid_round
            else self.triggers.reasons(state["round"], replan)
        )
        if not reasons:
            return
        self.collect_plan(self.env.state())
        ledger_text = self.ledger.render()
        if replan is not None:
            self.ledger.take_replan()

        skipped = None
        if phase_ended or self.expired(state):
            skipped = "deadline" if self.expired(state) else "phase_ended"
        elif self.plan_call is not None:
            skipped = "planner_busy"
        else:
            self.plan_call = (
                state["round"],
                self.submit(self.planner.plan, state, ledger_text),
            )
        self.emit(
            state,
            "trigger",
            "planner",
            {
                "reasons": reasons,
                "replan": replan,
                "skipped": skipped is not None,
                "reason": skipped,
            },
        )

    def collect_plan(self, state: GameState) -> None:
        if self.plan_call is None:
            return
        based_on, future = self.plan_call
        if not future.done():
            return
        self.plan_call = None
        try:
            plan = replace(future.result(), based_on_round=based_on)
            entry = self.ledger.write_plan(
                plan, state["round"], phase_closed=self.env.done or self.expired(state)
            )
        except Exception as error:
            self.emit(
                state,
                "plan",
                "planner",
                {"status": "error", "error": str(error)},
                round_id=based_on,
            )
            # A failed plan keeps the previous one; agents rely on this (D-16).
        else:
            self.emit(
                state,
                "plan",
                "planner",
                {
                    "status": "written",
                    **asdict(entry),
                    "plan": asdict(replace(plan, version=entry.version)),
                },
                round_id=based_on,
            )

    def finish_round(self) -> ActResult:
        state = self.env.state()
        timed_out = self.expired(state)
        if timed_out:
            self.emit(
                state,
                "timeout",
                None,
                {"source": "deadline", "closed_by_harness": True},
            )
        # A required native artifact choice can still be pending at timeout.
        # Resolve that choice and keep closing the same phase until it ends.
        for _ in range(MAX_EXECUTOR_STEPS):
            if not self.expired(self.env.state()):
                end = next(
                    (
                        index
                        for index, label in self.env.legal_actions()
                        if label.replace("_", " ").casefold() == "end planning"
                    ),
                    None,
                )
            else:
                end = None
            result = self.env.close_round() if end is None else self.env.act([end])
            if result.phase_ended or result.game_over:
                if result.late and not timed_out:
                    self.emit(
                        state,
                        "timeout",
                        None,
                        {"source": "deadline", "closed_by_harness": True},
                    )
                return result
            if result.illegal:
                raise RuntimeError(f"could not close planning in round {self.round_id}")
        raise RuntimeError(
            f"could not resolve mandatory choices in round {self.round_id}"
        )

    def complete_round(self, state: GameState, finished_round: str) -> None:
        line_state = {**state, "round": finished_round}
        call = self.submit(self.executor.round_line, line_state)
        if self.env.done or self.ready(call):
            line = call.result()
        else:
            call.cancel()
            line = f"HP {state['hp']} · Gold {state['gold']} · Level {state['level']}"
        self.ledger.append_round(finished_round, line)

    def ready(self, future: Future) -> bool:
        while True:
            state = self.env.state()
            self.collect_plan(state)
            if self.expired(state):
                future.cancel()
                return False
            if future.done():
                return True
            seconds = state["seconds_left"]
            wait(
                (future,),
                timeout=_POLL_SECONDS
                if seconds is None
                else min(seconds, _POLL_SECONDS),
            )

    def submit[T](self, fn: Callable[..., T], *args) -> Future[T]:
        pause = getattr(self.env, "pause_for_model", nullcontext)

        def call() -> T:
            with pause():
                return fn(*args)

        return self.pool.submit(call)

    @staticmethod
    def expired(state: GameState) -> bool:
        seconds = state["seconds_left"]
        return seconds is not None and seconds <= 0

    def emit(
        self,
        state: GameState,
        kind: str,
        agent: str | None,
        payload: dict,
        *,
        round_id: str | None = None,
    ) -> None:
        self.tracer.emit(
            TraceEvent(
                self.game_id,
                round_id or self.round_id,
                kind,
                agent,
                time(),
                state["seconds_left"],
                payload,
            )
        )

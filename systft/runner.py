"""Play one game with a background planner and a deadline-aware executor."""

from collections.abc import Callable, Mapping
from concurrent.futures import FIRST_EXCEPTION, Future, ThreadPoolExecutor, wait
from contextlib import nullcontext
from dataclasses import asdict, dataclass, replace
from time import time
from typing import Protocol

from systft.agents import (
    Executor,
    Planner,
    StepDecision,
    _end_index,
    _round_key,
    board_snapshot,
    current_plan,
)
from systft.env.base import ActResult, Environment, GameState, Offer
from systft.ledger import Ledger, Plan
from systft.tracing import TraceEvent
from systft.triggers import TriggerSchedule

MAX_EXECUTOR_STEPS = 50
MAX_SCRIPTED_ACTIONS = 5000
_POLL_SECONDS = 0.02
_REPLAN_REPEAT_ROUNDS = 3
# A held round ends this many seconds before its deadline, leaving the
# executor time to act on a plan that lands at the last moment (D-72).
HOLD_MARGIN_S = 3.0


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
    hold_for_plan: bool = False,
) -> GameResult:
    """Reset the environment, play its planning phases, and return a placement.

    With ``hold_for_plan``, an END_PLANNING waits while a plan aimed at this
    round or an earlier one is still being written (D-72).
    """
    game = _Game(
        env,
        planner,
        executor,
        ledger,
        tracer,
        game_id or str(seed),
        triggers or TriggerSchedule(),
        hold_for_plan=hold_for_plan,
    )
    observe_combat = getattr(env, "observe_combat", None)
    try:
        with observe_combat(game.on_combat) if observe_combat else nullcontext():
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
    wait_ready = getattr(env, "wait_ready", None)
    if wait_ready is not None:
        wait_ready()
        state = env.state()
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
        if wait_ready is not None:
            wait_ready()
        state = env.state()
        if result.phase_ended:
            # The state after the fight, filed under the round that fought.
            emit(state, "board", board_snapshot(state, "end"), round_id)
    else:
        if not env.done:
            raise RuntimeError(
                f"seed {seed}: scripted game exceeded {max_actions} actions"
            )
    placement = result.placement if result is not None else None
    if placement is None:
        placement = getattr(env, "placement", None)
    if placement is None:
        raise RuntimeError("the environment ended without a placement")
    # Planning phases, as run_game counts rounds. The match's own count also
    # includes the 1-1 opening, which has no planning phase.
    return GameResult(game_id, seed, placement, phases)


@dataclass(frozen=True)
class SeatAgents:
    """What plays one external seat of a lobby, and where it records."""

    planner: Planner
    executor: Executor
    ledger: Ledger
    tracer: TraceSink
    hold_for_plan: bool = False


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
    game_id = game_id or str(seed)
    triggers = triggers or TriggerSchedule()

    def play(seat: int) -> GameResult:
        agents = seats[seat]
        return run_game(
            lobby.views[seat],
            agents.planner,
            agents.executor,
            agents.ledger,
            agents.tracer,
            seed,
            game_id=f"{game_id}-seat{seat}",
            triggers=triggers,
            hold_for_plan=agents.hold_for_plan,
        )

    return run_lobby_seats(lobby, seed, play)


def run_lobby_seats[T](
    lobby: LobbyLike, seed: int, play: Callable[[int], T]
) -> dict[int, T]:
    """Drive one worker per external seat and wake its peers if it fails."""
    lobby.reset(seed)
    with ThreadPoolExecutor(len(lobby.views), thread_name_prefix="systft-seat") as pool:
        futures = {pool.submit(play, seat): seat for seat in lobby.views}
        done, _ = wait(futures, return_when=FIRST_EXCEPTION)
        failed = [future for future in done if future.exception() is not None]
        if failed:
            lobby.abort(failed[0].exception())
        wait(futures)
    if failed:
        raise failed[0].exception()
    return {futures[future]: future.result() for future in futures}


@dataclass(frozen=True)
class _PlanRequest:
    target_round: str
    replan: str | None
    carry_replan: str | None = None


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
        *,
        hold_for_plan: bool = False,
    ) -> None:
        self.hold_for_plan = hold_for_plan
        self.env = env
        self.planner = planner
        self.executor = executor
        self.ledger = ledger
        self.tracer = tracer
        self.game_id = game_id
        self.triggers = triggers
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="systft")
        self.plan_call: tuple[str, _PlanRequest, Future[Plan]] | None = None
        self.pending_plan: _PlanRequest | None = None
        self.scheduled_rounds: set[str] = set()
        self.replan_rounds: dict[str, int] = {}
        self.round_number = 0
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
            self.collect_plan(state, start_pending=False)
            self.complete_round(state, finished_round=self.round_id)
            state = self.env.state()
        self.collect_plan(state)
        if self.plan_call is not None:
            round_id, request, future = self.plan_call
            try:
                future.result()
            except Exception as error:
                payload = {"status": "error", "error": str(error)}
            else:
                payload = {"status": "abandoned"}
            self.emit(
                state,
                "plan",
                "planner",
                {"target_round": request.target_round, **payload},
                round_id=round_id,
            )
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
        self.round_number += 1
        self.trigger(state)
        result = (
            self.pick(state, offer)
            if (offer := self.env.offers()) is not None
            else None
        )
        if result is not None and result.phase_ended:
            return result

        if offer is not None and offer.kind == "carousel":
            self.wait_ready()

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
            end = _end_index(legal)
            if (
                self.hold_for_plan
                and end in decision.actions
                and self.awaiting_plan(self.env.state())
            ):
                before = decision.actions[: decision.actions.index(end)]
                if before:
                    # A batch (arm B): play its other actions now; END comes
                    # back on a later step and waits then.
                    decision = StepDecision(before, decision.replan)
                elif self.hold_until_plan():
                    continue  # ask again with the new plan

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

    def on_combat(self, state: GameState, next_round: str) -> None:
        self.trigger(state, target_round=next_round)

    def trigger(
        self,
        state: GameState,
        *,
        mid_round: bool = False,
        target_round: str | None = None,
    ) -> None:
        combat = target_round is not None
        target_round = target_round or state["round"]
        self.collect_plan(state, start_pending=False, phase_closed=combat)
        replan = None if combat else self.ledger.take_replan()
        if replan:
            key = " ".join(replan.casefold().split())
            previous = self.replan_rounds.get(key, -_REPLAN_REPEAT_ROUNDS)
            if self.round_number - previous < _REPLAN_REPEAT_ROUNDS:
                replan = None
            else:
                self.replan_rounds[key] = self.round_number
        reasons = self.triggers.reasons(target_round, replan)
        if mid_round or target_round in self.scheduled_rounds:
            reasons = [reason for reason in reasons if reason == "replan"]
        elif self.round_number == 1 and not combat and not reasons:
            reasons = ["opening"]
        if reasons:
            carry_replan = None
            if "stage_start" in reasons:
                carry_replan = self.triggers.carry_replan(
                    target_round, state, current_plan(self.ledger)
                )
                if carry_replan:
                    reasons.append("carry_pivot")
            if any(reason != "replan" for reason in reasons):
                self.scheduled_rounds.add(target_round)
            pending = self.pending_plan
            if pending and pending.target_round == target_round:
                carry_replan = carry_replan or pending.carry_replan
            self.pending_plan = _PlanRequest(
                target_round, replan or (pending.replan if pending else None), carry_replan
            )
            queued = self.plan_call is not None or (not combat and self.expired(state))
            self.emit(
                state,
                "trigger",
                "planner",
                {
                    "reasons": reasons,
                    "replan": replan,
                    **({"carry_replan": carry_replan} if carry_replan else {}),
                    "queued": queued,
                    "skipped": False,
                    "target_round": target_round,
                    "phase": "combat" if combat else "planning",
                },
            )
        self.start_pending_plan(state, combat=combat)

    def start_pending_plan(self, state: GameState, *, combat: bool = False) -> None:
        request = self.pending_plan
        if (
            request is None
            or self.plan_call is not None
            or self.env.done
            or (not combat and self.expired(state))
        ):
            return
        self.pending_plan = None
        planner_state = (
            {**state, "phase": "combat", "planning_for": request.target_round}
            if combat
            else state
        )
        ledger_text = self.ledger.render()
        if request.replan:
            ledger_text += f"\nReplan requested · {request.replan}\n"
        if request.carry_replan:
            ledger_text += f"\nCarry checkpoint · {request.carry_replan}\n"
        self.plan_call = (
            state["round"],
            request,
            self.submit(self.planner.plan, planner_state, ledger_text),
        )

    def collect_plan(
        self,
        state: GameState,
        *,
        start_pending: bool = True,
        phase_closed: bool = False,
    ) -> None:
        if self.plan_call is not None and self.plan_call[2].done():
            self.write_completed_plan(state, phase_closed=phase_closed)
        if start_pending:
            self.start_pending_plan(state)

    def write_completed_plan(self, state: GameState, *, phase_closed: bool) -> None:
        assert self.plan_call is not None
        based_on, request, future = self.plan_call
        self.plan_call = None
        phase_closed = phase_closed or self.env.done or self.expired(state)
        try:
            plan = replace(future.result(), based_on_round=based_on)
            entry = self.ledger.write_plan(
                plan,
                state["round"],
                phase_closed=phase_closed,
            )
        except Exception as error:
            self.emit(
                state,
                "plan",
                "planner",
                {
                    "status": "error",
                    "target_round": request.target_round,
                    "error": str(error),
                },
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
                    "target_round": request.target_round,
                    "phase_closed": phase_closed,
                    **asdict(entry),
                    "plan": asdict(replace(plan, version=entry.version)),
                },
                round_id=based_on,
            )

    def awaiting_plan(self, state: GameState) -> bool:
        """A plan is being written for this round or an earlier one (D-72).

        Requests aimed at a later round, such as a stage plan started during
        the previous fight, do not hold the current round.
        """
        if self.plan_call is None:
            return False
        now = _round_key(state["round"])
        requests = (self.plan_call[1], self.pending_plan)
        return any(r is not None and _round_key(r.target_round) <= now for r in requests)

    def hold_until_plan(self) -> bool:
        """Hold END_PLANNING while a plan for this round is on its way (D-72).

        True when a plan was written during the hold. The hold stops
        HOLD_MARGIN_S before the deadline, or when the request fails.
        """
        state = self.env.state()
        if not self.awaiting_plan(state):
            return False
        started, versions = time(), len(self.ledger.plans)
        while self.plan_call is not None and self.awaiting_plan(state):
            seconds = state["seconds_left"]
            if seconds is not None and seconds <= HOLD_MARGIN_S:
                break
            wait(
                (self.plan_call[2],),
                timeout=_POLL_SECONDS
                if seconds is None
                else min(seconds - HOLD_MARGIN_S, _POLL_SECONDS),
            )
            state = self.env.state()
            self.collect_plan(state)
            if len(self.ledger.plans) != versions:
                break
        arrived = len(self.ledger.plans) != versions
        self.emit(
            state,
            "hold",
            "planner",
            {"seconds": round(time() - started, 3), "plan_arrived": arrived},
        )
        return arrived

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
        if self.env.done or self.ready(call, start_pending=False):
            line = call.result()
        else:
            call.cancel()
            line = f"HP {state['hp']} · Gold {state['gold']} · Level {state['level']}"
        self.ledger.append_round(finished_round, line)

    def ready(self, future: Future, *, start_pending: bool = True) -> bool:
        while True:
            state = self.env.state()
            self.collect_plan(state, start_pending=start_pending)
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

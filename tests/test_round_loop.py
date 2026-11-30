from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from threading import Event, Timer
from time import sleep

import pytest

from systft.agents import ScriptedExecutor, ScriptedPlanner, StepDecision
from systft.env import mock
from systft.env.mock import MockEnvironment
from systft.ledger import Ledger, Plan
from systft.runner import HOLD_MARGIN_S, MAX_EXECUTOR_STEPS, run_game
from systft.tracing import TraceEvent
from systft.triggers import TriggerSchedule


def _plan(round_id="1-1", notes="Build a frontline."):
    return Plan(1, round_id, {}, {}, [], None, [], [], notes)


@dataclass
class _Trace:
    events: list[TraceEvent] = field(default_factory=list)
    plan_written: Event = field(default_factory=Event)

    def emit(self, event):
        self.events.append(event)
        if event.kind == "plan" and event.payload["status"] == "written":
            self.plan_written.set()


def test_trigger_schedule_uses_stage_starts_and_replan_flag():
    schedule = TriggerSchedule()
    assert schedule.reasons("1-1") == ["stage_start"]
    assert schedule.reasons("2-1") == ["stage_start"]
    assert schedule.reasons("3-2") == []
    assert schedule.reasons("4-2") == []
    assert schedule.reasons("2-4") == []
    assert schedule.reasons("6-4") == []
    assert schedule.reasons("3-1") == ["stage_start"]
    assert schedule.reasons("2-2") == []
    assert schedule.reasons("2-2", "Lost the carry.") == ["replan"]


@pytest.mark.parametrize("star", [None, 1, 2, 3])
def test_carry_checkpoint_checks_ownership_across_board_and_bench(star):
    schedule = TriggerSchedule(replan_missing_carry=True)
    plan = replace(_plan(), carry="Ashe")
    state = {"board": [{"name": "Lux", "star_level": 2}], "bench": [None]}
    if star is not None:
        state["bench"].append({"name": "Ashe", "star_level": star})

    assert schedule.carry_replan("3-7", state, plan) is None
    assert schedule.carry_replan("4-1", state, None) is None
    assert TriggerSchedule().carry_replan("4-1", state, plan) is None
    reason = schedule.carry_replan("4-1", state, plan)
    if star is None:
        assert "Ashe is not owned" in reason
    elif star == 1:
        assert "Ashe is only 1-star" in reason
    else:
        assert reason is None


def test_carry_checkpoint_joins_the_early_4_1_stage_request(monkeypatch):
    monkeypatch.setattr(mock, "_ROUNDS", ("3-7", "4-1", "4-2"))
    trace = _Trace()
    requests = []

    class Env(MockEnvironment):
        @contextmanager
        def observe_combat(self, callback):
            self.before_combat = callback
            yield

        def _finish_round(self):
            if self.state()["round"] == "3-7":
                self.before_combat(self.state(), "4-1")
            super()._finish_round()

    class Planner(ScriptedPlanner):
        def plan(self, state, ledger_text):
            requests.append((state["round"], state.get("planning_for"), ledger_text))
            return replace(_plan(state["round"]), carry="Ashe")

    run_game(
        Env(),
        Planner(_plan(), 1),
        ScriptedExecutor(StepDecision([0]), ""),
        Ledger(),
        trace,
        5,
        triggers=TriggerSchedule(replan_missing_carry=True),
        hold_for_plan=True,
    )

    early = [
        event.payload
        for event in trace.events
        if event.kind == "trigger" and event.payload["target_round"] == "4-1"
    ]
    assert [event["reasons"] for event in early] == [["stage_start", "carry_pivot"]]
    assert len(requests) == 2
    assert requests[1][:2] == ("3-7", "4-1")
    assert "Ashe is not owned" in requests[1][2]


def test_offer_pick_and_plan_do_not_wait_for_each_other():
    env = MockEnvironment()
    ledger = Ledger()
    trace = _Trace()
    plan_started = Event()
    pick_started = Event()
    planning_states = []

    class Planner(ScriptedPlanner):
        def pick(self, offer, state, ledger_text):
            pick_started.set()
            assert plan_started.wait(2)
            return super().pick(offer, state, ledger_text)

        def plan(self, state, ledger_text):
            if state["round"] == "2-1":
                planning_states.append(state)
                plan_started.set()
                assert pick_started.wait(2)
            return super().plan(state, ledger_text)

    class Executor(ScriptedExecutor):
        def step(self, state, legal, ledger_text):
            if state["round"] == "2-1":
                assert plan_started.wait(2)
                assert state["pending_offer"] is None and state["xp"] == 4
            return StepDecision([0])

        def round_line(self, state):
            return f"Finished {state['round']}."

    result = run_game(
        env, Planner(_plan(), 2), Executor(StepDecision([0]), ""), ledger, trace, 21
    )
    assert (result.seed, result.rounds, result.placement) == (21, 3, 1)
    assert ledger.rounds == {r: f"Finished {r}." for r in ("1-1", "2-1", "2-2")}
    events = [e for e in trace.events if e.round == "2-1"]
    assert events[0].kind == "trigger"
    pick = next(event for event in events if event.kind == "pick")
    assert pick.payload["choice"] == 2 and not pick.payload["defaulted"]
    assert planning_states[0]["pending_offer"]["kind"] == "augment"


def test_planning_runs_in_background_and_next_step_uses_new_plan():
    planner_started = Event()
    release_plan = Event()
    trace = _Trace()
    seen = []

    class Planner(ScriptedPlanner):
        def plan(self, state, ledger_text):
            if state["round"] == "1-1":
                planner_started.set()
                assert release_plan.wait(2)
                return _plan(notes="Plan arrived before step two.")
            return _plan(state["round"])

    class Executor(ScriptedExecutor):
        def step(self, state, legal, ledger_text):
            if state["round"] == "1-1":
                seen.append(ledger_text)
                if len(seen) == 1:
                    assert planner_started.wait(2)
                    release_plan.set()
                    assert trace.plan_written.wait(2)
                    return StepDecision([])
            return StepDecision([0])

    run_game(
        MockEnvironment(),
        Planner(_plan(), 1),
        Executor(StepDecision([0]), ""),
        Ledger(),
        trace,
        5,
    )
    assert len(seen) == 2
    assert "No plan yet." in seen[0]
    assert "Plan arrived before step two." in seen[1]


def test_pending_plan_uses_the_latest_request_and_fresh_state():
    release_plan = Event()
    second_plan = Event()
    trace = _Trace()
    ledger = Ledger()

    class Planner(ScriptedPlanner):
        def plan(self, state, ledger_text):
            if state["round"] == "1-1":
                assert release_plan.wait(2)
                return _plan()
            assert state["round"] == "2-2"
            assert "Newest reason." in ledger_text
            second_plan.set()
            return _plan(state["round"])

    class Executor(ScriptedExecutor):
        steps = 0

        def step(self, state, legal, ledger_text):
            if state["round"] == "2-2":
                self.steps += 1
                if self.steps == 1:
                    return StepDecision([], "Newest reason.")
                release_plan.set()
                assert second_plan.wait(2)
            return StepDecision([0])

    run_game(
        MockEnvironment(),
        Planner(_plan(), 1),
        Executor(StepDecision([0]), ""),
        ledger,
        trace,
        5,
    )
    queued = next(e for e in trace.events if e.kind == "trigger" and e.round == "2-1")
    assert queued.payload["queued"]
    assert len(ledger.journal) == 2 and ledger.journal[0].late


def test_expiry_closes_round_while_planner_and_executor_are_thinking():
    release = Event()
    planner_started = Event()
    trace = _Trace()

    class Env(MockEnvironment):
        def close_round(self):
            assert self.state()["seconds_left"] == 0
            release.set()
            return super().close_round()

    env = Env()

    class Planner(ScriptedPlanner):
        def plan(self, state, ledger_text):
            if state["round"] == "1-1":
                planner_started.set()
                assert release.wait(2)
            return _plan(state["round"])

    class Executor(ScriptedExecutor):
        def step(self, state, legal, ledger_text):
            if state["round"] == "1-1":
                assert planner_started.wait(2)
                env.advance(state["seconds_left"])
                assert release.wait(2)
            return StepDecision([0])

    run_game(
        env, Planner(_plan(), 1), Executor(StepDecision([0]), ""), Ledger(), trace, 5
    )
    first = [e for e in trace.events if e.round == "1-1"]
    assert any(e.kind == "timeout" and e.payload["source"] == "deadline" for e in first)
    assert [e.payload["status"] for e in first if e.kind == "action"] == ["timeout"]


def test_expired_pick_defaults_to_first_offer():
    env = MockEnvironment()
    trace = _Trace()
    gold = []

    class Planner(ScriptedPlanner):
        def pick(self, offer, state, ledger_text):
            gold.append(state["gold"])
            env.advance(state["seconds_left"])
            return offer.choices[-1].index

    class Executor(ScriptedExecutor):
        def step(self, state, legal, ledger_text):
            if state["round"] == "2-2":
                gold.append(state["gold"])
            assert state["round"] != "2-1"
            return StepDecision([0])

    run_game(
        env, Planner(_plan(), 2), Executor(StepDecision([0]), ""), Ledger(), trace, 5
    )
    pick = next(e for e in trace.events if e.kind == "pick")
    assert pick.payload == {
        "offer_kind": "augment",
        "choice": 1,
        "defaulted": True,
        "reason": "timeout",
    }
    assert gold[1] == gold[0] + 4 + 5


def test_executor_calls_are_capped_even_without_action_charges():
    trace = _Trace()
    run_game(
        MockEnvironment(),
        ScriptedPlanner(_plan(), 1),
        ScriptedExecutor(StepDecision([]), ""),
        Ledger(),
        trace,
        6,
    )
    calls = [
        event
        for event in trace.events
        if event.kind == "action" and event.round == "1-1"
    ]
    assert len(calls) == MAX_EXECUTOR_STEPS


def test_midround_replan_starts_before_next_executor_step():
    started = Event()
    trace = _Trace()

    class Planner(ScriptedPlanner):
        def plan(self, state, ledger_text):
            if state["round"] == "2-2":
                assert "Lost the carry." in ledger_text
                started.set()
            return _plan(state["round"])

    class Executor(ScriptedExecutor):
        requested = False

        def step(self, state, legal, ledger_text):
            if state["round"] == "2-2":
                if not self.requested:
                    self.requested = True
                    return StepDecision([], "Lost the carry.")
                assert started.wait(1)
            return StepDecision([0])

    run_game(
        MockEnvironment(),
        Planner(_plan(), 1),
        Executor(StepDecision([0]), ""),
        Ledger(),
        trace,
        5,
    )
    triggers = [e for e in trace.events if e.kind == "trigger" and e.round == "2-2"]
    assert [e.payload["replan"] for e in triggers] == ["Lost the carry."]
    assert not triggers[0].payload["skipped"]


def test_midround_replan_is_queued_once_when_repeated():
    started, release = Event(), Event()
    trace = _Trace()

    class Planner(ScriptedPlanner):
        def plan(self, state, ledger_text):
            if state["round"] == "1-1":
                started.set()
                assert release.wait(2)
            return _plan()

    class Executor(ScriptedExecutor):
        def step(self, state, legal, ledger_text):
            if state["round"] == "1-1":
                assert started.wait(1)
                return StepDecision([0], "Lost the carry.")
            if state["round"] == "2-1":
                return StepDecision([0], "Lost the carry.")
            if state["round"] == "2-2":
                release.set()
            return StepDecision([0])

    run_game(
        MockEnvironment(),
        Planner(_plan(), 1),
        Executor(StepDecision([0]), ""),
        Ledger(),
        trace,
        5,
    )
    events = [e for e in trace.events if e.kind == "trigger" and e.payload["replan"]]
    assert [(e.round, e.payload["queued"]) for e in events] == [("1-1", True)]


def _slow_opening_plan(delay_s: float, release: Event | None = None):
    class Planner(ScriptedPlanner):
        def plan(self, state, ledger_text):
            if state["round"] == "1-1":
                if release is not None:
                    assert release.wait(5)
                else:
                    sleep(delay_s)
                return _plan(notes="Fresh opening plan.")
            return _plan(state["round"])

    return Planner(_plan(), 1)


class _RecordingExecutor:
    def __init__(self):
        self.seen: dict[str, list[str]] = {}

    def step(self, state, legal, ledger_text):
        self.seen.setdefault(state["round"], []).append(ledger_text)
        return StepDecision([0])  # END_PLANNING in the mock

    def round_line(self, state):
        return ""


def test_hold_for_plan_keeps_round_open_until_its_plan_lands():
    """D-72: Jev's END_PLANNING waits for a plan aimed at this round."""
    trace = _Trace()
    executor = _RecordingExecutor()
    run_game(
        MockEnvironment(),
        _slow_opening_plan(0.2),
        executor,
        Ledger(),
        trace,
        5,
        hold_for_plan=True,
    )
    assert len(executor.seen["1-1"]) == 2
    assert "Fresh opening plan." in executor.seen["1-1"][1]
    holds = [e for e in trace.events if e.kind == "hold"]
    assert [(e.round, e.payload["plan_arrived"]) for e in holds] == [("1-1", True)]
    written = next(e for e in trace.events if e.kind == "plan")
    assert written.payload["recorded_round"] == "1-1"


def test_hold_for_plan_gives_up_near_the_deadline():
    env = MockEnvironment()
    release = Event()
    trace = _Trace()
    executor = _RecordingExecutor()
    timer = Timer(0.1, env.advance, [30.0 - HOLD_MARGIN_S + 0.5])
    timer.start()
    # The plan lands in a later round, which holds for it in turn.
    late_release = Timer(0.5, release.set)
    late_release.start()
    try:
        run_game(
            env,
            _slow_opening_plan(0, release),
            executor,
            Ledger(),
            trace,
            5,
            hold_for_plan=True,
        )
    finally:
        release.set()
        timer.cancel()
    assert len(executor.seen["1-1"]) == 1
    holds = [(e.round, e.payload["plan_arrived"]) for e in trace.events if e.kind == "hold"]
    assert holds == [("1-1", False), ("2-1", True)]


def test_hold_plays_a_batch_before_its_end_planning_waits():
    """Arm B batches: actions before END_PLANNING go first, then END waits."""
    trace = _Trace()
    env = MockEnvironment()

    class Planner(ScriptedPlanner):
        def plan(self, state, ledger_text):
            if state["round"] == "2-2":
                sleep(0.2)
            return _plan(state["round"])

    class Executor(_RecordingExecutor):
        def step(self, state, legal, ledger_text):
            super().step(state, legal, ledger_text)
            if state["round"] == "2-2" and len(self.seen["2-2"]) == 1:
                return StepDecision([3, 0], "Lost the carry.")  # Buy, END_PLANNING
            return StepDecision([0])

    executor = Executor()
    run_game(env, Planner(_plan(), 1), executor, Ledger(), trace, 5, hold_for_plan=True)
    actions = [e.payload for e in trace.events if e.kind == "action" and e.round == "2-2"]
    assert actions[0]["indices"] == [3]
    holds = [(e.round, e.payload["plan_arrived"]) for e in trace.events if e.kind == "hold"]
    assert ("2-2", True) in holds
    assert len(executor.seen["2-2"]) == 3


def test_a_replan_with_end_planning_waits_for_the_replan():
    """The runner asks Sol before acting, so the same END waits for the answer."""
    trace = _Trace()

    class Planner(ScriptedPlanner):
        def plan(self, state, ledger_text):
            if state["round"] == "2-2":
                sleep(0.2)
                return _plan("2-2", notes="Answer to the replan.")
            return _plan(state["round"])

    class Executor(_RecordingExecutor):
        def step(self, state, legal, ledger_text):
            super().step(state, legal, ledger_text)
            if state["round"] == "2-2" and len(self.seen["2-2"]) == 1:
                return StepDecision([0], "Lost the carry.")
            return StepDecision([0])

    executor = Executor()
    run_game(
        MockEnvironment(), Planner(_plan(), 1), executor, Ledger(), trace, 5,
        hold_for_plan=True,
    )
    assert len(executor.seen["2-2"]) == 2
    assert "Answer to the replan." in executor.seen["2-2"][1]


def test_an_older_plan_landing_ends_the_hold_then_the_newer_one_is_awaited():
    """1-1's plan runs past its round while 2-1's request waits behind it. In
    2-1 the old plan lands first and Jev re-decides with it; the next END then
    waits for the plan aimed at 2-1."""
    env = MockEnvironment()
    trace = _Trace()
    release_opening = Event()

    class Planner(ScriptedPlanner):
        def plan(self, state, ledger_text):
            if state["round"] == "1-1":
                assert release_opening.wait(5)
                return _plan("1-1", notes="Old plan.")
            sleep(0.1)
            return _plan(state["round"], notes=f"Plan for {state['round']}.")

    executor = _RecordingExecutor()
    # 1-1's hold gives up at the deadline margin; the old plan lands in 2-1.
    timers = [
        Timer(0.1, env.advance, [30.0 - HOLD_MARGIN_S + 0.5]),
        Timer(0.5, release_opening.set),
    ]
    for timer in timers:
        timer.start()
    try:
        run_game(env, Planner(_plan(), 1), executor, Ledger(), trace, 5, hold_for_plan=True)
    finally:
        release_opening.set()
        for timer in timers:
            timer.cancel()
    holds = [(e.round, e.payload["plan_arrived"]) for e in trace.events if e.kind == "hold"]
    assert holds[:3] == [("1-1", False), ("2-1", True), ("2-1", True)]
    assert "Old plan." in executor.seen["2-1"][1]
    assert "Plan for 2-1." in executor.seen["2-1"][2]


def test_a_failed_plan_request_ends_the_hold():
    trace = _Trace()

    class Planner(ScriptedPlanner):
        def plan(self, state, ledger_text):
            if state["round"] == "1-1":
                sleep(0.1)
                raise ValueError("bad plan")
            return _plan(state["round"])

    executor = _RecordingExecutor()
    run_game(
        MockEnvironment(), Planner(_plan(), 1), executor, Ledger(), trace, 5,
        hold_for_plan=True,
    )
    assert len(executor.seen["1-1"]) == 1  # END went through once the call failed
    first = next(e for e in trace.events if e.kind == "hold")
    assert (first.round, first.payload["plan_arrived"]) == ("1-1", False)


def test_rounds_are_not_held_by_default():
    trace = _Trace()
    executor = _RecordingExecutor()
    run_game(
        MockEnvironment(), _slow_opening_plan(0.2), executor, Ledger(), trace, 5
    )
    assert len(executor.seen["1-1"]) == 1
    assert not [e for e in trace.events if e.kind == "hold"]


def test_failed_plan_keeps_previous_plan_and_game_finishes():
    """A planner error is traced and the game goes on with the last plan (D-16)."""
    ledger = Ledger()
    trace = _Trace()

    class Planner(ScriptedPlanner):
        calls = 0

        def plan(self, state, ledger_text):
            Planner.calls += 1
            if Planner.calls == 1:
                return super().plan(state, ledger_text)
            raise ValueError("bad plan")

    result = run_game(
        MockEnvironment(),
        Planner(_plan(), 2),
        ScriptedExecutor(StepDecision([0]), "line"),
        ledger,
        trace,
        3,
    )
    assert result.placement is not None
    assert len(ledger.plans) == 1
    errors = [
        e for e in trace.events if e.kind == "plan" and e.payload["status"] == "error"
    ]
    assert errors and errors[0].payload["error"] == "bad plan"

from dataclasses import dataclass, field
from threading import Event

from systft.agents import ScriptedExecutor, ScriptedPlanner, StepDecision
from systft.env.mock import MockEnvironment
from systft.ledger import Ledger, Plan
from systft.runner import MAX_EXECUTOR_STEPS, run_game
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


def test_trigger_schedule_uses_config_and_replan_flag():
    schedule = TriggerSchedule.load()
    assert schedule.reasons("1-1") == ["stage_start"]
    assert schedule.reasons("2-1") == ["augment", "stage_start"]
    assert schedule.reasons("3-2") == ["augment"]
    assert schedule.reasons("4-2") == ["augment"]
    assert schedule.reasons("2-4") == ["carousel"]
    assert schedule.reasons("6-4") == ["carousel"]
    assert schedule.reasons("3-1") == ["stage_start"]
    assert schedule.reasons("2-2") == []
    assert schedule.reasons("2-2", "Lost the carry.") == ["replan"]
    changed = TriggerSchedule.from_config(
        {"augments": {"rounds": [[8, 3]]}, "realm": {"rounds": []}}
    )
    assert changed.reasons("8-3") == ["augment"]
    assert changed.reasons("3-2") == []


def test_offer_pick_precedes_plan_and_game_returns_placement():
    env = MockEnvironment()
    ledger = Ledger()
    trace = _Trace()
    plan_started = Event()
    planning_states = []

    class Planner(ScriptedPlanner):
        def plan(self, state, ledger_text):
            if state["round"] == "2-1":
                planning_states.append(state)
                plan_started.set()
            return super().plan(state, ledger_text)

    class Executor(ScriptedExecutor):
        def step(self, state, legal, ledger_text):
            if state["round"] == "2-1":
                assert plan_started.wait(2)
                return StepDecision([0], "Lost the carry.")
            return StepDecision([0])

        def round_line(self, state):
            return f"Finished {state['round']}."

    result = run_game(
        env, Planner(_plan(), 2), Executor(StepDecision([0]), ""), ledger, trace, 21
    )
    assert (result.seed, result.rounds, result.placement) == (21, 3, 1)
    assert ledger.rounds == {r: f"Finished {r}." for r in ("1-1", "2-1", "2-2")}
    events = [e for e in trace.events if e.round == "2-1"]
    assert [e.kind for e in events][:2] == ["pick", "trigger"]
    assert events[0].payload["choice"] == 2 and not events[0].payload["defaulted"]
    assert planning_states[0]["pending_offer"] is None
    assert planning_states[0]["xp"] == 4
    trigger = next(e for e in events if e.kind == "trigger" and e.payload["replan"])
    assert trigger.payload["reasons"] == ["replan"]
    assert trigger.payload["replan"] == "Lost the carry."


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


def test_pending_plan_skips_next_trigger_and_is_recorded_late():
    release_plan = Event()
    trace = _Trace()
    ledger = Ledger()

    class Planner(ScriptedPlanner):
        def plan(self, state, ledger_text):
            assert state["round"] == "1-1"
            assert release_plan.wait(2)
            return _plan()

    class Executor(ScriptedExecutor):
        def step(self, state, legal, ledger_text):
            if state["round"] == "2-2":
                release_plan.set()
                assert trace.plan_written.wait(2)
            return StepDecision([0])

    run_game(
        MockEnvironment(),
        Planner(_plan(), 1),
        Executor(StepDecision([0]), ""),
        ledger,
        trace,
        5,
    )
    skipped = next(e for e in trace.events if e.kind == "trigger" and e.round == "2-1")
    assert skipped.payload["skipped"] and skipped.payload["reason"] == "planner_busy"
    assert len(ledger.journal) == 1 and ledger.journal[0].late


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


def test_midround_replan_records_skip_if_planner_is_busy():
    started, release = Event(), Event()
    trace = _Trace()

    class Planner(ScriptedPlanner):
        def plan(self, state, ledger_text):
            assert state["round"] == "1-1"
            started.set()
            assert release.wait(2)
            return _plan()

    class Executor(ScriptedExecutor):
        def step(self, state, legal, ledger_text):
            if state["round"] == "1-1":
                assert started.wait(1)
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
    assert [(e.round, e.payload["reason"]) for e in events] == [("1-1", "planner_busy")]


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

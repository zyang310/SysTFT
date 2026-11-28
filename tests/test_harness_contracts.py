"""Smoke test for the shared harness contracts."""

import json
from dataclasses import asdict

from systft.agents import (
    Executor,
    Planner,
    ScriptedExecutor,
    ScriptedPlanner,
    StepDecision,
)
from systft.env.base import ActResult, Environment
from systft.env.mock import MockEnvironment
from systft.ledger import Plan
from systft.tracing import TraceEvent


def test_scripted_agents_play_mock_game():
    env: Environment = MockEnvironment()
    state = env.reset(seed=42)
    assert not env.done
    assert env.offers() is None
    first_round = state["round"]
    [(end, _)] = env.legal_actions()
    decision = StepDecision(actions=[end, end])
    executor: Executor = ScriptedExecutor(decision=decision, line="Held gold.")

    result = env.act(executor.step(state, env.legal_actions(), "").actions)
    assert result == ActResult(
        applied=1,
        dropped=[end],
        illegal=False,
        late=False,
        phase_ended=True,
        game_over=False,
        placement=None,
    )

    state = env.state()
    augment_round = state["round"]
    offer = env.offers()
    assert offer is not None and offer.kind == "augment"
    assert json.loads(json.dumps(state))["pending_offer"] == asdict(offer)
    assert set(dict(env.legal_actions())) == {choice.index for choice in offer.choices}
    illegal = env.act([end, offer.choices[0].index])
    assert illegal.illegal and illegal.applied == 1 and not illegal.phase_ended
    assert illegal.dropped == [offer.choices[0].index]

    plan = Plan(
        version=1,
        based_on_round=augment_round,
        level_targets={"3-2": 6},
        roll_floors={},
        target_units=[],
        carry=None,
        item_priorities=[],
        replan_if=[],
    )
    planner: Planner = ScriptedPlanner(
        fixed_plan=plan, pick_index=offer.choices[-1].index
    )
    pick = planner.pick(offer, state, "")
    result = env.act([pick])
    assert result.applied == 1 and not result.illegal and not result.phase_ended
    assert env.offers() is None and env.state()["pending_offer"] is None
    plan = planner.plan(env.state(), "")
    event = TraceEvent(
        game_id="mock-42",
        round=augment_round,
        kind="plan",
        agent="planner",
        t_wall=0.0,
        seconds_left=env.state()["seconds_left"],
        payload=asdict(plan),
    )
    trace = json.loads(json.dumps(asdict(event)))
    assert trace["payload"]["level_targets"] == {"3-2": 6}

    result = env.act(executor.step(env.state(), env.legal_actions(), "").actions)
    assert result.phase_ended and not result.game_over
    assert executor.round_line(env.state()) == "Held gold."
    assert len({first_round, augment_round, env.state()["round"]}) == 3
    assert env.close_round() == ActResult(
        applied=1,
        dropped=[],
        illegal=False,
        late=True,
        phase_ended=True,
        game_over=True,
        placement=1,
    )
    assert env.done and env.legal_actions() == []
    assert env.reset(seed=42)["round"] == first_round

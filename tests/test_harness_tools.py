import asyncio
from dataclasses import asdict

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from systft.env.mock import MockEnvironment
from systft.ledger import Ledger, Plan
from systft.tools import DeniedAction, HarnessTools


def test_roles_have_only_their_own_tools():
    tools = HarnessTools(MockEnvironment(), Ledger())
    planner = tools.server("planner")
    executor = tools.server("executor")
    assert {tool.name for tool in asyncio.run(planner.list_tools())} == {
        "get_state",
        "read_ledger",
        "pick_augment",
        "pick_offering",
        "write_plan",
    }
    assert {tool.name for tool in asyncio.run(executor.list_tools())} == {
        "get_state",
        "read_ledger",
        "legal_actions",
        "act",
        "flag_replan",
        "append_round",
    }
    with pytest.raises(ToolError):
        asyncio.run(planner.call_tool("act", {"actions": 0}))
    with pytest.raises(ToolError):
        asyncio.run(executor.call_tool("write_plan", {}))


def test_illegal_batch_is_denied_before_it_mutates_state(caplog):
    env = MockEnvironment()
    ledger = Ledger()
    tools = HarnessTools(env, ledger)
    server = tools.server("executor")
    with pytest.raises(ToolError, match="not currently legal"):
        asyncio.run(server.call_tool("act", {"actions": [0, 999]}))
    assert tools.denied_actions == [DeniedAction("1-1", 999)]
    assert "Denied action 999 in round 1-1" in caplog.text
    assert env.state()["round"] == "1-1"

    result = asyncio.run(server.call_tool("act", {"actions": 0}))
    assert not result.is_error
    assert result.structured_content["phase_ended"]
    asyncio.run(server.call_tool("append_round", {"line": "Held gold."}))
    assert ledger.rounds == {"1-1": "Held gold."}


def test_pick_and_write_plan_validate_inputs():
    env = MockEnvironment()
    env.act([0])
    ledger = Ledger()
    server = HarnessTools(env, ledger).server("planner")
    offer = env.offers()
    with pytest.raises(ToolError, match="no pending carousel"):
        asyncio.run(
            server.call_tool("pick_offering", {"index": offer.choices[0].index})
        )
    asyncio.run(server.call_tool("pick_augment", {"index": offer.choices[0].index}))
    assert env.offers() is None

    plan = Plan(1, "2-1", {"3-2": 6}, {}, [], None, [], [])
    invalid = asdict(plan) | {"level_targets": {"3-2": "6"}}
    with pytest.raises(ToolError):
        asyncio.run(server.call_tool("write_plan", {"plan": invalid}))
    assert ledger.plans == []
    asyncio.run(server.call_tool("write_plan", {"plan": asdict(plan)}))
    assert ledger.plans == [plan]

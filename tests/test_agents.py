"""The four model-backed agents, the cheat sheets and the arm configs (Phase 4).

No test reaches a real model: fake clients stand in for the agents' unit
tests, and a mock HTTP transport answers for the end-to-end games.
"""

import dataclasses
import importlib.util
import json
import re
import threading
import time
import tomllib
from pathlib import Path

import httpx2
import pytest

from systft import agents, models
from systft.agents import (
    AgentSettings,
    DecisionExecutor,
    DecisionPlanner,
    LlmExecutor,
    LlmPlanner,
    StepDecision,
    build_agents,
)
from systft.env.base import Offer, OfferChoice
from systft.env.mock import MockEnvironment
from systft.ledger import HpRule, Ledger, Plan
from systft.runner import run_game
from systft.tracing import Tracer, summarize

ROOT = Path(__file__).resolve().parents[1]
PROMPTS = ROOT / "prompts"
STATE = {"round": "3-2", "seconds_left": 20.0, "hp": 70, "gold": 30, "level": 5}
LEGAL = [(0, "End planning"), (3, "Buy Ashe (1g) from shop slot 0"), (7, "AUTO_PLACE")]
PLAN = Plan(
    version=1,
    based_on_round="2-1",
    level_targets={"3-2": 6},
    roll_floors={"4-1": 30},
    target_units=["Ashe"],
    carry="Ashe",
    item_priorities=[],
    replan_if=["HP is below 40", "We have lost 3 or more fights in a row"],
)


def _config(arm: str) -> dict:
    return tomllib.loads((ROOT / "configs" / f"arm_{arm}.toml").read_text())


def _settings(model: str) -> models.RoleSettings:
    return models.role_settings({"model": model})


class Recorder:
    """A trace sink that keeps events in memory."""

    game_id = "test"

    def __init__(self):
        self.events = []

    def emit(self, event):
        self.events.append(event)

    def fallbacks(self):
        return [
            e
            for e in self.events
            if e.kind == "model_call" and e.payload["outcome"] == "fallback"
        ]


class FakeDecision:
    """Answers each decide() call with ``answer(questions)``."""

    def __init__(self, answer):
        self.settings = _settings("jev-1.14.0")
        self.answer = answer
        self.calls = []

    def decide(self, state, questions, context=None):
        self.calls.append((state, questions))
        answers = self.answer(questions)
        if isinstance(answers, Exception):
            raise answers
        return models.DecisionReply(answers, models.Usage(10, 0), 0.1, "jev-1.14.0")


class FakeLlm:
    """Gives each reply in ``replies`` in turn, as parsed JSON data."""

    def __init__(self, replies):
        self.settings = _settings("gpt-6.1-sol")
        self.replies = list(replies)
        self.calls = []

    def call(self, instructions, input, schema=None, schema_name="reply", context=None):
        self.calls.append((instructions, json.loads(json.dumps(input)), schema_name))
        data = self.replies.pop(0)
        if isinstance(data, Exception):
            raise data
        message = {"role": "assistant", "content": json.dumps(data)}
        return models.LlmReply(
            json.dumps(data), data, message, models.Usage(1, 1), 0.1, "stop", "gpt"
        )


def choice(key, probabilities=None):
    return models.Answer("choice", key, 0.9, probabilities)


def noul(p):
    return models.Answer("noul", p)


def _ledger_with(plan: Plan) -> Ledger:
    ledger = Ledger()
    ledger.write_plan(plan, plan.based_on_round)
    return ledger


# --- DecisionExecutor ------------------------------------------------------


def _executor(answer, plan=PLAN, tracer=None):
    client = FakeDecision(answer)
    rules = {"champions": []}
    executor = DecisionExecutor(
        client, "executor", tracer, "Play well.", rules, _ledger_with(plan)
    )
    return executor, client


def test_decision_executor_turns_the_choice_into_one_action():
    tracer = Recorder()
    executor, client = _executor(
        lambda q: {
            "action": choice("3", {"3": 0.7, "0": 0.2, "7": 0.1}),
            "replan_0": noul(0.1),
            "replan_1": noul(0.2),
        },
        tracer=tracer,
    )
    assert executor.step(STATE, LEGAL, "ledger") == StepDecision([3], None)
    state, questions = client.calls[0]
    criteria = questions["action"]["criteria"]
    assert list(criteria) == [str(i) for i, _ in LEGAL]
    assert all(criteria[str(i)].startswith(label) for i, label in LEGAL)
    assert state["plan"]["replan_if"] == PLAN.replan_if and state["state"] == STATE
    assert questions["replan_1"]["type"] == "noul"
    (decision,) = [e for e in tracer.events if e.kind == "decision"]
    assert decision.payload["top3"] == {"3": 0.7, "0": 0.2, "7": 0.1}


def test_end_planning_equips_loose_components_in_one_pass():
    tracer = Recorder()
    plan = dataclasses.replace(
        PLAN, item_assignments={"Leona": ["Gargoyle Stoneplate"]}, replan_if=[]
    )
    executor, client = _executor(lambda _: {"action": choice("0")}, plan, tracer)
    executor.settings = AgentSettings(equip_loose_components=True)
    executor.rules["items"] = [
        {"name": "Chain Vest", "category": "component"},
        {"name": "Sparring Gloves", "category": "component"},
    ]
    state = {
        **STATE,
        "actions_left": 5,
        "item_bag": ["Chain Vest", "Sparring Gloves", "Item Remover"],
        "board": [
            {"name": "Ashe", "hex": [-3, 7], "star_level": 2, "items": []},
            {
                "name": "Leona",
                "hex": [-2, 4],
                "star_level": 2,
                "items": ["Negatron Cloak"],
                "item_completions": {"Chain Vest": "Gargoyle Stoneplate"},
            },
        ],
    }
    equip_vest = (1, "Equip Chain Vest on Leona** at board (-2,4)")
    equip_gloves = (2, "Equip Sparring Gloves on Ashe** at board (-3,7)")
    equip_remover = (3, "Equip Item Remover on Leona** at board (-2,4)")
    equip_bench = (4, "Equip Sparring Gloves on Ashe** at bench 0")
    end = (0, "End planning")

    assert executor.step(
        state, [end, equip_gloves, equip_vest, equip_bench, equip_remover], ""
    ) == StepDecision([1])
    state["board"][1]["items"] = ["Gargoyle Stoneplate"]
    state["board"][1]["item_completions"] = {}
    state["item_bag"].remove("Chain Vest")
    assert executor.step(
        state, [end, equip_gloves, equip_bench, equip_remover], ""
    ) == StepDecision([2])
    assert len(client.calls) == 1
    state["item_bag"].remove("Sparring Gloves")
    assert executor.step(state, [end, equip_remover], "") == StepDecision([0])
    assert len(client.calls) == 2
    forces = [e.payload for e in tracer.events if e.payload.get("forced")]
    assert [e["reason"] for e in forces] == ["loose_component", "loose_component"]


@pytest.mark.parametrize(("p", "flagged"), [(0.85, True), (0.5, False)])
def test_decision_executor_flags_a_replan_at_the_threshold(p, flagged):
    executor, _ = _executor(
        lambda q: {"action": choice("0"), "replan_0": noul(p), "replan_1": noul(0.0)}
    )
    decision = executor.step(STATE, LEGAL, "ledger")
    assert decision.replan == ("HP is below 40" if flagged else None)


def test_decision_executor_takes_two_stages_over_255_actions():
    legal = [(0, "End planning")] + [
        (i, f"Equip Sword on Ashe at board ({i},0)") for i in range(1, 300)
    ]
    legal.append((300, "Reroll shop (2g)"))

    def answer(questions):
        if "category" in questions:
            assert set(questions["category"]["criteria"]) == {"end", "items", "reroll"}
            # The replan questions ride on the first call (D-59); a condition
            # already flagged this stage isn't asked again (D-63).
            first = len(client.calls) == 1
            expected = {"replan_0", "replan_1"} if first else {"replan_0"}
            assert expected == {k for k in questions if k.startswith("replan_")}
            pick = "reroll" if first else "items"
            return {
                "category": choice(pick),
                "replan_0": noul(0),
                "replan_1": noul(0.9),
            }
        assert "replan_0" not in questions
        if "group" in questions:
            # 299 equips: a group of at most 255 first (D-66).
            assert set(questions["group"]["criteria"]) == {"0", "255"}
            return {"group": choice("0")}
        assert len(questions["action"]["criteria"]) == 255  # MAX_CHOICES
        return {"action": choice("5")}

    executor, client = _executor(answer)
    # One reroll action: it's taken without a second call.
    decision = executor.step(STATE, legal, "ledger")
    assert decision.actions == [300] and decision.replan == PLAN.replan_if[1]
    assert len(client.calls) == 1
    # Many equip actions: a group, then an action, with no replan questions.
    decision = executor.step({**STATE, "round": "3-3"}, legal, "ledger")
    assert decision.actions == [5] and decision.replan is None
    assert len(client.calls) == 4


def test_action_groups_keep_options_past_the_choice_limit_available():
    legal = [(0, "End planning")] + [
        (i, f"Equip Sword on Ashe at board ({i},0)") for i in range(1, 300)
    ]

    def answer(questions):
        if "category" in questions:
            # The replan questions ride on the first call (D-59).
            return {"category": choice("items"), "replan_0": noul(0), "replan_1": noul(0)}
        if "group" in questions:
            assert set(questions["group"]["criteria"]) == {"0", "255"}
            return {"group": choice("255")}
        assert "299" in questions["action"]["criteria"]
        return {"action": choice("299")}

    executor, _ = _executor(answer)
    assert executor.step(STATE, legal, "ledger").actions == [299]


def test_decision_executor_falls_back_to_end_planning_on_an_api_error():
    tracer = Recorder()
    executor, _ = _executor(lambda q: models.ModelTimeout("slow"), tracer=tracer)
    assert executor.step(STATE, LEGAL, "ledger").actions == [0]
    assert len(tracer.fallbacks()) == 1


def test_decision_executor_never_returns_a_key_outside_the_legal_list():
    tracer = Recorder()
    executor, _ = _executor(
        lambda q: {"action": choice("99"), "replan_0": noul(0), "replan_1": noul(0)},
        tracer=tracer,
    )
    assert executor.step(STATE, LEGAL, "ledger").actions == [0]
    assert len(tracer.fallbacks()) == 1


# --- LlmExecutor -----------------------------------------------------------


def test_llm_executor_batches_and_reads_replan():
    client = FakeLlm([{"actions": [3, 7, 0, 3, 3, 3, 3], "replan": "HP is below 40"}])
    executor = LlmExecutor(client, "executor", None, "Play well.", "sheet")
    decision = executor.step(STATE, LEGAL, "ledger")
    assert decision == StepDecision([3, 7, 0, 3, 3], "HP is below 40")
    instructions, messages, name = client.calls[0]
    assert name == "step" and "0: End planning" in json.dumps(messages)


def test_llm_executor_retries_a_bad_index_once_then_falls_back():
    tracer = Recorder()
    client = FakeLlm(
        [{"actions": [42], "replan": None}, {"actions": [43], "replan": None}]
    )
    executor = LlmExecutor(client, "executor", tracer, "Play well.", "sheet")
    assert executor.step(STATE, LEGAL, "ledger").actions == [0]
    assert len(client.calls) == 2
    retry = client.calls[1][1]
    assert retry[-1]["role"] == "user" and "42" in retry[-1]["content"]
    assert len(tracer.fallbacks()) == 1


def test_llm_executor_recovers_on_the_retry():
    client = FakeLlm([{"actions": [], "replan": None}, {"actions": [7], "replan": ""}])
    executor = LlmExecutor(client, "executor", None, "Play well.", "sheet")
    assert executor.step(STATE, LEGAL, "ledger") == StepDecision([7], None)


# --- planners --------------------------------------------------------------


def _menus():
    return tomllib.loads((PROMPTS / "plan_menus.toml").read_text())


def _rules():
    return json.loads((PROMPTS / "cheat_sheet_jev.json").read_text())


def test_decision_planner_builds_a_valid_plan_from_its_answers():
    menus = _menus()

    def answer(questions):
        answers = {}
        for key in questions:
            if key == "econ":
                answers[key] = choice("fast8")
            elif key == "carry":
                answers[key] = choice("xayah")
            elif key.startswith("unit_"):
                answers[key] = noul(0.9 if key in ("unit_xayah", "unit_rakan") else 0.1)
            elif key.startswith("item_"):
                answers[key] = noul(0.6)
            else:
                answers[key] = noul(0.95 if key == "replan_0" else 0.2)
        return answers

    client = FakeDecision(answer)
    planner = DecisionPlanner(client, "planner", None, "Plan.", _rules(), menus)
    plan = planner.plan(STATE, "ledger")
    assert plan.level_targets == menus["econ"]["fast8"]["level_targets"]
    assert plan.roll_floors == menus["econ"]["fast8"]["roll_floors"]
    assert sorted(plan.target_units) == ["Rakan", "Xayah"] and plan.carry == "Xayah"
    assert len(plan.item_priorities) == 4
    assert plan.replan_if == [menus["replan_conditions"][0]]
    assert plan.sell_list == plan.board_now == plan.hp_rules == []
    assert plan.item_assignments == {}
    assert (plan.spend_mode, plan.rolldown_to) == ("save", None)
    agents._PLAN_ADAPTER.validate_json(
        json.dumps(dataclasses.asdict(plan)), strict=True
    )
    (_, questions) = client.calls[0]
    assert len(questions) <= 255 and all(
        re.fullmatch(r"[a-z0-9_]+", k) for k in questions
    )


def test_decision_planner_pick_falls_back_to_the_first_choice():
    offer = Offer("augment", [OfferChoice(1, "A", "a"), OfferChoice(2, "B", "b")])
    good = DecisionPlanner(FakeDecision(lambda q: {"pick": choice("2")}), "planner")
    assert good.pick(offer, STATE, "ledger") == 2
    tracer = Recorder()
    bad = DecisionPlanner(
        FakeDecision(lambda q: models.ModelError("down")), "planner", tracer
    )
    assert bad.pick(offer, STATE, "ledger") == 1 and len(tracer.fallbacks()) == 1


def _sol_plan(**changes):
    plan = {
        "level_targets": [{"round": "3-2", "value": 6}],
        "roll_floors": [{"round": "4-1", "value": 30}],
        "target_units": ["Xayah"],
        "carry": "Xayah",
        "item_priorities": ["Guinsoo's Rageblade"],
        "replan_if": ["HP is below 40"],
        "notes": "Roll at 4-1.",
    }
    return plan | changes


def test_actionable_plan_fields_round_trip_through_the_model_schema_and_ledger():
    fields = {
        "sell_list": ["Rakan"],
        "spend_mode": "rolldown",
        "rolldown_to": 12,
        "item_assignments": [{"unit": "Leona", "items": ["Gargoyle Stoneplate"]}],
        "board_now": ["Leona", "Xayah"],
        "hp_rules": [{"hp_below": 40, "roll_floor": 0, "spend_mode": "rolldown"}],
    }
    reply = _sol_plan(**fields)
    schema = agents._plan_schema()
    assert set(reply) == set(schema["required"]) == set(schema["properties"])
    plan = agents.plan_from_reply(reply, "3-2")
    assert dataclasses.asdict(plan) == {
        "version": 0,
        "based_on_round": "3-2",
        **reply,
        "level_targets": {"3-2": 6},
        "roll_floors": {"4-1": 30},
        "item_assignments": {"Leona": ["Gargoyle Stoneplate"]},
    }
    ledger = _ledger_with(plan)
    for text in (
        "Rakan",
        "rolldown to 12g",
        "Leona → Gargoyle Stoneplate",
        "Leona, Xayah",
        "HP < 40 → rolldown, 0g floor",
    ):
        assert text in ledger.render()


def test_old_plans_get_safe_defaults():
    plan = agents.plan_from_reply(_sol_plan(), "3-2")
    assert plan.sell_list == plan.board_now == plan.hp_rules == []
    assert plan.item_assignments == {}
    assert (plan.spend_mode, plan.rolldown_to) == ("save", None)


def test_hp_rules_strictly_override_the_scheduled_floor():
    plan = agents.plan_from_reply(
        _sol_plan(
            spend_mode="rolldown",
            rolldown_to=12,
            hp_rules=[
                {"hp_below": 20, "roll_floor": 0, "spend_mode": "rolldown"},
                {"hp_below": 40, "roll_floor": 10, "spend_mode": "rolldown"},
            ],
        ),
        "3-2",
    )
    assert plan.spending("4-1", 40) == ("rolldown", 12)
    assert plan.spending("4-1", 20) == ("rolldown", 10)
    assert plan.spending("4-1", 19) == ("rolldown", 0)


def test_llm_planner_writes_a_plan_and_puts_the_sheet_in_the_instructions():
    client = FakeLlm([_sol_plan()])
    planner = LlmPlanner(client, "planner", None, "Plan the game.", "SHEET TEXT")
    plan = planner.plan(STATE, Ledger().render())
    assert plan.level_targets == {"3-2": 6} and plan.based_on_round == "3-2"
    instructions, messages, name = client.calls[0]
    assert instructions.startswith("Plan the game.") and "SHEET TEXT" in instructions
    assert name == "plan"


def test_llm_planner_retries_an_invalid_plan_once_then_gives_up():
    bad = _sol_plan(level_targets=[{"round": "3-2", "value": "six"}])
    client = FakeLlm([bad, _sol_plan()])
    planner = LlmPlanner(client, "planner", None, "Plan.", "sheet")
    assert planner.plan(STATE, "ledger").carry == "Xayah"
    assert len(client.calls) == 2

    planner = LlmPlanner(FakeLlm([bad, bad]), "planner", None, "Plan.", "sheet")
    with pytest.raises(ValueError):
        planner.plan(STATE, "ledger")


def test_an_invalid_plan_keeps_the_previous_plan_in_the_game():
    class Planner(LlmPlanner):
        def pick(self, offer, state, ledger_text):
            return offer.choices[0].index

    bad = _sol_plan(carry=7)
    client = FakeLlm([_sol_plan(), bad, bad] + [bad] * 20)
    planner = Planner(client, "planner", None, "Plan.", "sheet")
    ledger = Ledger()
    tracer = Recorder()
    executor = agents.ScriptedExecutor(StepDecision([0]), "line")
    run_game(MockEnvironment(), planner, executor, ledger, tracer, seed=0)
    assert len(ledger.plans) == 1 and ledger.plans[0].carry == "Xayah"
    errors = [
        e for e in tracer.events if e.kind == "plan" and e.payload["status"] == "error"
    ]
    assert errors


def test_llm_planner_pick_falls_back_on_an_invalid_index():
    offer = Offer("augment", [OfferChoice(1, "A", "a"), OfferChoice(2, "B", "b")])
    tracer = Recorder()
    planner = LlmPlanner(FakeLlm([{"index": 9}]), "planner", tracer, "Plan.", "")
    assert planner.pick(offer, STATE, "ledger") == 1 and len(tracer.fallbacks()) == 1
    planner = LlmPlanner(FakeLlm([{"index": 2}]), "planner", None, "Plan.", "")
    assert planner.pick(offer, STATE, "ledger") == 2


@pytest.mark.parametrize("backend", ["llm", "decision"])
def test_both_planners_record_the_offer_before_picking(backend):
    offer = Offer("augment", [OfferChoice(1, "A", "a"), OfferChoice(2, "B", "b")])
    tracer = Recorder()
    planner = (
        LlmPlanner(FakeLlm([{"index": 2}]), "planner", tracer, "Plan.", "")
        if backend == "llm"
        else DecisionPlanner(
            FakeDecision(lambda q: {"pick": choice("2")}), "planner", tracer
        )
    )
    assert planner.pick(offer, STATE, "ledger") == 2
    (event,) = [e for e in tracer.events if e.kind == "offer"]
    assert event.payload == {
        "kind": "augment",
        "choices": [
            {"index": 1, "name": "A", "description": "a"},
            {"index": 2, "name": "B", "description": "b"},
        ],
    }


def test_every_pick_sends_the_same_schema():
    """So picks share one cache entry, whatever the offer (D-58)."""
    schemas = []

    class Client(FakeLlm):
        def call(self, instructions, input, schema=None, *args, **kwargs):
            schemas.append(json.dumps(schema, sort_keys=True))
            return super().call(instructions, input, schema, *args, **kwargs)

    planner = LlmPlanner(Client([{"index": 1}, {"index": 7}]), "p", None, "Plan.", "")
    augment = Offer("augment", [OfferChoice(1, "A", "a"), OfferChoice(2, "B", "b")])
    carousel = Offer("carousel", [OfferChoice(7, "C", "c"), OfferChoice(9, "D", "d")])
    assert planner.pick(augment, STATE, "ledger") == 1
    assert planner.pick(carousel, STATE, "ledger") == 7
    assert len(set(schemas)) == 1 and "enum" not in schemas[0]


def test_round_line_is_a_template():
    state = {**STATE, "streak": -3, "active_traits": [{"name": "Fae", "count": 3}]}
    assert (
        agents.round_line(state) == "HP 70 · Gold 30 · Level 5 · loss streak 3 · Fae 3"
    )


@pytest.mark.parametrize(
    ("label", "kind"),
    [
        ("Buy 4 XP (4g)", "xp"),
        ("Buy Ashe (1g) from shop slot 0", "buy"),
        ("Select Ashe on bench 0 to move it", "place"),
        ("Equip Sword on Ashe at bench 0", "items"),
        ("Take Sword from the Lucky Item Chest", "items"),
        ("AUTO_PLACE", "auto_place"),
        ("AUTO_PLACE — first move fields Rakan*", "auto_place"),
        ("End planning", "end"),
        ("Pick augment Extra Gold", "other"),
    ],
)
def test_action_categories(label, kind):
    assert agents.category(label) == kind


# --- reference files and configs -------------------------------------------


def _build_script():
    path = ROOT / "scripts" / "build_cheat_sheet.py"
    spec = importlib.util.spec_from_file_location("build_cheat_sheet", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_plan_menu_presets_equal_tft_rl_strategies():
    from rl.opponents import STRATEGIES

    econ = _menus()["econ"]
    assert set(econ) == set(STRATEGIES)
    for name, strategy in STRATEGIES.items():
        assert econ[name]["level_targets"] == strategy.level_targets
        assert econ[name]["roll_floors"] == strategy.roll_floors


def test_cheat_sheets_are_current_and_name_every_champion_and_trait():
    build = _build_script()
    assert build.main(["--check"]) == 0  # building again gives the same bytes
    sol = (PROMPTS / "cheat_sheet_sol.md").read_text()
    jev = _rules()
    champions = json.loads((ROOT / "data" / "champions.json").read_text())
    traits = json.loads((ROOT / "data" / "traits.json").read_text())
    for champion in champions:
        assert f"- {champion['display_name']} · " in sol
    for trait in traits:
        assert f"- {trait['display_name']}: " in sol
    assert {c["name"] for c in jev["champions"]} == {
        c["display_name"] for c in champions
    }
    assert {t["name"] for t in jev["traits"]} == {t["display_name"] for t in traits}
    assert "Augments" not in json.dumps(jev)
    assert "## Augments by tier" not in sol


def test_unmodelled_traits_come_from_the_engine():
    from engine.loader import load_all
    from engine.trait_capabilities import trait_capability
    from systft.env.tft import TftEnvironment

    TftEnvironment(clock_mode="sim").reset(0)  # registers the lazy traits
    data = load_all(ROOT / "data")
    unmodelled = {
        t.display_name
        for tid, t in data.traits.items()
        if trait_capability(data, tid).mode == "unimplemented"
    }
    flagged = {t["name"] for t in _rules()["traits"] if not t["modelled"]}
    assert flagged == unmodelled


def test_arms_differ_only_in_the_blocks_of_model_settings():
    a, b, c = (_config(arm) for arm in "abc")
    for arm in (a, b, c):
        for role in ("planner", "executor"):
            assert arm[role]["prompt"] == f"prompts/{role}.md"

    def rest(config):
        return {
            k: v for k, v in config.items() if k not in ("arm", "planner", "executor")
        }

    assert rest(a) == rest(b) == rest(c)
    assert (a["planner"], a["executor"]) == (b["planner"], c["executor"])
    assert b["executor"] == a["planner"] | {"prompt": "prompts/executor.md"}
    assert c["planner"] == a["executor"] | {"prompt": "prompts/planner.md"}


@pytest.mark.parametrize(
    ("arm", "kinds"),
    [
        ("a", (LlmPlanner, DecisionExecutor)),
        ("b", (LlmPlanner, LlmExecutor)),
        ("c", (DecisionPlanner, DecisionExecutor)),
    ],
)
def test_build_agents_picks_the_class_from_the_provider(arm, kinds, monkeypatch):
    monkeypatch.setenv("SYSTFT_MODEL_MODE", "replay")
    planner, executor = build_agents(_config(arm), ledger=Ledger())
    assert (type(planner), type(executor)) == kinds


def test_ablation_selects_the_planner_sheet_and_keeps_executor_rules(monkeypatch):
    monkeypatch.setenv("SYSTFT_MODEL_MODE", "replay")
    config = _config("a")
    planner, executor = build_agents(config, ledger=Ledger())
    original_sheet = planner.cheat_sheet
    original_rules = executor.rules

    from systft.cheat_sheet import SECTIONS

    config["agents"]["cheat_sheet_sections"] = list(SECTIONS)
    full, _ = build_agents(config, ledger=Ledger())
    assert full.cheat_sheet == original_sheet

    config["agents"]["cheat_sheet_sections"] = ["champions", "sim_results"]
    reduced, jev = build_agents(config, ledger=Ledger())
    assert "## Champions" in reduced.cheat_sheet
    assert "### Sim results" in reduced.cheat_sheet
    assert "## Meta comps from the live game" not in reduced.cheat_sheet
    assert "Platinum" not in reduced.cheat_sheet
    assert "## Strategy primer" not in reduced.cheat_sheet
    assert reduced.task == planner.task
    assert jev.rules == original_rules


@pytest.mark.parametrize("sections", [[], ["typo"], ["items", "items"], "items"])
def test_ablation_rejects_invalid_section_selection(sections):
    with pytest.raises(ValueError, match="cheat_sheet_sections"):
        AgentSettings.from_config({"agents": {"cheat_sheet_sections": sections}})


# --- end to end ------------------------------------------------------------


def _fake_api(request: httpx2.Request) -> httpx2.Response:
    """Answer both providers well enough to play the mock game."""
    body = json.loads(request.content)
    if request.url.path.endswith("/v1/systemone"):
        answers = {}
        for key, question in body["questions"].items():
            if question["type"] == "choice":
                keys = list(question["criteria"])
                pick = "0" if "0" in keys else ("3" if "3" in keys else keys[0])
                answers[key] = {"type": "choice", "choice": pick, "confidence": 0.9}
            else:
                answers[key] = {"type": "noul", "noul": 0.2}
        usage = {"input_tokens": 100, "output_tokens": 0}
        return httpx2.Response(
            200, json={"answers": answers, "usage": usage, "model": "jev-1.14.0"}
        )
    schema = body["response_format"]["json_schema"]
    if schema["name"] == "plan":
        data = _sol_plan(target_units=["Ashe"], carry="Ashe", item_priorities=[])
    elif schema["name"] == "pick":
        listing = json.dumps(body["messages"]).split("its index:")[1]
        data = {"index": int(re.search(r"(\d+): ", listing.replace("\\n", " "))[1])}
    else:
        text = json.dumps(body["messages"])
        listing = text.split("# Legal actions")[1].split('"')[0]
        legal = [int(i) for i in re.findall(r"(\d+): ", listing.replace("\\n", " "))]
        data = {"actions": [3, 0] if 3 in legal else legal[:1], "replan": None}
    reply = {
        "model": "gpt-6.1-sol-2026-09-29",
        "choices": [
            {
                "message": {"role": "assistant", "content": json.dumps(data)},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 200},
    }
    return httpx2.Response(200, json=reply)


@pytest.fixture
def fake_keys(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-typesafe-key")
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    monkeypatch.setenv("OPENAI_ENDPOINT", "https://gateway.example.invalid")


@pytest.mark.parametrize("arm", ["a", "b", "c"])
def test_each_arm_plays_the_mock_game_through_run_game(arm, tmp_path, fake_keys):
    ledger = Ledger()
    with Tracer(tmp_path, f"{arm}-0") as tracer:
        planner, executor = build_agents(
            _config(arm),
            ledger=ledger,
            tracer=tracer,
            mode="live",
            transport=httpx2.MockTransport(_fake_api),
        )
        result = run_game(MockEnvironment(), planner, executor, ledger, tracer, seed=0)
        tracer.write_result({"status": "ok", "placement": result.placement})
    assert 1 <= result.placement <= 8
    summary = summarize(tmp_path / "trace.jsonl")
    assert "error" not in summary, summary
    assert summary["fallbacks"] == 0 and summary["plan_versions"] >= 1
    assert summary["model_calls"]["executor"] >= 1
    assert summary["cost_usd"]["planner"] > 0


def test_a_recorded_step_replays_without_the_network(tmp_path, fake_keys):
    def executor(mode, transport=None):
        client = models.make_client(
            _config("a")["executor"],
            mode=mode,
            transport=transport,
            fixtures_dir=tmp_path,
        )
        return DecisionExecutor(
            client, "executor", None, "Play.", {}, _ledger_with(PLAN)
        )

    recorded = executor("record", httpx2.MockTransport(_fake_api)).step(
        STATE, LEGAL, "x"
    )
    assert list(tmp_path.glob("*.json"))
    assert executor("replay").step(STATE, LEGAL, "x") == recorded
    with pytest.raises(models.ReplayMiss):
        executor("replay").step({**STATE, "gold": 31}, LEGAL, "x")


# --- option notes (Phase 6, D-48) -------------------------------------------

NOTE_STATE = {
    "round": "3-2",
    "gold": 31,
    "level": 5,
    "bench": [{"name": "Ashe"}, {"name": "Ashe"}, None],
    "board": [{"name": "Rakan"}],
}
NOTE_LEGAL = [
    (0, "Buy Ashe (1g) from shop slot 0"),
    (1, "Buy Ornn (2g) from shop slot 1"),
    (2, "Buy 4 XP (4g)"),
    (3, "Reroll shop (2g)"),
    (4, "Sell Ashe* from bench 0"),
    (5, "Select Rakan on board (1,1) to move it"),
    (6, "AUTO_PLACE"),
    (7, "End planning"),
    (8, "Equip Sword on Ashe at bench 1"),
]


def test_option_notes_come_from_the_plan_and_state():
    plan = dataclasses.replace(
        PLAN, level_targets={"3-2": 6, "4-1": 7}, roll_floors={"3-2": 30}
    )
    notes = agents.annotations(NOTE_LEGAL, NOTE_STATE, plan)
    assert notes[0] == "target unit; you own 2: a third makes a 2-star; recommended"
    assert notes[1] == "drops below 30g, losing 1 interest"
    assert notes[2].startswith("needed: behind plan, level 6 wanted by now")
    assert (
        notes[3].startswith("within") is False
        and "breaks the plan's 30g roll floor" in notes[3]
    )
    assert notes[4] == "target unit: keep it"
    assert notes[5].startswith("manual move")
    assert notes[6] == "board has 1 units at level 5: open slots"
    assert notes[7] == (
        "still to do: 1 affordable buy(s) of target or owned units, "
        "4 open board slot(s), behind the level plan"
    )
    assert notes[8] == "on the carry"


@pytest.mark.parametrize(
    "mode,target,spend",
    [("save", None, None), ("spend_excess", None, 21), ("rolldown", 10, 61)],
)
def test_end_planning_calls_out_unspent_gold(mode, target, spend):
    plan = dataclasses.replace(PLAN, spend_mode=mode, rolldown_to=target)
    note = agents.annotations([(4, "End planning")], {**STATE, "gold": 71}, plan)[4]
    assert "ending now wastes 21g above the cap" in note
    if spend is not None:
        assert f"plan says spend: {spend} gold to spend first" in note


def test_reroll_reads_the_hp_override():
    plan = dataclasses.replace(PLAN, hp_rules=[HpRule(40, 0, "rolldown")])
    notes = agents.annotations([(3, "Reroll shop (2g)")], {**STATE, "hp": 39}, plan)
    assert notes[3].startswith("plan says roll down to 0g")
    assert notes[3].endswith("recommended")


def test_sell_notes_protect_board_now_and_prefer_sell_list():
    plan = dataclasses.replace(PLAN, sell_list=["Rakan"], board_now=["Ornn"])
    state = {**STATE, "bench": [{"name": "Rakan"}, {"name": "Lux"}, {"name": "Ornn"}]}
    notes = agents.annotations(
        [
            (0, "Sell Rakan* from bench 0"),
            (1, "Sell Lux* from bench 1"),
            (2, "Sell Ornn* from bench 2"),
        ],
        state,
        plan,
    )
    assert notes[0] == "on sell_list: sell; recommended"
    assert notes[1] == "not in the plan: sell, the bench is full"
    assert notes[2] == "on board_now: keep it"


@pytest.mark.parametrize(
    ("label", "board_note"),
    [
        ("Select Ashe* on bench 0 to move it", "board_now: select to field this unit"),
        ("Move Ashe* to board (1,1), swapping with Rakan*", "fields a board_now unit"),
    ],
)
def test_manual_placement_keeps_board_note_without_recommendation(label, board_note):
    plan = dataclasses.replace(PLAN, board_now=["Ashe"])
    state = {**STATE, "board": [{"name": "Rakan"}], "bench": [{"name": "Ashe"}]}
    legal = [(0, label), (1, "End planning")]
    assert agents.annotations(legal, state, plan)[0] == board_note
    assert f"0: {label} ({board_note})" in agents.render_legal(legal, state, plan)


@pytest.mark.parametrize("label", ["AUTO_PLACE", "AUTO_PLACE — first move fields Rakan*"])
def test_auto_place_warns_when_it_can_undo_board_now(label):
    plan = dataclasses.replace(PLAN, board_now=["Ashe"])
    state = {**STATE, "level": 1, "board": [{"name": "Ashe"}], "bench": [{"name": "Rakan"}]}
    notes = agents.annotations([(0, label), (1, "End planning")], state, plan)
    assert "board_now is already fielded" in notes[0]
    assert "may swap out a board_now unit" in notes[0]
    assert "recommended" not in notes[0]


def test_equip_notes_show_completion_and_assignment():
    plan = dataclasses.replace(
        PLAN, item_assignments={"Leona": ["Gargoyle Stoneplate"]}
    )
    state = {
        **STATE,
        "bench": [
            {
                "name": "Leona",
                "item_completions": {"Chain Vest": "Gargoyle Stoneplate"},
            },
            {
                "name": "Rakan",
                "item_completions": {"Chain Vest": "Gargoyle Stoneplate"},
            },
        ],
    }
    notes = agents.annotations(
        [
            (0, "Equip Chain Vest on Leona* at bench 0"),
            (1, "Equip Chain Vest on Rakan* at bench 1"),
        ],
        state,
        plan,
    )
    assert (
        notes[0]
        == "→ completes Gargoyle Stoneplate; matches item_assignments; recommended"
    )
    assert notes[1] == "→ completes Gargoyle Stoneplate; assigned to Leona"


def test_item_remover_needs_a_planned_transfer():
    state = {**STATE, "bench": [{"name": "Leona", "items": ["Gargoyle Stoneplate"]}]}
    legal = [(0, "Equip Item Remover on Leona* at bench 0")]
    notes = agents.annotations(legal, state, PLAN)
    assert "avoid removing items without a planned transfer" in notes[0]
    plan = dataclasses.replace(
        PLAN, item_assignments={"Rakan": ["Gargoyle Stoneplate"]}
    )
    assert "planned transfer to Rakan" in agents.annotations(legal, state, plan)[0]


def test_item_remover_warns_when_transfer_strips_a_fielded_unit_for_the_bench():
    """Seed 1013 moved Sterak's Gage from a fielded unit to a benched carry."""
    plan = dataclasses.replace(PLAN, item_assignments={"Brambleback": ["Sterak's Gage"]})
    state = {
        **STATE,
        "board": [{"name": "Scuttlecrab", "hex": [-3, 7], "items": ["Sterak's Gage"]}],
        "bench": [{"name": "Brambleback"}],
    }
    legal = [
        (0, "Equip Item Remover on Scuttlecrab** at board (-3,7)"),
        (1, "End planning"),
    ]
    note = agents.annotations(legal, state, plan)[0]
    assert "planned transfer to Brambleback" in note
    assert "Brambleback is not fielded" in note
    assert "recommended" not in note

    fielded = {**state, "board": [*state["board"], {"name": "Brambleback", "hex": [1, 4]}]}
    fielded["bench"] = []
    note = agents.annotations(legal, fielded, plan)[0]
    assert "not fielded" not in note
    assert note.endswith("recommended")


def test_equip_notes_recommend_starting_an_assigned_recipe_from_the_bag():
    plan = dataclasses.replace(PLAN, item_assignments={"Leona": ["Gargoyle Stoneplate"]})
    state = {
        **STATE,
        "bench": [{"name": "Leona"}],
        "item_bag_recipes": {"Chain Vest": {"Gargoyle Stoneplate": "Negatron Cloak"}},
    }
    notes = agents.annotations([(0, "Equip Chain Vest on Leona* at bench 0")], state, plan)
    assert notes[0] == (
        "starts Gargoyle Stoneplate with Negatron Cloak in the bag; "
        "matches item_assignments; recommended"
    )


def test_reforger_explains_its_effect():
    legal = [(1, "Equip Reforger on Leona* at bench 0")]
    note = agents.annotations(legal, STATE, PLAN)[1]
    assert note == "swaps this unit's items for random ones of the same kind"
    with_plan = dataclasses.replace(PLAN, item_assignments={"Ashe": ["Deathblade"]})
    assert agents.annotations(legal, STATE, with_plan)[1] == note


def test_only_one_option_is_recommended_and_pending_choice_comes_first():
    legal = [
        (1, "Buy Ashe (1g) from shop slot 0"),
        (2, "Take Belt from the Lucky Item Chest"),
        (3, "End planning"),
    ]
    notes = agents.annotations(legal, STATE, PLAN)
    assert [index for index, note in notes.items() if "recommended" in note] == [2]
    assert all(
        f"{index}: {label}" in agents.render_legal(legal, STATE, PLAN)
        for index, label in legal
    )


def test_planner_sees_scouting_and_executor_sees_contest_counts():
    state = {
        **STATE,
        "opponents": [
            {
                "seat": 1,
                "hp": 80,
                "level": 6,
                "active_traits": [{"name": "Inferno"}],
                "main_units": [{"name": "Ashe", "star_level": 2}],
                "unit_names": ["Ashe", "Lux"],
            },
            {
                "seat": 2,
                "hp": 70,
                "level": 6,
                "active_traits": [],
                "main_units": [{"name": "Lux", "star_level": 2}],
                "unit_names": ["Lux", "Ashe"],
            },
            {"seat": 3, "hp": 0, "level": 6, "unit_names": ["Ashe"]},
        ],
    }
    detailed = agents.render_state(state, PLAN)
    assert '"main_units":[{"name":"Ashe","star_level":2}]' in detailed
    assert '"active_traits":[{"name":"Inferno"}]' in detailed
    assert '"contesting":["Ashe"]' in detailed
    assert "unit_names" not in detailed
    executor, _ = _executor(lambda q: {})
    compact = executor.payload(state)["state"]
    assert compact["opponents"][0] == {"seat": 1, "hp": 80, "level": 6}
    assert compact["contested_targets"] == {"Ashe": 2}
    assert agents.annotations(LEGAL, state, PLAN)[3].startswith(
        "target unit; contested by 2 opponents"
    )


def test_option_notes_before_rolling_starts_and_without_a_plan():
    plan = dataclasses.replace(PLAN, roll_floors={"4-1": 30}, level_targets={"4-1": 7})
    notes = agents.annotations(NOTE_LEGAL, NOTE_STATE, plan)
    assert notes[3].startswith("plan says save gold")
    assert notes[2].startswith("not needed yet: plan wants level 7 by 4-1")
    nothing = agents.annotations(
        [(7, "End planning")], {**NOTE_STATE, "bench": []}, plan
    )
    assert nothing[7] == "nothing left in the plan; 31g saved"
    bare = agents.annotations(NOTE_LEGAL, NOTE_STATE, None)
    assert bare[0] == "you own 2: a third makes a 2-star; recommended"
    assert 4 not in bare


def test_jev_sees_the_notes_in_its_criteria():
    executor, client = _executor(
        lambda q: {"action": choice("7"), "replan_0": noul(0), "replan_1": noul(0)}
    )
    # The board has open slots, so the first step is a forced AUTO_PLACE
    # (D-63); the second, on the same board, asks Jev.
    assert executor.step(NOTE_STATE, NOTE_LEGAL, "ledger").actions == [6]
    assert not client.calls
    executor.step(NOTE_STATE, NOTE_LEGAL, "ledger")
    criteria = client.calls[0][1]["action"]["criteria"]
    assert criteria["0"].startswith("Buy Ashe (1g) from shop slot 0 (target unit")
    assert criteria["5"].endswith("(manual move; AUTO_PLACE is usually better)")


def test_gold_above_the_interest_cap_is_called_out():
    rich = {**NOTE_STATE, "gold": 92, "bench": [], "board": [{"name": "Rakan"}] * 5}
    plan = dataclasses.replace(PLAN, roll_floors={"4-1": 30}, level_targets={"4-1": 7})
    notes = agents.annotations(NOTE_LEGAL, rich, plan)
    assert notes[2] == (
        "not required yet: plan wants level 7 by 4-1; "
        "92g held: 42g above the 50g interest cap earns nothing"
    )
    assert notes[3].endswith("42g above the 50g interest cap earns nothing")
    assert "ending now wastes 42g above the cap" in notes[7]
    poor = agents.annotations([(2, "Buy 4 XP (4g)")], {**rich, "gold": 52}, plan)
    assert "interest cap" not in poor[2]


def test_the_interest_cap_matches_the_game_data():
    config = json.loads((ROOT / "data" / "config.json").read_text())
    cap = config["interest_per_gold"] * config["interest_cap"]
    assert cap == agents.INTEREST_CAP_GOLD


# --- meta snapshot (D-50) ----------------------------------------------------


def test_meta_snapshot_uses_only_simulator_names_and_reaches_sols_sheet():
    meta = tomllib.loads((PROMPTS / "meta_comps.toml").read_text())
    champions = {
        c["display_name"]
        for c in json.loads((ROOT / "data" / "champions.json").read_text())
    }
    items = {
        i["display_name"]
        for i in json.loads((ROOT / "data" / "items.json").read_text())
    }
    for comp in meta["comp"]:
        assert comp["carry"] in comp["units"] and set(comp["units"]) <= champions
        for unit, built in comp.get("items", {}).items():
            assert unit in champions and set(built) <= items
    sol = (PROMPTS / "cheat_sheet_sol.md").read_text()
    assert f"snapshot {meta['snapshot_date']}" in sol
    assert all(f"- {comp['name']} (" in sol for comp in meta["comp"])
    assert "Meta comps" not in (PROMPTS / "cheat_sheet_jev.json").read_text()


def test_the_primer_is_in_sols_sheet_only():
    sol = (PROMPTS / "cheat_sheet_sol.md").read_text()
    jev = (PROMPTS / "cheat_sheet_jev.json").read_text()
    for heading in ("## Gold and HP rules", "## Strategy primer", "## Utility items"):
        assert heading in sol and heading.removeprefix("## ") not in jev
    # The source file's header comment stays out of the sheet.
    assert "<!--" not in sol and "Hand-kept strategy primer" not in sol


def test_gold_and_hp_rules_come_from_config(monkeypatch):
    build = _build_script()
    real = build.load

    def patched(name):
        data = real(name)
        if name == "config":
            data = {**data, "interest_cap": 4, "stage_base_damage": {"2": 3, "3": 9}}
        return data

    monkeypatch.setattr(build, "load", patched)
    text = "\n".join(build.gold_hp_rules())
    assert "breakpoints are 10, 20, 30, 40." in text and "above 40 earns" in text
    assert "Base damage: stage 2: 3, stage 3: 9." in text


def test_utility_items_come_from_the_native_item_table(monkeypatch):
    build = _build_script()
    lines = build.utility_section()
    assert any(
        line.startswith("- Lesser Champion Duplicator:")
        and "costs 1, 2, 3 only" in line
        for line in lines
    )
    assert any(
        line.startswith("- Golden Item Remover:") and "Reusable" in line
        for line in lines
    )
    monkeypatch.setattr(build, "UTILITY_ITEMS", ("Item Remover", "Item Vanisher"))
    with pytest.raises(ValueError, match="Item Vanisher"):
        build.utility_section()


def test_meta_snapshot_rejects_names_the_simulator_lacks(tmp_path, monkeypatch):
    build = _build_script()
    bad = (
        (PROMPTS / "meta_comps.toml")
        .read_text()
        .replace('carry = "Rengar"', 'carry = "Rengar Prime"', 1)
    )
    (tmp_path / "meta_comps.toml").write_text(bad)
    monkeypatch.setattr(build, "PROMPTS", tmp_path)
    with pytest.raises(ValueError, match="Rengar Prime"):
        build.meta_section()


def test_sim_meta_shows_the_sample_size_and_revision():
    lines = _build_script().sim_meta_section(
        [{"name": "Comp A"}],
        {
            "policy": "Test policy",
            "seeds": [1010, 1011, 1012],
            "git_sha": "abc123",
            "comps": {
                "Comp A": {
                    "avg_place": 3.5,
                    "placement_se": 1.5,
                    "top4": 0.5,
                    "games": 2,
                    "failed": 1,
                }
            },
        },
    )
    assert any(
        "Dev seeds 1010, 1011, 1012" in line and "`abc123`" in line for line in lines
    )
    assert "| Comp A | 3.50 | 1.50 | 50% | 2 | 1 |" in lines
    assert any("rough tiers" in line for line in lines)


# --- minimum round time (D-51) ---------------------------------------------


def _end_now(q):
    return {"action": choice("0"), "replan_0": noul(0.0), "replan_1": noul(0.0)}


def test_end_planning_is_held_until_the_minimum_round_time():
    executor, _ = _executor(_end_now)
    executor.settings = AgentSettings(min_round_s=0.4)
    began = time.monotonic()
    assert executor.step(STATE, LEGAL, "ledger") == StepDecision([0], None)
    assert time.monotonic() - began >= 0.35
    # Later steps in the same round count from its first step, not their own.
    began = time.monotonic()
    executor.step(STATE, LEGAL, "ledger")
    assert time.monotonic() - began < 0.2


def test_a_plan_arriving_during_the_hold_gets_a_fresh_decision():
    executor, _ = _executor(_end_now)
    executor.settings = AgentSettings(min_round_s=5.0)
    later = dataclasses.replace(PLAN, version=2, based_on_round="3-2")
    threading.Timer(0.2, lambda: executor.ledger.write_plan(later, "3-2")).start()
    began = time.monotonic()
    assert executor.step(STATE, LEGAL, "ledger") == StepDecision([], None)
    assert time.monotonic() - began < 2.0


def test_the_hold_never_runs_past_the_round_timer():
    executor, _ = _executor(_end_now)
    executor.settings = AgentSettings(min_round_s=30.0)
    began = time.monotonic()
    executor.step({**STATE, "seconds_left": 1.3}, LEGAL, "ledger")
    assert time.monotonic() - began < 1.0


def test_no_hold_by_default_or_for_other_actions():
    executor, _ = _executor(_end_now)
    began = time.monotonic()
    executor.step(STATE, LEGAL, "ledger")
    buy, _ = _executor(lambda q: {**_end_now(q), "action": choice("3")})
    buy.settings = AgentSettings(min_round_s=5.0)
    assert buy.step(STATE, LEGAL, "ledger") == StepDecision([3], None)
    assert time.monotonic() - began < 0.5


# --- the plan wait moved to the runner (D-72) ------------------------------

ORDINARY = {**STATE, "round": "3-3"}  # no stage start, augment or carousel


def test_executors_end_planning_at_once_even_with_hold_for_plan():
    """The runner holds END_PLANNING (D-72); the executor never waits."""
    executor, _ = _executor(_end_now)
    executor.settings = AgentSettings(hold_for_plan=True)
    began = time.monotonic()
    assert executor.step(STATE, LEGAL, "ledger") == StepDecision([0], None)
    assert time.monotonic() - began < 0.2


@pytest.mark.parametrize(
    ("legal", "index"),
    [
        ([(3, "Reroll shop (2g)"), (0, "End planning")], 0),
        ([(7, "END_PLANNING")], 7),
        ([(0, "Take Infinity Edge from the Lucky Item Chest")], None),
    ],
)
def test_end_index_finds_end_planning_and_never_a_pending_choice(legal, index):
    assert agents._end_index(legal) == index


# --- board snapshots (D-52) ------------------------------------------------

FULL_STATE = {
    **STATE,
    "streak": -3,
    "xp_to_next_level": 4,
    "board": [{"name": "Ashe", "star_level": 2, "items": ["Red Buff"], "hex": [0, 0]}],
    "bench": [None, {"name": "Vi", "star_level": 1, "items": [], "hex": None}],
    "shop": [{"name": "Ashe", "cost": 1, "traits": []}, None],
    "item_bag": ["B.F. Sword"],
    "active_traits": [{"name": "Juggernaut", "count": 2, "breakpoint": 2}],
    "opponents": [{"seat": 1, "hp": 80, "level": 6, "top_traits": []}],
}


def test_the_executor_records_the_board_at_the_start_and_end_of_a_round():
    tracer = Recorder()
    executor, _ = _executor(
        lambda q: {**_end_now(q), "action": choice("3")}, tracer=tracer
    )
    executor.step(FULL_STATE, LEGAL, "ledger")
    executor.step(FULL_STATE, LEGAL, "ledger")
    executor.round_line(FULL_STATE)
    boards = [e.payload for e in tracer.events if e.kind == "board"]
    assert [b["phase"] for b in boards] == ["start", "end"]
    start = boards[0]
    assert start["board"] == [
        {"name": "Ashe", "star": 2, "items": ["Red Buff"], "hex": [0, 0]}
    ]
    assert start["bench"] == [{"name": "Vi", "star": 1, "items": []}]
    assert start["shop"] == ["Ashe (1)", None]
    assert start["traits"] == ["Juggernaut 2/2"] and start["streak"] == -3
    assert start["opponents"] == [{"seat": 1, "hp": 80, "level": 6}]
    # One unit fielded at level 5 with Vi on the bench: AUTO_PLACE is forced
    # first (D-63), then Jev buys.
    forced, bought = [e.payload for e in tracer.events if e.kind == "decision"]
    assert forced["label"] == "AUTO_PLACE" and forced["forced"]
    assert bought["label"] == "Buy Ashe (1g) from shop slot 0"


def test_later_steps_record_the_board_only_when_it_changed():
    tracer = Recorder()
    executor, _ = _executor(
        lambda q: {**_end_now(q), "action": choice("3")}, tracer=tracer
    )
    executor.step(FULL_STATE, LEGAL, "ledger")
    executor.step(FULL_STATE, LEGAL, "ledger")  # same board: nothing new
    executor.step({**FULL_STATE, "gold": 3}, LEGAL, "ledger")
    executor.step({**FULL_STATE, "round": "3-3"}, LEGAL, "ledger")
    boards = [(e.round, e.payload) for e in tracer.events if e.kind == "board"]
    assert [(r, b["phase"]) for r, b in boards] == [
        ("3-2", "start"),
        ("3-2", "step"),
        ("3-3", "start"),
    ]
    assert boards[1][1]["gold"] == 3


def test_board_events_are_valid_trace_events(tmp_path):
    with Tracer(tmp_path, "g") as tracer:
        executor, _ = _executor(_end_now, tracer=tracer)
        executor.step(FULL_STATE, LEGAL, "ledger")
        executor.round_line(FULL_STATE)
        tracer.write_result({"status": "ok", "placement": 1, "rounds_played": 1})
    kinds = [json.loads(line)["kind"] for line in (tmp_path / "trace.jsonl").open()]
    assert kinds.count("board") == 2
    assert "error" not in summarize(tmp_path / "trace.jsonl")


# --- spending, items and Jev's trimmed sheet (D-59) ------------------------

ITEM_STATE = {
    "round": "4-2",
    "gold": 64,
    "hp": 60,
    "level": 7,
    "bench": [None],
    "board": [
        {"name": "Kayle", "star_level": 2, "items": ["B.F. Sword"]},
        {"name": "Yorick", "star_level": 2, "items": []},
        {"name": "Vi", "star_level": 1, "items": []},
    ],
    "item_bag": ["B.F. Sword", "Recurve Bow", "Item Remover"],
    "shop": [{"name": "Ashe", "cost": 1, "traits": []}, None],
}
ITEM_PLAN = dataclasses.replace(
    PLAN,
    roll_floors={"4-1": 30},
    target_units=["Aphelios", "Kayle"],
    carry="Aphelios",
    item_priorities=["Deathblade"],
)
ITEM_LEGAL = [
    (0, "End planning"),
    (1, "Reroll shop (2g)"),
    (2, "Equip B.F. Sword on Kayle** at board (0,7)"),
    (3, "Equip Recurve Bow on Yorick** at board (1,4)"),
    (4, "Equip Item Remover on Kayle** at board (0,7)"),
    (5, "Equip Tiny Champion Duplicator on Vi* at board (2,4)"),
]


def test_gold_above_the_roll_floor_is_marked_for_spending():
    notes = agents.annotations(ITEM_LEGAL, ITEM_STATE, ITEM_PLAN)
    assert notes[1].startswith("34g above the plan's 30g floor: roll")
    assert "34g above the plan's 30g roll floor" in notes[0]
    assert "2 way(s) to equip an item on the board" in notes[0]  # not utility items


def test_low_hp_overrides_the_roll_floor():
    low = {**ITEM_STATE, "hp": 22, "gold": 31}
    notes = agents.annotations(ITEM_LEGAL, low, ITEM_PLAN)
    assert notes[1].startswith("HP 22, below 30: roll down")
    assert "HP 22, below 30, with 31g unspent" in notes[0]


def test_spare_gold_above_fifty_may_roll_before_the_floor_starts():
    early = {**ITEM_STATE, "round": "3-2"}
    assert agents.annotations(ITEM_LEGAL, early, ITEM_PLAN)[1].startswith(
        "no roll floor yet, but gold above 50 is spare"
    )
    poorer = {**early, "gold": 40}
    assert agents.annotations(ITEM_LEGAL, poorer, ITEM_PLAN)[1].startswith(
        "plan says save gold"
    )


def test_equip_notes_name_the_holder_completed_items_and_utility_items():
    notes = agents.annotations(ITEM_LEGAL, ITEM_STATE, ITEM_PLAN)
    # Aphelios isn't fielded, so the first fielded target unit holds items.
    assert agents.item_holder(ITEM_STATE, ITEM_PLAN) == "Kayle"
    # The equip that finishes a priority item is the recommended option (D-66).
    assert notes[2] == (
        "on the item holder; completes Deathblade (a priority item); recommended"
    )
    assert 3 not in notes  # nothing specific to say; the holder is named once
    assert "equip an item on the board (item holder: Kayle)" in notes[0]
    assert notes[4].startswith("returns this unit's items to the bag")
    assert "without a planned transfer" in notes[4]  # executor rule 6
    assert notes[5] == "adds a copy of Vi"


def test_the_holder_falls_back_to_the_strongest_fielded_unit():
    plan = dataclasses.replace(ITEM_PLAN, target_units=["Aphelios"])
    assert agents.item_holder(ITEM_STATE, plan) == "Kayle"  # 2-star with an item
    assert agents.item_holder({**ITEM_STATE, "board": []}, plan) is None


def test_jev_gets_only_the_rules_in_play():
    rules = json.loads((PROMPTS / "cheat_sheet_jev.json").read_text())
    trimmed = agents.rules_in_play(rules, ITEM_STATE, ITEM_PLAN)
    names = {c["name"] for c in trimmed["champions"]}
    assert names == {"Kayle", "Yorick", "Vi", "Ashe", "Aphelios"}
    traits = {t for c in trimmed["champions"] for t in c["traits"]}
    assert {t["name"] for t in trimmed["traits"]} == traits
    assert "Deathblade" in {i["name"] for i in trimmed["items"]}
    assert {i["name"] for i in trimmed["items"]} == {
        "B.F. Sword",
        "Recurve Bow",
        "Deathblade",
    }
    assert set(trimmed["shop_odds"]) == {"7", "8"} and "version" not in trimmed
    assert trimmed["economy"] == rules["economy"]
    assert len(json.dumps(trimmed)) < len(json.dumps(rules)) / 2


# --- D-63: plan wait, housekeeping steps, selling and flag de-duplication ---


def test_open_board_slots_are_filled_without_asking_jev():
    executor, client = _executor(lambda q: {**_end_now(q), "action": choice("3")})
    state = {**STATE, "board": [{"name": "Ashe"}], "bench": [{"name": "Vi"}, None]}
    assert executor.step(state, LEGAL, "ledger") == StepDecision([7])
    assert not client.calls
    # Same board size again (nothing fitted): Jev decides.
    assert executor.step(state, LEGAL, "ledger").actions == [3]
    assert len(client.calls) == 1


def _unit(name, q, r):
    return {"name": name, "star_level": 1, "items": [], "hex": [q, r]}


def test_melee_and_ranged_units_swap_rows_before_the_round_ends():
    # Krug is melee (range 1) in the back; Varus is ranged (range 4) in front.
    state = {
        **ORDINARY,
        "level": 2,
        "actions_left": 10,
        "board": [_unit("Krug", -3, 7), _unit("Varus", -1, 4)],
        "bench": [],
    }
    selects = [
        (0, "End planning"),
        (20, "Select Krug* on board (-3,7) to move it"),
        (21, "Select Varus* on board (-1,4) to move it"),
    ]
    executor, client = _executor(_end_now)
    assert agents.misplaced(state) == ([(-3, 7)], [(-1, 4)])
    assert executor.step(state, selects, "ledger") == StepDecision([20], None)
    moves = [
        (0, "End planning"),
        (30, "Move Krug* to board (0,4)"),
        (31, "Move Krug* to board (-1,4), swapping with Varus*"),
    ]
    assert executor.step(state, moves, "ledger") == StepDecision([31])
    assert len(client.calls) == 1  # the move itself needs no model call
    fixed = {**state, "board": [_unit("Krug", -1, 4), _unit("Varus", -3, 7)]}
    assert agents.misplaced(fixed) == ([], [])
    assert executor.step(fixed, selects, "ledger") == StepDecision([0], None)


def test_a_lone_misplaced_unit_moves_to_a_free_hex_in_its_rows():
    state = {
        **ORDINARY,
        "level": 1,
        "actions_left": 10,
        "board": [_unit("Krug", -3, 7)],
        "bench": [],
    }
    executor, _ = _executor(_end_now)
    select = [(0, "End planning"), (20, "Select Krug* on board (-3,7) to move it")]
    assert executor.step(state, select, "ledger") == StepDecision([20], None)
    moves = [
        (0, "End planning"),
        (30, "Move Krug* to board (-3,6)"),
        (31, "Move Krug* to board (-1,5)"),
        (32, "Move Krug* to board (-2,4)"),
    ]
    assert executor.step(state, moves, "ledger") == StepDecision([32])


BENCH_PLAN = dataclasses.replace(PLAN, target_units=["Ashe"], carry="Ashe")
FULL_BENCH = {
    **NOTE_STATE,
    "bench": [{"name": "Karma"}, {"name": "Vi"}, {"name": "Vi"}, {"name": "Shen"}],
    "board": [{"name": "Ashe"}] * 5,
}
BENCH_LEGAL = [
    (3, "Reroll shop (2g)"),
    (4, "Sell Karma* from bench 0"),
    (5, "Sell Vi* from bench 1"),
    (6, "Sell Shen** from bench 3"),
    (7, "End planning"),
]


def test_units_the_plan_has_no_use_for_are_marked_for_selling():
    notes = agents.annotations(BENCH_LEGAL, FULL_BENCH, BENCH_PLAN)
    # With a full bench, selling clutter is the recommended option (D-66).
    assert notes[4] == "not in the plan: sell, the bench is full; recommended"
    assert notes[5] == "not in the plan"  # a pair: a third Vi makes a 2-star
    assert notes[6] == "not in the plan"  # already a 2-star
    assert notes[3].startswith(
        "bench full: a new shop can only merge copies; sell 1 unit(s) not in the plan first"
    )
    assert "bench full: 1 unit(s) not in the plan to sell" in notes[7]
    roomy = {**FULL_BENCH, "bench": [*FULL_BENCH["bench"], None, None]}
    notes = agents.annotations(BENCH_LEGAL, roomy, BENCH_PLAN)
    assert notes[4] == "not in the plan: sell"
    assert "bench" not in notes[3] and "to sell" not in notes[7]



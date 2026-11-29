"""The scripted seat plays through the adapter (D-17)."""

from collections import Counter

import pytest

from rl.opponents import STRATEGIES
from systft.env.mock import MockEnvironment
from systft.env.tft import TftEnvironment
from systft.runner import run_scripted


class _Trace:
    def __init__(self):
        self.events = []

    def emit(self, event):
        self.events.append(event)


class _ScriptedMock(MockEnvironment):
    """Buys when it can, otherwise ends planning."""

    def scripted_action(self) -> int:
        legal = dict(self.legal_actions())
        return 3 if 3 in legal else min(legal)

    def action_label(self, index: int) -> str:
        return dict(self.legal_actions()).get(index, f"illegal {index}")


def test_run_scripted_emits_one_action_event_per_action():
    trace = _Trace()
    result = run_scripted(_ScriptedMock(), trace, seed=4, game_id="g")
    assert result.placement == 1 and result.game_id == "g"
    actions = [e for e in trace.events if e.kind == "action"]
    assert all(e.payload["applied"] == 1 for e in actions)
    assert all(len(e.payload["indices"]) == 1 for e in actions)
    assert all(e.payload["status"] == "applied" for e in actions)
    per_round = Counter(e.round for e in actions)
    # 1-1 has no shop buy; later rounds buy, then end planning.
    assert per_round["1-1"] == 1 and per_round["2-2"] == 2
    assert result.rounds == 3  # one per planning phase


def test_run_scripted_records_boards_and_labels_like_jevs_executor():
    trace = _Trace()
    run_scripted(_ScriptedMock(), trace, seed=4)
    kinds = [(e.round, e.kind, e.payload.get("phase")) for e in trace.events]
    for round_id in ("1-1", "2-1", "2-2"):
        mine = [k for k in kinds if k[0] == round_id]
        assert mine[0] == (round_id, "board", "start")
        assert mine[-1] == (round_id, "board", "end")
    decisions = [e for e in trace.events if e.kind == "decision"]
    actions = [e for e in trace.events if e.kind == "action"]
    assert [d.payload["action"] for d in decisions] == [
        a.payload["indices"][0] for a in actions
    ]
    assert {d.payload["label"] for d in decisions} >= {"END_PLANNING"}


def test_run_scripted_refuses_a_game_that_never_ends():
    class Stuck(_ScriptedMock):
        def scripted_action(self) -> int:
            return 3 if 3 in dict(self.legal_actions()) else 1

    with pytest.raises(RuntimeError, match="exceeded"):
        run_scripted(Stuck(), _Trace(), seed=0, max_actions=3)


@pytest.mark.parametrize("name", sorted(STRATEGIES))
def test_every_preset_is_a_scripted_seat_strategy(name, monkeypatch):
    seen = []

    def policy(env, *, econ):
        seen.append(econ)
        return lambda obs, mask: env.action_space_helper.end_index

    monkeypatch.setattr("systft.env.tft.scripted_policy", policy)
    env = TftEnvironment(clock_mode="sim", agent_strategy=name.upper())
    assert env.scripted and seen == [STRATEGIES[name]]


def test_unknown_strategy_is_refused():
    with pytest.raises(ValueError, match="expected one of"):
        TftEnvironment(clock_mode="sim", agent_strategy="turbo")


def test_arm_s_config_names_its_strategy_under_seat(monkeypatch):
    seen = []
    monkeypatch.setattr(
        "systft.env.tft.scripted_policy",
        lambda env, *, econ: seen.append(econ) or (lambda obs, mask: 0),
    )
    env = TftEnvironment.from_arm_config(
        {"agent_seats": [0], "seat": {"strategy": "STANDARD"}, "clock": {"mode": "sim"}}
    )
    assert env.scripted and seen == [STRATEGIES["standard"]]
    assert not TftEnvironment.from_arm_config({"clock": {"mode": "sim"}}).scripted


def test_action_label_matches_legal_actions():
    env = TftEnvironment(clock_mode="sim")
    env.reset(5)
    env.act([env._env.action_space_helper.end_index])
    legal = env.legal_actions()
    assert any(label.startswith("AUTO_PLACE — first move") for _, label in legal)
    assert all(env.action_label(index) == label for index, label in legal)


@pytest.mark.slow
def test_scripted_tft_game_reaches_a_placement_with_real_steps():
    """A short real game: every scripted action is its own trace event."""
    env = TftEnvironment(clock_mode="sim", agent_strategy="STANDARD")
    trace = _Trace()
    result = run_scripted(env, trace, seed=1000)
    actions = [e for e in trace.events if e.kind == "action"]
    assert 1 <= result.placement <= 8
    # Rounds count planning phases, as for agent arms; the match also counts 1-1.
    assert result.rounds == len({e.round for e in actions}) == env.rounds_played - 1
    assert len(actions) > result.rounds  # more than one action per round
    assert all(e.seconds_left is not None for e in actions)
    boards = [e for e in trace.events if e.kind == "board"]
    assert {e.payload["phase"] for e in boards} == {"start", "end"}
    assert sum(e.kind == "decision" for e in trace.events) == len(actions)


def test_arm_s2_plays_the_greedy_policy_with_the_standard_plan(monkeypatch):
    seen = []
    monkeypatch.setattr(
        "systft.env.tft.greedy_action_policy",
        lambda env, *, econ: seen.append(econ) or (lambda obs, mask: 0),
    )
    import tomllib
    from pathlib import Path

    config = tomllib.loads(
        (Path(__file__).resolve().parents[1] / "configs" / "arm_s2.toml").read_text()
    )
    env = TftEnvironment.from_arm_config(config)
    assert env.scripted and seen == [STRATEGIES["standard"]]
    with pytest.raises(ValueError, match="expected one of"):
        TftEnvironment(clock_mode="sim", agent_strategy="standard", agent_policy="ppo")

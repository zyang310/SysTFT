"""TFTEnv.step_batch: an ordered batch never spills into the next round."""

import pytest

from engine.clock import SimulatedClock
from engine.loader import load_all
from rl.action import ActionKind
from rl.env import TFTEnv


@pytest.fixture(scope="module")
def data():
    return load_all()


def _first(env: TFTEnv, kind: ActionKind, legal: bool = True) -> int:
    for index, ok in enumerate(env.action_mask()):
        if bool(ok) == legal and env.action_space_helper.decode(index).kind is kind:
            return index
    raise AssertionError(f"no {'legal' if legal else 'illegal'} {kind.name}")


def test_actions_after_end_planning_are_dropped(data):
    env = TFTEnv(data, seed=5)
    env.reset(seed=5)
    env.step(env.action_space_helper.end_index)  # to 1-3, where buying is legal
    buy = _first(env, ActionKind.BUY)
    end = env.action_space_helper.end_index

    _, _, _, _, info = env.step_batch([buy, end, buy])

    assert info["applied"] == 2
    assert info["dropped"] == [buy]
    assert info["round"] == "1-4"


def test_batch_stops_when_the_timer_runs_out(data):
    env = TFTEnv(data, seed=5, clock=SimulatedClock(default_cost=10.0))
    _, info = env.reset(seed=5)
    start_round = info["round"]
    select = _first(env, ActionKind.SELECT)

    _, _, _, _, info = env.step_batch([select] * 5)

    assert info["applied"] == 3
    assert info["dropped"] == [select, select]
    assert info["round"] != start_round


def test_batch_stops_at_an_illegal_action_by_default(data):
    env = TFTEnv(data, seed=5)
    _, info = env.reset(seed=5)
    start_round = info["round"]
    illegal_buy = _first(env, ActionKind.BUY, legal=False)  # 0 gold at 1-2
    end = env.action_space_helper.end_index

    _, _, _, _, info = env.step_batch([illegal_buy, end])

    assert info["illegal_action"] is True
    assert info["applied"] == 1
    assert info["dropped"] == [end]
    assert info["round"] == start_round


def test_batch_can_continue_past_an_illegal_action(data):
    env = TFTEnv(data, seed=5)
    _, info = env.reset(seed=5)
    start_round = info["round"]
    illegal_buy = _first(env, ActionKind.BUY, legal=False)
    end = env.action_space_helper.end_index

    _, _, _, _, info = env.step_batch([illegal_buy, end], stop_on_illegal=False)

    assert info["applied"] == 2
    assert info["dropped"] == []
    assert info["round"] != start_round


def test_batch_sums_reward_across_its_steps(data):
    env = TFTEnv(data, seed=5, invalid_action_penalty=-1.0)
    env.reset(seed=5)
    illegal_buy = _first(env, ActionKind.BUY, legal=False)
    _, reward, _, _, _ = env.step_batch([illegal_buy, illegal_buy], stop_on_illegal=False)
    assert reward == -2.0


def test_empty_batch_is_rejected(data):
    env = TFTEnv(data, seed=5)
    env.reset(seed=5)
    with pytest.raises(ValueError):
        env.step_batch([])

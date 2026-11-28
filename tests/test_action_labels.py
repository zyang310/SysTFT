"""Readable labels for legal actions, for the tool server's numbered list."""

import random

import pytest

from engine.loader import load_all
from rl.action import ActionKind
from rl.env import TFTEnv


@pytest.fixture(scope="module")
def data():
    return load_all()


@pytest.fixture
def env(data):
    env = TFTEnv(data, seed=5)
    env.reset(seed=5)
    env.step(env.action_space_helper.end_index)  # 1-3: gold, a shop and a unit
    return env


def _first(env: TFTEnv, kind: ActionKind) -> int:
    for index, _label in env.legal_actions():
        if env.action_space_helper.decode(index).kind is kind:
            return index
    raise AssertionError(f"no legal {kind.name}")


def test_legal_actions_lists_every_legal_index_with_a_label(env):
    listed = env.legal_actions()
    legal = [i for i, ok in enumerate(env.action_mask()) if ok]
    assert [index for index, _ in listed] == legal
    assert all(isinstance(label, str) and label for _, label in listed)


def test_buy_label_names_the_champion_and_cost(env):
    index = _first(env, ActionKind.BUY)
    slot = env.action_space_helper.decode(index).a
    champion = env.data.champions[env.player.shop.slots[slot]]
    label = env.describe_action(index)
    assert champion.display_name in label
    assert f"{champion.cost}g" in label


def test_sell_label_names_the_unit(env):
    index = _first(env, ActionKind.SELL)
    unit = env.executor.unit_at(env.player, env.action_space_helper.decode(index).a)
    assert unit.name in env.describe_action(index)


def test_place_label_names_the_selected_unit(env):
    select = _first(env, ActionKind.SELECT)
    unit = env.executor.unit_at(env.player, env.action_space_helper.decode(select).a)
    env.step(select)
    place = _first(env, ActionKind.PLACE)
    assert unit.name in env.describe_action(place)


def test_fixed_actions_have_plain_labels(env):
    helper = env.action_space_helper
    assert env.describe_action(helper.end_index) == "End planning"
    assert f"{env.config.reroll_cost}g" in env.describe_action(helper.reroll_index)
    assert f"{env.config.xp_purchase_gold}g" in env.describe_action(helper.buy_xp_index)


@pytest.mark.slow
def test_labels_never_fail_across_a_random_game(data):
    env = TFTEnv(data, seed=11)
    env.reset(seed=11)
    rng = random.Random(11)
    for _ in range(300):
        for _, label in env.legal_actions():
            assert label
        _, _, terminated, _, _ = env.step(env.sample_legal_action(rng))
        if terminated:
            break

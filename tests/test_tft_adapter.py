import json
from dataclasses import asdict

import pytest

from engine.clock import SimulatedClock, WallClock
from engine.loader import load_all
from engine.set18_elderwood import TRAIT_ID
from engine.set18_lucky_chests import LuckyChestOffer, choices_for
from engine.unit import UnitInstance
from rl.action import Action, ActionKind
from systft.agents import annotations
from systft.env.mock import MockEnvironment
from systft.env.tft import TftEnvironment


@pytest.fixture(scope="module")
def data():
    return load_all()


@pytest.fixture
def env(data):
    env = TftEnvironment(clock_mode="sim", data=data)
    env.reset(5)
    return env


def _action(env, label):
    return next(index for index, text in env.legal_actions() if text.startswith(label))


def test_state_and_pass_through_action(env):
    state = env.state()
    assert json.loads(json.dumps(state)) == state
    assert len(state["opponents"]) == 7
    assert env.act([_action(env, "End planning")]).phase_ended
    before = env.state()
    buy = _action(env, "Buy ")
    result = env.act([buy])
    assert result.applied == 1 and not result.illegal
    after = env.state()
    assert after["gold"] < before["gold"]
    assert any(after["bench"])
    assert buy not in dict(env.legal_actions())


def test_combat_observer_gets_the_closed_planning_state_before_combat(env, monkeypatch):
    match = env._env.match
    events = []
    combat = match._combat_phase

    def run_combat(is_pve):
        events.append(("combat", str(match.round_id)))
        return combat(is_pve)

    monkeypatch.setattr(match, "_combat_phase", run_combat)
    with env.observe_combat(
        lambda state, next_round: events.append(
            (state["round"], state["seconds_left"], next_round)
        )
    ):
        env.act([_action(env, "End planning")])
    assert events == [("1-2", 0.0, "1-3"), ("combat", "1-2")]
    assert env._env.before_combat is None


def test_opponent_state_has_active_traits_and_four_main_units(env, data):
    opponent = env._env.match.players[1]
    trait = data.traits[TRAIT_ID]
    lineup = [
        champion for champion in data.champions.values() if TRAIT_ID in champion.traits
    ][: trait.breakpoints[0].count]
    lineup += [c for c in data.champions.values() if c not in lineup][: 5 - len(lineup)]
    cells = sorted(opponent.free_board_hexes)[: len(lineup)]
    for i, (cell, champion) in enumerate(zip(cells, lineup, strict=True)):
        opponent.board[cell] = UnitInstance(
            champion, team=0, position=cell, star_level=2 if i == 0 else 1
        )
    summary = env.state()["opponents"][0]
    assert trait.display_name in {trait["name"] for trait in summary["active_traits"]}
    assert len(summary["main_units"]) == 4
    assert summary["main_units"][0] == {"name": lineup[0].display_name, "star_level": 2}
    assert {champion.display_name for champion in lineup} <= set(summary["unit_names"])


def test_legal_equip_notes_use_the_simulator_recipe(env):
    player = env._env.player
    slot, unit = next((i, unit) for i, unit in enumerate(player.bench) if unit)
    player.add_item("DA_Component_NegatronCloak")
    player.add_item("DA_Component_ChainVest")
    assert env.state()["item_bag_recipes"]["Chain Vest"]["Gargoyle Stoneplate"] == "Negatron Cloak"
    player.equip_from_bag("DA_Component_NegatronCloak", unit)
    legal = env.legal_actions()
    equip = next(
        index
        for index, label in legal
        if label == f"Equip Chain Vest on {unit.name} at bench {slot}"
    )
    assert (
        "→ completes Gargoyle Stoneplate"
        in annotations(legal, env.state(), None)[equip]
    )


def test_auto_place_charges_raw_select_and_place_actions(env):
    env.act([_action(env, "End planning")])
    before = env.state()
    auto = _action(env, "AUTO_PLACE")
    result = env.act([auto])
    assert result.applied == 1 and not result.illegal and not result.phase_ended
    after = env.state()
    moves = len(after["board"]) - len(before["board"])
    assert moves > 0
    assert all(unit["hex"] for unit in after["board"])
    assert after["seconds_left"] == before["seconds_left"] - moves
    assert after["actions_left"] == before["actions_left"] - 2 * moves
    select = _action(env, "Select ")
    env.act([select])
    assert any(label.startswith("Move ") for _, label in env.legal_actions())


@pytest.mark.parametrize("batched", [False, True])
def test_auto_place_previews_the_swap_that_undoes_manual_placement(env, data, batched):
    raw = env._env
    player, space = raw.player, raw.action_space_helper
    player.level = 1
    weak = next(unit for unit in player.bench if unit)
    champion = next(
        c for c in data.champions.values() if c.cost == 1 and c.id != weak.champion.id
    )
    strong = player.grant_champion(champion.id, raw.match.pool, star_level=2)
    cell = sorted(player.free_board_hexes)[0]
    player.move_to_board(player.bench.index(strong), cell)
    select = space.encode(
        Action(ActionKind.SELECT, space.slot_for_bench(player.bench.index(weak)))
    )
    place = space.encode(Action(ActionKind.PLACE, space.slot_for_hex(cell)))
    batches = [[select, place]] if batched else [[select], [place]]
    for batch in batches:
        result = env.act(batch)
        assert result.applied == len(batch) and not result.illegal

    before = env.state()
    index = _action(env, "AUTO_PLACE")
    preview = dict(env.legal_actions())[index]
    assert preview == env.action_label(index)
    assert (
        f"first move fields {strong.name} at ({cell.q},{cell.r}) and benches {weak.name}"
        in preview
    )
    assert "would undo the last manual placement" in preview
    assert env.state() == before

    assert not env.act([index]).illegal
    assert player.board[cell] is strong and weak in player.bench


def test_late_action_drops_rest_of_batch(env):
    select = _action(env, "Select ")
    assert isinstance(env.clock, SimulatedClock)
    env.clock.advance(env.state()["seconds_left"])
    result = env.act([select, select])
    assert result.late and result.phase_ended
    assert result.applied == 1 and result.dropped == [select]


def test_close_defaults_augment_and_advances_round(env):
    for _ in range(3):
        env.act([_action(env, "End planning")])
    offer = env.offers()
    assert offer.kind == "augment"
    assert env.state()["pending_offer"] == asdict(offer)
    assert all(
        choice.index in dict(env.legal_actions()) and choice.description
        for choice in offer.choices
    )
    env.clock.advance(env.state()["seconds_left"])
    result = env.close_round()
    assert result.late and result.phase_ended
    assert env.offers() is None


def test_native_chest_and_elderwood_actions_have_readable_labels(env, data):
    player = env._env.player
    chest = next(iter(data.native_lucky_chests["Chests"]))
    champion = next(iter(data.native_lucky_chests["ChampionTables"]))
    count = data.native_lucky_chests["Chests"][chest]["Count"]
    choices = choices_for(data, chest, champion)[:count]
    player.lucky_chest_offer = LuckyChestOffer(chest, champion, choices)
    labels = [label for _, label in env.legal_actions() if "Lucky Item Chest" in label]
    assert labels == [
        f"Take {data.items[item].display_name} from the Lucky Item Chest"
        for item in choices
    ]
    assert not env.close_round().phase_ended
    assert env.close_round().phase_ended

    player.level = 5
    needed = data.traits[TRAIT_ID].breakpoints[0].count
    elderwood = [
        champion for champion in data.champions.values() if TRAIT_ID in champion.traits
    ][:needed]
    for cell, champion in zip(
        sorted(player.free_board_hexes)[:needed], elderwood, strict=True
    ):
        player.board[cell] = UnitInstance(
            champion, position=cell, registry=player.registry
        )
    index = _action(env, "Move Elderwood Stonebark Tree from (")
    assert not env.act([index]).illegal


def test_wall_paused_overlapping_calls_and_round_transition(data):
    now = [0.0]
    clock = WallClock(now=lambda: now[0])
    env = TftEnvironment(clock_mode="wall-paused", clock=clock, data=data)
    env.reset(5)
    with env.pause_for_model():
        now[0] += 10
        with env.pause_for_model():
            assert env.state()["seconds_left"] == 30
            env.act([_action(env, "End planning")])
            now[0] += 10
            assert env.state()["seconds_left"] == 30
        assert clock.paused
    now[0] += 1
    assert env.state()["seconds_left"] == 29


@pytest.mark.slow
def test_seeded_end_planning_game_has_a_placement(data):
    env = TftEnvironment.from_arm_config({"clock": {"mode": "sim"}}, data=data)
    env.reset(5)
    end = _action(env, "End planning")
    saw_carousel = False
    for _ in range(60):
        offer = env.offers()
        if offer and offer.kind == "carousel":
            saw_carousel = True
            assert all(choice.description for choice in offer.choices)
        if offer is None and end not in dict(env.legal_actions()):
            choice = next(
                index
                for index, text in env.legal_actions()
                if "Lucky Item Chest" in text
            )
            env.act([choice])
        result = env.act([end])
        assert result.phase_ended
        if result.game_over:
            assert saw_carousel and 1 <= result.placement <= 8
            return
    pytest.fail("the seeded game did not finish")


def test_mock_replays_seed_and_spends_gold():
    env = MockEnvironment()
    state = env.reset(4)
    assert state == env.reset(4)
    assert all(item["name"] for item in state["shop"])
    env.act([_action(env, "END_PLANNING")])
    env.act([env.offers().choices[0].index])
    before = env.state()
    env.act([_action(env, "Buy ")])
    after = env.state()
    assert after["gold"] == before["gold"] - before["shop"][0]["cost"]
    assert after["bench"][0]["name"] == before["shop"][0]["name"]


def test_scripted_seat_uses_standard_policy(monkeypatch):
    from rl.opponents import STANDARD

    chosen = []

    def policy(env, *, econ):
        assert econ is STANDARD

        def choose(obs, mask):
            assert mask[env.action_space_helper.end_index]
            chosen.append(env.agent_seat)
            return env.action_space_helper.end_index

        return choose

    monkeypatch.setattr("systft.env.tft.scripted_policy", policy, raising=False)
    env = TftEnvironment.from_arm_config(
        {
            "agent_seats": [2],
            "agent_strategy": "STANDARD",
            "clock": {"mode": "sim"},
        }
    )
    env.reset(5)
    index = env.scripted_action()
    assert chosen == [2]
    assert env.act([index]).phase_ended


def _slow_engine(env, now, seconds):
    """Make the simulator's act and legal-action calls take ``seconds``."""
    raw = env._env
    step_batch, legal = raw.step_batch, raw.legal_actions

    def slow_step_batch(*args, **kwargs):
        now[0] += seconds
        return step_batch(*args, **kwargs)

    def slow_legal():
        now[0] += seconds
        return legal()

    raw.step_batch, raw.legal_actions = slow_step_batch, slow_legal


@pytest.mark.parametrize("mode", ["wall", "wall-paused"])
def test_simulator_compute_time_is_not_charged_to_the_wall_clock(data, mode):
    now = [0.0]
    clock = WallClock(now=lambda: now[0])
    env = TftEnvironment(clock_mode=mode, clock=clock, data=data)
    env.reset(5)
    env.act([_action(env, "End planning")])
    _slow_engine(env, now, 5.0)
    assert env.state()["seconds_left"] == 30
    buy = _action(env, "Buy ")  # legal_actions: 5 s of simulator time
    env.act([buy])  # act: another 5 s
    assert env.state()["seconds_left"] == 30
    assert not clock.paused
    now[0] += 2  # time outside the simulator still counts
    assert env.state()["seconds_left"] == 28
    with env.pause_for_model():
        now[0] += 3  # a model call counts only under wall
    assert env.state()["seconds_left"] == (28 if mode == "wall-paused" else 25)


def test_an_action_after_the_deadline_is_still_late_with_a_slow_simulator(data):
    now = [0.0]
    clock = WallClock(now=lambda: now[0])
    env = TftEnvironment(clock_mode="wall", clock=clock, data=data)
    env.reset(5)
    env.act([_action(env, "End planning")])
    _slow_engine(env, now, 5.0)
    buy = _action(env, "Buy ")
    now[0] += 31
    result = env.act([buy])
    assert result.late and result.phase_ended
    assert env.state()["seconds_left"] == 30  # the next round's clock is fresh

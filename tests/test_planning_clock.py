"""The planning-phase timer: clocks, config, and how TFTEnv enforces it."""

import pytest

from engine.clock import SimulatedClock, WallClock
from engine.economy import RoundId
from engine.loader import _Collector, _parse_planning_timer, load_all
from engine.schema import PlanningTimer
from rl.action import ActionKind
from rl.env import TFTEnv


class FakeTime:
    def __init__(self, t: float = 100.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


@pytest.fixture(scope="module")
def data():
    return load_all()


# -- clocks -----------------------------------------------------------------


def test_simulated_clock_charges_per_action_kind():
    clock = SimulatedClock(action_costs={"BUY": 2.0}, default_cost=1.0)
    clock.start(30.0)
    assert clock.remaining() == 30.0
    clock.charge("BUY")
    clock.charge("REROLL")
    assert clock.remaining() == 27.0
    clock.advance(26.5)
    assert clock.remaining() == pytest.approx(0.5)
    assert not clock.expired
    clock.charge("REROLL")
    assert clock.expired
    assert clock.remaining() == 0.0


def test_simulated_clock_restarts_each_round():
    clock = SimulatedClock(default_cost=10.0)
    clock.start(15.0)
    clock.charge("BUY")
    clock.charge("BUY")
    assert clock.expired
    clock.start(15.0)
    assert clock.remaining() == 15.0


def test_simulated_clock_rejects_negative_time():
    with pytest.raises(ValueError):
        SimulatedClock(default_cost=-1.0)
    clock = SimulatedClock()
    clock.start(10.0)
    with pytest.raises(ValueError):
        clock.advance(-1.0)


def test_wall_clock_counts_real_seconds_and_ignores_action_kind():
    now = FakeTime(100.0)
    clock = WallClock(now=now)
    clock.start(30.0)
    clock.charge("BUY")
    assert clock.remaining() == 30.0
    now.t = 110.0
    assert clock.remaining() == 20.0
    now.t = 130.0
    assert clock.expired
    assert clock.remaining() == 0.0


def test_paused_wall_clock_does_not_count_thinking_time():
    now = FakeTime(100.0)
    clock = WallClock(now=now)
    clock.start(30.0)
    now.t = 105.0
    clock.pause()
    assert clock.paused
    now.t = 200.0
    assert clock.remaining() == 25.0
    clock.resume()
    assert not clock.paused
    now.t = 210.0
    assert clock.remaining() == 15.0


def test_wall_clock_pause_state_is_checked():
    clock = WallClock(now=FakeTime())
    clock.start(30.0)
    with pytest.raises(RuntimeError):
        clock.resume()
    clock.pause()
    with pytest.raises(RuntimeError):
        clock.pause()


def test_starting_a_round_clears_a_pause():
    now = FakeTime(100.0)
    clock = WallClock(now=now)
    clock.start(30.0)
    clock.pause()
    clock.start(30.0)
    assert not clock.paused
    now.t = 110.0
    assert clock.remaining() == 20.0


def test_clock_must_be_started():
    for clock in (SimulatedClock(), WallClock(now=FakeTime())):
        with pytest.raises(RuntimeError):
            clock.remaining()


# -- config -----------------------------------------------------------------


def test_set18_config_has_a_planning_timer(data):
    timer = data.config.planning_timer
    assert timer.seconds_for(RoundId(2, 1)) == 30.0
    assert any("planning_timer" in note for note in data.config.unverified)


def test_planning_timer_overrides_by_round():
    timer = PlanningTimer(default_seconds=30.0, overrides={"2-1": 45.0})
    assert timer.seconds_for(RoundId(2, 1)) == 45.0
    assert timer.seconds_for(RoundId(2, 2)) == 30.0


@pytest.mark.parametrize(
    "raw",
    [
        {"default_seconds": 0},
        {"default_seconds": "30"},
        {"default_seconds": 30, "overrides": {"2-1": -5}},
        {"default_seconds": 30, "overrides": {"two-one": 40}},
        [30],
    ],
)
def test_planning_timer_parser_rejects_bad_values(raw):
    collector = _Collector()
    _parse_planning_timer(raw, collector)
    assert collector.problems


def test_planning_timer_absent_means_default():
    collector = _Collector()
    assert _parse_planning_timer(None, collector) == PlanningTimer()
    assert not collector.problems


# -- env enforcement --------------------------------------------------------


def _non_ending_action(env: TFTEnv) -> int:
    mask = env.action_mask()
    for index, legal in enumerate(mask):
        if legal and index != env.action_space_helper.end_index:
            return index
    raise AssertionError("no legal action other than END_PLANNING")


def test_untimed_env_reports_no_clock(data):
    env = TFTEnv(data, seed=5)
    _, info = env.reset(seed=5)
    assert env.seconds_left is None
    assert info["seconds_left"] is None


def test_simulated_clock_ends_the_round_when_time_runs_out(data):
    clock = SimulatedClock(default_cost=10.0)
    env = TFTEnv(data, seed=5, clock=clock)
    _, info = env.reset(seed=5)
    budget = data.config.planning_timer.seconds_for(env.match.round_id)
    assert info["seconds_left"] == budget

    start_round = info["round"]
    steps_allowed = int(budget // 10.0)
    for i in range(steps_allowed - 1):
        _, _, _, _, info = env.step(_non_ending_action(env))
        assert info["round"] == start_round
        assert info["seconds_left"] == budget - 10.0 * (i + 1)
    _, _, _, _, info = env.step(_non_ending_action(env))
    assert info["round"] != start_round
    assert info["seconds_left"] == data.config.planning_timer.seconds_for(env.match.round_id)


def _gold_spending_action(env: TFTEnv) -> int:
    spenders = {ActionKind.BUY, ActionKind.REROLL, ActionKind.BUY_XP}
    for index, legal in enumerate(env.action_mask()):
        if legal and env.action_space_helper.decode(index).kind in spenders:
            return index
    raise AssertionError("no legal gold-spending action")


def _seat_snapshot(env: TFTEnv) -> tuple:
    player = env.player
    return (
        str(env.match.round_id),
        player.gold,
        player.hp,
        player.level,
        player.xp,
        sorted(u.name for u in player.all_units),
    )


def test_wall_clock_rejects_an_action_that_arrives_late(data):
    # A late action must leave the seat exactly as ending planning would.
    # Both envs skip 1-2, where the seat has no gold to spend.
    ended = TFTEnv(data, seed=5)
    ended.reset(seed=5)
    ended.step(ended.action_space_helper.end_index)
    ended.step(ended.action_space_helper.end_index)

    now = FakeTime(1000.0)
    late = TFTEnv(data, seed=5, clock=WallClock(now=now))
    late.reset(seed=5)
    _, _, _, _, info = late.step(late.action_space_helper.end_index)
    start_round = info["round"]
    action = _gold_spending_action(late)
    now.t += 31.0
    _, _, _, _, info = late.step(action)

    assert info["late_action"] is True
    assert info["round"] != start_round
    assert _seat_snapshot(late) == _seat_snapshot(ended)


def test_on_time_action_is_not_late(data):
    now = FakeTime(1000.0)
    env = TFTEnv(data, seed=5, clock=WallClock(now=now))
    env.reset(seed=5)
    now.t += 5.0
    _, _, _, _, info = env.step(_non_ending_action(env))
    assert info["late_action"] is False
    assert info["seconds_left"] == pytest.approx(25.0)

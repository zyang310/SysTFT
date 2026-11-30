"""Several agent seats in one TFT game (env/multi-seat)."""

import threading

import pytest

from engine.loader import load_all
from systft.agents import ScriptedExecutor, StepDecision
from systft.env.multi import Lobby, LobbyAborted
from systft.env.tft import TftEnvironment
from systft.ledger import Ledger, Plan
from systft.runner import SeatAgents, run_game, run_lobby

PLAN = Plan(1, "", {}, {}, [], None, [], [], "scripted")


@pytest.fixture(scope="module")
def data():
    return load_all()


class _Trace:
    def __init__(self):
        self.events = []
        self._lock = threading.Lock()

    def emit(self, event):
        with self._lock:
            self.events.append(event)


class FirstChoicePlanner:
    def pick(self, offer, state, ledger_text):
        return offer.choices[0].index

    def plan(self, state, ledger_text):
        return PLAN


class StrategyExecutor:
    """Plays the seat's scripted strategy one action per step."""

    def __init__(self, view):
        self.view = view

    def step(self, state, legal, ledger_text):
        return StepDecision([self.view.scripted_action()])

    def round_line(self, state):
        return f"HP {state['hp']}"


def _end(view):
    return next(
        i
        for i, label in view.legal_actions()
        if label.replace("_", " ").casefold() == "end planning"
    )


def _seats(views, executor):
    return {
        seat: SeatAgents(FirstChoicePlanner(), executor(view), Ledger(""), _Trace())
        for seat, view in views.items()
    }


def test_seats_are_validated(data):
    with pytest.raises(ValueError, match="distinct"):
        Lobby([1, 1], clock_mode="sim", data=data)
    with pytest.raises(ValueError, match="0..7"):
        Lobby([8], clock_mode="sim", data=data)
    with pytest.raises(ValueError, match="unknown clock mode"):
        Lobby([0], clock_mode="turbo", data=data)


def test_from_arm_config_reads_agent_seats_and_clock(data):
    lobby = Lobby.from_arm_config(
        {"agent_seats": [0, 5], "clock": {"mode": "sim"}}, data=data
    )
    assert sorted(lobby.views) == [0, 5]
    assert lobby.views[0].clock is not lobby.views[5].clock


def test_one_seat_lobby_observes_the_same_combat_boundary(data):
    lobby = Lobby([2], clock_mode="sim", data=data)
    lobby.reset(5)
    view = lobby.views[2]
    seen = []
    with view.observe_combat(lambda state, upcoming: seen.append((state["round"], upcoming))):
        view.act([_end(view)])
    assert seen == [("1-2", "1-3")]


def test_round_waits_for_every_seat_and_each_seat_has_its_own_clock(data):
    lobby = Lobby([0, 3], clock_mode="sim", data=data)
    lobby.reset(5)
    a, b = lobby.views[0], lobby.views[3]
    assert a.ready and b.ready
    assert b.state()["seat"] == 3 and a.state()["seat"] == 0
    a.act([_end(a)])
    b.act([_end(b)])  # the first round has no shop
    start = a.state()["round"]

    buy = next(i for i, label in a.legal_actions() if label.startswith("Buy "))
    a.act([buy])
    assert a.state()["seconds_left"] < b.state()["seconds_left"]  # own clocks

    assert a.act([_end(a)]).phase_ended
    assert not a.ready and b.ready  # seat 0 waits for seat 3
    assert not a.wait_ready(timeout=0.01)
    assert a.state()["round"] == start == b.state()["round"]

    assert b.act([_end(b)]).phase_ended
    assert a.ready and b.ready
    assert a.state()["round"] != start  # the round advanced for both
    assert a.state()["round"] == b.state()["round"]
    assert a.state()["seconds_left"] == b.state()["seconds_left"]


def test_a_waiting_seat_blocks_until_the_last_seat_ends_planning(data):
    lobby = Lobby([1, 2], clock_mode="sim", data=data)
    lobby.reset(5)
    a, b = lobby.views[1], lobby.views[2]
    a.act([_end(a)])
    acted = threading.Event()

    def next_round():
        a.legal_actions()  # blocks until seat 2 ends planning
        acted.set()

    thread = threading.Thread(target=next_round)
    thread.start()
    assert not acted.wait(0.2)
    b.act([_end(b)])
    assert acted.wait(5)
    thread.join()


def test_seat_reset_must_match_the_lobby_seed(data):
    lobby = Lobby([0, 1], clock_mode="sim", data=data)
    lobby.reset(5)
    assert lobby.views[0].reset(5)["round"]
    with pytest.raises(RuntimeError, match="seed 6"):
        lobby.views[0].reset(6)


def test_a_failing_seat_aborts_the_lobby_instead_of_hanging(data):
    lobby = Lobby([0, 1], clock_mode="sim", data=data)

    class Broken:
        def step(self, state, legal, ledger_text):
            raise RuntimeError("model client exploded")

        def round_line(self, state):
            return ""

    seats = _seats(
        lobby.views,
        lambda view: (
            Broken() if view.seat == 1 else ScriptedExecutor(StepDecision([]), "line")
        ),
    )
    with pytest.raises(RuntimeError, match="exploded"):
        run_lobby(lobby, seats, 5)
    with pytest.raises(LobbyAborted):
        lobby.views[0].wait_ready()


def test_run_lobby_needs_agents_for_exactly_the_lobby_seats(data):
    lobby = Lobby([0, 1], clock_mode="sim", data=data)
    seats = _seats({0: lobby.views[0]}, lambda view: StrategyExecutor(view))
    with pytest.raises(ValueError, match="lobby has"):
        run_lobby(lobby, seats, 5)


def _end_executor(view):
    class End:
        def step(self, state, legal, ledger_text):
            return StepDecision([_end(view)] if legal else [])

        def round_line(self, state):
            return f"HP {state['hp']}"

    return End()


@pytest.mark.slow
def test_one_seat_lobby_plays_the_same_game_as_the_single_seat_adapter(data):
    """With one agent seat the lobby keeps TFTEnv's planning order exactly."""

    single = TftEnvironment(clock_mode="sim", data=data, agent_seat=2)
    single_trace, single_ledger = _Trace(), Ledger("")
    single_result = run_game(
        single,
        FirstChoicePlanner(),
        _end_executor(single),
        single_ledger,
        single_trace,
        11,
    )
    lobby = Lobby([2], clock_mode="sim", data=data)
    seats = _seats(lobby.views, _end_executor)
    results = run_lobby(lobby, seats, 11)
    assert results[2].placement == single_result.placement
    assert results[2].rounds == single_result.rounds
    # Same game: every seat ends on the same HP in the same round. (The lobby
    # also finalises the scripted survivors' placements; TFTEnv stops early.)
    single_match = single._env.match
    assert [p.hp for p in lobby.match.players] == [p.hp for p in single_match.players]
    assert lobby.match.round_id == single_match.round_id
    lobby_trace = seats[2].tracer
    assert [e.round for e in lobby_trace.events if e.kind == "action"] == [
        e.round for e in single_trace.events if e.kind == "action"
    ]
    # Round lines carry HP after each fight, so the games match round by round.
    assert seats[2].ledger.render() == single_ledger.render()


def test_eight_seats_advance_together_round_by_round(data):
    lobby = Lobby(range(8), clock_mode="sim", data=data)
    lobby.reset(9)
    views = [lobby.views[seat] for seat in range(8)]
    end = views[0]._env.action_space_helper.end_index
    seen = []
    for _ in range(3):
        rounds = {view.state()["round"] for view in views}
        assert len(rounds) == 1 and all(view.ready for view in views)
        seen.append(rounds.pop())
        for i, view in enumerate(views):
            assert view.act([end]).phase_ended
            # Seats that ended wait; the round only moves on the last one.
            assert all(not v.ready for v in views[: i + 1]) or i == 7
    assert len(set(seen)) == 3
    assert len({id(view.clock) for view in views}) == 8


@pytest.mark.slow
@pytest.mark.parametrize("seats", [[0, 4]])
def test_lobby_games_reach_a_placement_for_every_agent_seat(data, seats):
    lobby = Lobby(
        seats, clock_mode="sim", data=data, strategies=dict.fromkeys(seats, "standard")
    )
    agents = _seats(lobby.views, StrategyExecutor)
    results = run_lobby(lobby, agents, 1000, game_id="lobby")
    placements = {seat: result.placement for seat, result in results.items()}
    assert set(placements) == set(seats)
    assert all(1 <= p <= 8 for p in placements.values())
    assert len(set(placements.values())) == len(seats)  # no shared placement
    assert placements == {s: lobby.match.placements[s] for s in seats}
    for seat in seats:
        events = agents[seat].tracer.events
        assert {e.game_id for e in events} == {f"lobby-seat{seat}"}
        assert sum(e.kind == "action" for e in events) > results[seat].rounds
        assert agents[seat].ledger.render()  # one round line per round


def test_carousel_draft_takes_agent_seats_one_at_a_time_in_hp_order(data):
    lobby = Lobby([0, 1], clock_mode="sim", data=data)
    lobby.reset(5)
    views = [lobby.views[0], lobby.views[1]]
    end = views[0]._env.action_space_helper.end_index
    while not lobby.drafting:
        for view in views:
            view.act([end])
    match = lobby.match
    queue = [seat for seat in match._realm_queue if seat in (0, 1)]
    first, second = (lobby.views[seat] for seat in queue)
    assert first.ready and first.offers().kind == "carousel"
    assert not second.ready and second.offers() is None
    # Seats with lower HP (or the same HP and a lower seat) pick first.
    hp = {seat: match.players[seat].hp for seat in queue}
    assert (hp[queue[0]], queue[0]) < (hp[queue[1]], queue[1])

    assert not first.act([first.offers().choices[0].index]).phase_ended
    assert second.ready and second.offers().kind == "carousel"
    assert not first.ready  # waits for the draft to finish
    second.act([second.offers().choices[0].index])
    assert not lobby.drafting and first.ready and second.ready
    assert first.offers() is None and len(first.state()["bench"]) > 0
    round_id = first.state()["round"]
    first.act([end])
    second.act([end])
    assert first.state()["round"] != round_id


def test_a_seat_whose_clock_runs_out_before_its_carousel_turn_takes_the_first_offering(
    data,
):
    lobby = Lobby([0, 1], clock_mode="sim", data=data)
    lobby.reset(5)
    end = lobby.views[0]._env.action_space_helper.end_index
    while not lobby.drafting:
        for seat in (0, 1):
            lobby.views[seat].act([end])
    queue = [seat for seat in lobby.match._realm_queue if seat in (0, 1)]
    first, second = (lobby.views[seat] for seat in queue)
    second._env.clock.advance(60)  # its clock runs out while it waits
    assert second.state()["seconds_left"] <= 0
    assert not second.wait_ready(timeout=0.01)
    bench = lobby.match.players[second.seat].bench
    before = sum(1 for unit in bench if unit)
    first.act([first.offers().choices[0].index])
    # The runner's one closing action is late, so the offer is taken for it.
    result = second.close_round()
    assert result.late and result.phase_ended
    assert sum(1 for unit in lobby.match.players[second.seat].bench if unit) > before
    assert not lobby.drafting and first.ready and not second.ready


def test_all_external_seats_get_their_snapshot_before_combat(data, monkeypatch):
    from contextlib import ExitStack

    lobby = Lobby([0, 1], clock_mode="sim", data=data)
    lobby.reset(5)
    snapshots = []
    fight = lobby.match._combat_phase

    def combat(pve):
        assert snapshots == [(0, "1-2", "1-3"), (1, "1-2", "1-3")]
        return fight(pve)

    def snapshot(state, upcoming):
        snapshots.append((state["seat"], state["round"], upcoming))

    monkeypatch.setattr(lobby.match, "_combat_phase", combat)
    with ExitStack() as stack:
        for view in lobby.views.values():
            stack.enter_context(view.observe_combat(snapshot))
        for view in lobby.views.values():
            view.act([_end(view)])


def test_waiting_for_simulator_access_is_free_on_wall_clock(data):
    from engine.clock import WallClock

    paused = threading.Event()
    now = [0.0]

    class Clock(WallClock):
        def pause(self):
            super().pause()
            paused.set()

    clock = Clock(lambda: now[0])
    lobby = Lobby([0, 1], data=data, clocks={1: clock})
    lobby.reset(5)
    view = lobby.views[1]
    before = view.state()["seconds_left"]
    remaining = []
    with lobby.lock:
        thread = threading.Thread(target=lambda: remaining.append(view.state()["seconds_left"]))
        thread.start()
        assert paused.wait(5)
        now[0] += 10
    thread.join(5)
    assert remaining == [before]


def test_mask_previews_match_uncached_at_shared_pool_and_carousel_boundaries(data):
    lobby = Lobby([0, 1], clock_mode="sim", data=data)
    lobby.reset(5)

    def check(view):
        env = view._env
        executor = env.executor
        assert executor.legal_mask(env.player, lobby.match.pool) == executor._legal_mask(
            env.player, lobby.match.pool
        )

    first, second = lobby.views.values()
    end = first._env.action_space_helper.end_index
    first.act([end])
    second.act([end])
    buy = next(i for i, label in first.legal_actions() if label.startswith("Buy "))
    first.act([buy])
    check(first)
    check(second)
    while not lobby.drafting:
        first.act([end])
        second.act([end])
    for seat in list(lobby.match._realm_queue):
        if seat in lobby.views:
            view = lobby.views[seat]
            check(view)
            view.act([view.offers().choices[0].index])
    check(first)

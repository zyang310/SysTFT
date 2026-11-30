"""Several external seats in one TFT match, each with its own planning clock.

``TftEnvironment`` times one seat while the match plans the other seven one
after another, instantly. A ``Lobby`` holds one ``Match`` with up to eight
external seats. Every external seat's planning phase opens at the same time,
on its own clock, and the round's fight runs once the last of them ends
planning. Scripted ``rl.opponents`` seats fill the rest.

Each external seat is driven through a ``SeatEnvironment``, which is a
``TftEnvironment`` (same state, labels, AUTO_PLACE and clock handling) bound to
that seat's view of the shared match. One lock serialises every read and
action on the match, so seats think concurrently but act one batch at a time.

**Planning order.** The engine plans seats in seat order and the shared pool
makes that order observable. A round runs setup (shop, augment offer) for
every seat in order, with scripted seats before the last external seat also
planning then, pauses while the external seats act, and resumes the scripted
seats after the last external seat once they all finish. With one external
seat this is exactly ``TFTEnv``'s order.

**Carousel.** The draft is sequential in HP order. An external seat's clock
starts with the round; it waits (not ready) until its turn, picks with an
action, and waits again until the draft has finished and its shop is rolled.
A seat whose phase has already closed when its turn comes takes the first
legal offering, as a pending pick at timeout does in ``TFTEnv``.
"""

from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from threading import Condition, RLock
from typing import Any

from engine.clock import PlanningClock
from engine.loader import load_all
from engine.match import Match
from engine.player import IllegalAction
from engine.schema import GameData
from rl.env import TFTEnv, _AgentSeat
from rl.opponents import default_opponent
from systft.env.base import ActResult, GameState, LegalAction, Offer
from systft.env.tft import ClockMode, TftEnvironment, make_clock


class LobbyAborted(RuntimeError):
    """Another seat failed, so this seat's game cannot continue."""


class _SeatEnv(TFTEnv):
    """One external seat's TFTEnv over a match it shares with other seats.

    ``TFTEnv.step`` advances the whole match when its seat ends planning. Here
    the seat only closes its own phase; the lobby advances the round once
    every external seat has closed.
    """

    def __init__(self, lobby: "Lobby", data: GameData, seat: int, clock) -> None:
        super().__init__(data, agent_seat=seat, clock=clock, info_mask=False)
        self.lobby = lobby
        self.phase_open = False

    def _begin_planning(self) -> None:
        pass  # the lobby opens every seat's phase together

    def _start_realm_agent_planning(self) -> None:
        self.lobby._resume_draft()

    def _advance_round(self) -> float:
        self.lobby._close_phase(self)
        return 0.0


class Lobby:
    """One match with several external seats (D-17 seats fill the rest)."""

    def __init__(
        self,
        seats: Sequence[int],
        *,
        clock_mode: ClockMode = "wall",
        clocks: Mapping[int, PlanningClock] | None = None,
        default_cost: float = 0.5,
        action_costs: Mapping[str, float] | None = None,
        data: GameData | None = None,
        opponent_factory: Callable[[int], Any] | None = None,
        strategies: Mapping[int, str] | None = None,
    ) -> None:
        self.data = data or load_all()
        players = self.data.config.round_structure.players
        self.seats = sorted(set(seats))
        if not self.seats or len(self.seats) != len(seats):
            raise ValueError("give one or more distinct seats")
        if not all(0 <= seat < players for seat in self.seats):
            raise ValueError(f"seats must be 0..{players - 1}")
        self.lock = RLock()
        self._changed = Condition(self.lock)
        self.opponent_factory = opponent_factory or default_opponent
        self.match: Match | None = None
        self.seed: int | None = None
        self.drafting = False
        self.error: BaseException | None = None
        self._phase_seats: list[_SeatEnv] = []
        self._realm = False
        self._pve = False

        clocks = clocks or {}
        self._envs: dict[int, _SeatEnv] = {}
        self.views: dict[int, SeatEnvironment] = {}
        for seat in self.seats:
            clock = make_clock(
                clock_mode,
                clocks.get(seat),
                default_cost=default_cost,
                action_costs=action_costs,
            )
            env = _SeatEnv(self, self.data, seat, clock)
            self._envs[seat] = env
            self.views[seat] = SeatEnvironment(self, env, clock_mode)
        for seat, name in (strategies or {}).items():
            self.views[seat].use_strategy(name)

    @classmethod
    def from_arm_config(cls, config: Mapping, **kwargs) -> "Lobby":
        """Build from an arm TOML; ``agent_seats`` may list up to eight seats."""
        clock = config.get("clock", {})
        sim = clock.get("sim", {})
        return cls(
            config.get("agent_seats", [0]),
            clock_mode=clock.get("mode", "wall"),
            default_cost=sim.get("default_cost", 0.5),
            action_costs=sim.get("action_costs"),
            **kwargs,
        )

    # -- game flow (callers hold self.lock) --------------------------------

    def reset(self, seed: int) -> None:
        with self.lock:
            first = self._envs[self.seats[0]]
            policies = [
                _AgentSeat() if i in self._envs else self.opponent_factory(i)
                for i in range(first.n_players)
            ]
            match = Match(self.data, policies, seed=seed, registry=first.registry)
            for env in self._envs.values():
                policies[env.agent_seat].external_policy = env._external_policy
                env.match = match
                env.executor.wisp_match = (
                    match if env.action_space_helper.natural_wisps else None
                )
                env.executor.reset()
                env.phase_open = False
                env._pending_realm = False
                env._realm_agent_planning_started = False
                env._episode_reward = 0.0
            for view in self.views.values():
                view._new_game()
            self.match, self.seed, self.error = match, seed, None
            self.drafting = False
            self._begin_round()

    @property
    def over(self) -> bool:
        match = self.match
        return match is not None and (
            match.finished or not any(env.player.alive for env in self._envs.values())
        )

    def _begin_round(self) -> None:
        match = self.match
        while not self.over:
            if match.is_encounter_round:
                match._resolve_opening_encounter()
                continue
            alive = [env for env in self._envs.values() if env.player.alive]
            ids = frozenset(env.agent_seat for env in alive)
            self._phase_seats = alive
            self._realm = match.is_realm_round
            self._pve = not self._realm and match.structure.is_pve(
                match.round_id.stage, match.round_id.round
            )
            for env in alive:
                env._pending_realm = self._realm
                env._realm_agent_planning_started = False
                env._pending_pve = self._pve
            if not self._realm:
                match._planning_phase(
                    self._pve,
                    pause_after_player_id=alive[-1].agent_seat,
                    hold_player_ids=ids,
                )
                for env in alive:
                    if env.executor.wisp_match is not None:
                        match.offer_natural_wisp(env.player)
            self._open_phases(alive)
            if self._realm:
                self.drafting = True
                self._resume_draft(start=True)
            break
        if self.over:
            match._finalise_placements()
        self._changed.notify_all()

    def _open_phases(self, envs: list[_SeatEnv]) -> None:
        seconds = self.data.config.planning_timer.seconds_for(self.match.round_id)
        for env in envs:
            env.executor.reset()
            env.actions_left = env.max_actions_per_round
            env.phase_open = True
            view = self.views[env.agent_seat]
            with view._clock_lock:
                env.clock.start(seconds)
                view._restore_pause()

    def _resume_draft(self, *, start: bool = False) -> None:
        """Run the carousel until an open external seat must pick, or it ends."""
        if not self.drafting:
            return
        match = self.match
        paused = match._realm_phase() if start else match.resume_realm()
        while paused:
            env = self._envs[match._realm_queue[0]]
            if env.phase_open:
                self._changed.notify_all()
                return  # its pick is an action
            env.player.pick_offering(_first_offering(env.player))
            paused = match.resume_realm()
        self.drafting = False
        seats = self._phase_seats
        match._planning_phase(
            False,
            pause_after_player_id=seats[-1].agent_seat,
            hold_player_ids=frozenset(env.agent_seat for env in seats),
        )
        for env in seats:
            env._realm_agent_planning_started = True
        self._changed.notify_all()

    def _close_phase(self, env: _SeatEnv) -> None:
        """One seat ended planning: settle its picks, then maybe fight."""
        match = self.match
        player = env.player
        # TFT does not allow declining a pick (TFTEnv._advance_round).
        offering = _first_offering(player) if player.has_pending_offering else None
        if player.has_pending_augment:
            player.pick_augment(0, match.pool)
        if offering is not None:
            player.pick_offering(offering)
        match._resolve_lucky_chest(player)
        env.phase_open = False
        env._planning_phases += 1
        if self.drafting:
            self._resume_draft()
        if not any(seat.phase_open for seat in self._phase_seats):
            self._finish_round()
            self._begin_round()
        self._changed.notify_all()

    def _finish_round(self) -> None:
        match = self.match
        seats = self._phase_seats
        for env in seats:
            match.close_wisp_planning(env.player, reason="external_complete")
        # Scripted seats after the last external seat plan now, as in TFTEnv.
        match._planning_phase(
            False if self._realm else self._pve,
            start_after_player_id=seats[-1].agent_seat,
        )
        if self._realm:
            for player in match.living_players:
                player.award_income(match.round_id)
        else:
            # All seats have closed planning. Their runners cannot start the
            # next phase until this lock is released. Each callback submits
            # its own planner future and returns before the fight starts.
            for env in seats:
                if env.before_combat is not None:
                    env.before_combat()
            reports = match._combat_phase(self._pve)
            match._resolution_phase(reports)
        match.expire_wisp_rewards(match.round_id, reason="round_complete")
        match.rounds_played += 1
        match.round_id = match.round_id.next(
            match.structure.rounds_in_stage(match.round_id.stage)
        )
        for env in seats:
            env._last_hp = env.player.hp
            env._pending_realm = False

    # -- coordination -------------------------------------------------------

    def abort(self, error: BaseException) -> None:
        """Wake every waiting seat with LobbyAborted."""
        with self.lock:
            self.error = error
            self._changed.notify_all()

    def wait_ready(self, env: _SeatEnv, timeout: float | None = None) -> bool:
        """Block until the seat may act or its game is over."""
        with self.views[env.agent_seat]._match_access():
            ok = self._changed.wait_for(
                lambda: self.error is not None or self._ready(env) or self._done(env),
                timeout,
            )
            if self.error is not None:
                raise LobbyAborted(f"seat {env.agent_seat}: {self.error}")
            return ok

    def _ready(self, env: _SeatEnv) -> bool:
        return env.phase_open and (not self.drafting or env.player.has_pending_offering)

    def _done(self, env: _SeatEnv) -> bool:
        return self.match is not None and (self.over or not env.player.alive)


def _first_offering(player) -> int:
    choice = next(
        (i for i in range(len(player.realm_offer)) if player.can_pick_offering(i)),
        None,
    )
    if choice is None:
        raise IllegalAction(f"seat {player.player_id}: no legal offering can be picked")
    return choice


class SeatEnvironment(TftEnvironment):
    """The ``Environment`` for one external seat of a ``Lobby``.

    ``legal_actions`` and ``act`` wait until the seat may act (its phase is
    open and, in a carousel, its turn has come). ``wait_ready`` lets the
    runner wait for the next phase before writing its round line.
    """

    def __init__(self, lobby: Lobby, env: _SeatEnv, clock_mode: ClockMode) -> None:
        self.lobby = lobby
        self.seat = env.agent_seat
        self._attach(env, clock_mode)

    def action_label(self, index: int) -> str:
        with self._match_access():
            return super().action_label(index)

    def _new_game(self) -> None:
        self._clock_epoch += 1
        self._clock_holds = 0
        self._last_manual_placement = None

    def reset(self, seed: int) -> GameState:
        """The lobby resets the match; a seat only checks it is the same game."""
        if self.lobby.seed != seed:
            raise RuntimeError(f"reset the lobby with seed {seed} before its seats")
        return self.state()

    def wait_ready(self, timeout: float | None = None) -> bool:
        return self.lobby.wait_ready(self._env, timeout)

    @property
    def ready(self) -> bool:
        with self._match_access():
            return self.lobby._ready(self._env)

    @property
    def lock(self):
        return self.lobby.lock

    @contextmanager
    def _match_access(self):
        lock = self.lobby.lock
        if not lock.acquire(blocking=False):
            # Waiting for simulator access consumes no planning time. Clock
            # holds use a seat-local lock so they can start before acquisition.
            with self._simulator_time():
                lock.acquire()
        try:
            yield
        finally:
            lock.release()

    @property
    def placement(self) -> int | None:
        with self._match_access():
            return self._env.player.placement

    @property
    def done(self) -> bool:
        with self._match_access():
            return self.lobby._done(self._env)

    def state(self) -> GameState:
        with self._match_access():
            state = super().state()
            state["seat"] = self.seat
            return state

    def offers(self) -> Offer | None:
        with self._match_access():
            return super().offers() if self.lobby._ready(self._env) else None

    def legal_actions(self) -> list[LegalAction]:
        self.wait_ready()
        with self._match_access():
            return super().legal_actions()

    def act(self, indices: list[int]) -> ActResult:
        self.wait_ready()
        with self._match_access():
            result = super().act(indices)
            if result.game_over and result.placement is None:
                # Another seat's action can end this seat's game.
                result = replace(result, placement=self._env.player.placement)
            return result

    def close_round(self) -> ActResult:
        self.wait_ready()
        with self._match_access():
            return super().close_round()

    def scripted_action(self) -> int:
        self.wait_ready()
        with self._match_access():
            return super().scripted_action()

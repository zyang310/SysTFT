"""Gymnasium environment wrapping one seat of a :class:`~engine.match.Match`.

The agent plays one seat; the other seats run :mod:`rl.opponents` policies
(doc 03 sec 3). One ``step`` is one *planning-phase action*, not one round --
the planning phase behaves as a short sub-episode that ends when the agent
picks ``END_PLANNING`` or exhausts its action budget, at which point the
environment advances the whole match by a round before returning control
(doc 03 sec 3.2).

Reward is sparse and terminal by default: ``(9 - placement) / 8`` at game end,
nothing in between. Doc 03 sec 3.3 recommends starting without shaping because
shaping is easy to get subtly wrong; optional shaping is available behind
``reward_shaping=True`` and stays small relative to the terminal reward.

The environment drives ``Match`` one round at a time rather than calling
``Match.run()``, so the agent's planning phase can be interleaved.
"""

from __future__ import annotations

import random
from typing import Any, Callable, Sequence

import gymnasium as gym
import numpy as np
from gymnasium import spaces

from engine.alpha import max_capacity as alpha_max_capacity
from engine.clock import PlanningClock
from engine.items import ItemRegistry, validate_generated_item_projection
from engine.loader import DEFAULT_DATA_DIR, load_all
from engine.match import Match, PlanningContext
from engine.player import IllegalAction, PlayerState
from engine.rival import validate_rival_policy_projection
from engine.schema import GameData
from engine.shop_offers import validate_shop_offer_policy_projection
from engine.shop_traits import validate_shop_policy_projection
from engine.sprykin_ownership import native_enabled as sprykin_native_enabled
from engine.wisp_effects import validate_wisp_effect_policy_projection
from engine.wisp_ownership import (
    compile_wisp_ownership_capabilities,
    validate_wisp_ownership_policy_projection,
)
from engine.wisp_rewards import validate_wisp_reward_policy_projection
from engine.wisps import validate_wisp_policy_projection
from rl.action import ActionExecutor, ActionKind, ActionSpace
from rl.labels import describe_action
from rl.observation import (
    SCOUT_TOKEN_MODE,
    ObservationEncoder,
    ScoutedObservationEncoder,
)
from rl.opponents import default_opponent

# Doc 99 entry 69: at 12 the agent could not express a roll-down round -- ~25
# rerolls plus buys and placements is ~40 actions -- while the opponents now
# genuinely do that. 12 forecloses every reroll strategy by construction and
# was the binding constraint on the whole economy.
#
# This is a **cap, not a cost**: `END_PLANNING` advances the round whatever the
# budget, so a policy that finishes early pays nothing for the headroom. Only
# an exploring policy that spends actions it does not need pays for it.
DEFAULT_MAX_ACTIONS_PER_ROUND = 50

# How dense shaping is computed. "potential" is policy-invariant; "bonus"
# is the earlier standing-payment form, kept only for comparison.
SHAPING_MODES = ("potential", "bonus", "per_action")


class _AgentSeat:
    """A no-op policy for the agent's seat.

    The agent acts through ``env.step``, so when ``Match`` runs the planning
    phase this policy does nothing and simply records that it was called.
    """

    # The agent picks augments and realm offerings through its own actions,
    # so the match must not resolve either on its behalf.
    defers_augment_pick = True
    defers_lucky_chest_pick = True
    defers_realm_pick = True

    def __init__(self) -> None:
        self.pending_context: PlanningContext | None = None
        self.external_policy: Any | None = None

    def plan(self, player: PlayerState, context: PlanningContext) -> None:
        self.pending_context = context

    def __getattr__(self, name: str):
        """Expose only an action policy's non-action resolution hook.

        Offers deliberately remain deferred to the action space. Component
        anvils instead happen during resolution, outside an action episode,
        and must use the policy's own rule and RNG stream.
        """
        if name == "choose_component" and self.external_policy is not None:
            chooser = getattr(self.external_policy, name, None)
            if chooser is not None:
                return chooser
        raise AttributeError(name)


class TFTEnv(gym.Env):
    """One seat of a full 8-player TFT game, as a Gymnasium environment."""

    metadata = {"render_modes": ["ansi"]}

    def __init__(
        self,
        data: GameData | None = None,
        *,
        agent_seat: int = 0,
        opponent_factory: Callable[[int], Any] | None = None,
        max_actions_per_round: int = DEFAULT_MAX_ACTIONS_PER_ROUND,
        reward_shaping: bool = False,
        board_reward_weight: float = 0.03,
        survival_reward_weight: float = 0.01,
        strict_actions: bool = False,
        invalid_action_penalty: float = 0.0,
        champion_encoding: str = "index",
        scouting: str = "summary",
        copy_counts: bool = False,
        unit_range: bool = False,
        shaping_mode: str = "potential",
        shaping_gamma: float = 0.999,
        seed: int | None = None,
        render_mode: str | None = None,
        clock: PlanningClock | None = None,
        info_mask: bool = True,
    ) -> None:
        super().__init__()
        # None keeps tft_rl's turn-based behaviour. With a clock, the agent's
        # planning phase also ends when config.planning_timer's seconds run out.
        self.info_mask = info_mask
        self.clock = clock
        self.before_combat: Callable[[], None] | None = None
        self.data = data or load_all(DEFAULT_DATA_DIR)
        self.config = self.data.config
        self.registry = ItemRegistry(self.data.items, self.config.max_items_per_unit)
        self.n_players = self.config.round_structure.players
        if not 0 <= agent_seat < self.n_players:
            raise ValueError(f"agent_seat must be 0..{self.n_players - 1}")
        self.agent_seat = agent_seat
        from rl.search import RivalSearchMode

        self.rival_search_mode = RivalSearchMode.PRIVATE_MATCH
        self.rival_search_provenance = self.rival_search_mode.value
        # A mixed field of real economy strategies (doc 99 entry 71). The old
        # default was eight identical `GreedyPolicy` seats that bought XP once
        # per round and banked 145 gold by 6-4 -- not an opponent a policy
        # meant for real TFT should be trained against.
        self.opponent_factory = opponent_factory or default_opponent
        self.max_actions_per_round = max_actions_per_round
        self.reward_shaping = reward_shaping
        self.board_reward_weight = board_reward_weight
        self.survival_reward_weight = survival_reward_weight
        if shaping_mode not in SHAPING_MODES:
            raise ValueError(
                f"shaping_mode must be one of {SHAPING_MODES}, got {shaping_mode!r}"
            )
        self.shaping_mode = shaping_mode
        # Must match the training gamma for the telescoping guarantee to hold.
        self.shaping_gamma = shaping_gamma
        self._last_potential = 0.0
        # A 'good' average unit for normalising board strength: mid-cost, 2-star.
        tiers = sorted(self.config.pool_sizes) or [1]
        self._reference_unit_value = (sum(tiers) / len(tiers)) * 2
        self.strict_actions = strict_actions
        self.invalid_action_penalty = invalid_action_penalty
        self.render_mode = render_mode

        self._board_hexes = tuple(
            sorted(
                Match(
                    self.data,
                    [_AgentSeat() for _ in range(self.n_players)],
                    registry=self.registry,
                ).board.half_board_hexes(0)
            )
        )

        from engine.native_armory_planning import policy_dimensions
        from engine.set18_elderwood import planning_slot_count
        native_dimensions=policy_dimensions(self.data)
        blossom = self.data.traits.get("DA_18_Blossom")
        self.action_space_helper = ActionSpace(
            self.config,
            item_bag_slots=native_dimensions.bag_slots,
            native_artifact_choices=native_dimensions.choices,
            lucky_chest_choices=native_dimensions.lucky_chest_choices,
            elderwood_slots=planning_slot_count(self.data),
            anvil_choices=compile_wisp_ownership_capabilities(self.data).choices_per_anvil or 0,
            alpha_slots=alpha_max_capacity(self.data),
            pairing="DA_Emerald18" in self.data.traits,
            sprykin_riders=sprykin_native_enabled(self.data),
            natural_wisps=bool(blossom and blossom.breakpoints and
                               "BlossomShopNative" in blossom.breakpoints[0].params),
        )
        self.action_space_helper.bind_board(self._board_hexes)
        self.executor = ActionExecutor(self.action_space_helper)
        encoder_kwargs = {
            "champion_encoding": champion_encoding,
            "copy_counts": copy_counts,
            "unit_range": unit_range,
        }
        if scouting == SCOUT_TOKEN_MODE:
            self.encoder = ScoutedObservationEncoder(
                self.data,
                len(self._board_hexes),
                self.n_players - 1,
                item_bag_slots=self.action_space_helper.item_bag_slots,
                **encoder_kwargs,
            )
            self.encoder.bind_board_hexes(self._board_hexes)
        else:
            self.encoder = ObservationEncoder(
                self.data,
                len(self._board_hexes),
                self.n_players - 1,
                scouting=scouting,
                **encoder_kwargs,
            )

        self.action_space = spaces.Discrete(self.action_space_helper.n)
        self.observation_space = (
            self.encoder.observation_space
            if scouting == SCOUT_TOKEN_MODE
            else self.encoder.observation_space
        )

        self._seed = seed
        self.match: Match | None = None
        self._external_policy: Any | None = None
        self.actions_left = 0
        self._pending_realm = False
        self._realm_agent_planning_started = False
        self._last_hp = 0
        self._episode_reward = 0.0
        # Counts the agent's planning phases, so a batch can tell when one ended.
        self._planning_phases = 0

    # -- gym api ----------------------------------------------------------

    def reset(
        self, *, seed: int | None = None, options: dict | None = None
    ) -> tuple[Any, dict]:
        super().reset(seed=seed)
        match_seed = seed if seed is not None else self._seed
        if match_seed is None:
            match_seed = random.randrange(2**31)
        self._seed = None  # a fixed seed applies to the first reset only

        agent_policy = _AgentSeat()
        agent_policy.external_policy = self._external_policy
        policies = [
            agent_policy if i == self.agent_seat else self.opponent_factory(i)
            for i in range(self.n_players)
        ]
        self.match = Match(self.data, policies, seed=match_seed, registry=self.registry)
        self.executor.wisp_match = self.match if self.action_space_helper.natural_wisps else None
        self.executor.reset()
        self.actions_left = self.max_actions_per_round
        self._episode_reward = 0.0

        # Run the match up to the agent's first planning phase.
        self._begin_planning()
        self._last_hp = self.player.hp
        self._last_potential = self._potential()
        return self._observe(), self._info()

    def register_external_policy(self, policy: Any) -> None:
        """Install an action policy's resolution-time hooks for the agent seat.

        Planning remains exclusively action-driven. The registration is retained
        across resets because evaluation commonly reuses one policy object.
        """
        self._external_policy = policy
        if self.match is not None:
            agent_policy = self.match.policies[self.agent_seat]
            assert isinstance(agent_policy, _AgentSeat)
            agent_policy.external_policy = policy

    def step(self, action: int) -> tuple[np.ndarray, float, bool, bool, dict]:
        if self.match is None:
            raise RuntimeError("call reset() before step()")
        validate_generated_item_projection(self.player.all_units)
        validate_wisp_policy_projection(self.player, self.match.round_id)
        validate_rival_policy_projection(self.player)
        validate_wisp_reward_policy_projection(self.player, self.match.round_id)
        validate_wisp_effect_policy_projection(self.player, self.match.round_id)
        validate_wisp_ownership_policy_projection(self.player, self.match.round_id)
        validate_shop_offer_policy_projection(self.player, self.match.round_id)
        validate_shop_policy_projection(self.player, self.match.round_id)

        reward = 0.0
        illegal = False
        # An action that arrives after the timer is dropped and the round ends,
        # as in live TFT. A required native artifact choice is the exception,
        # matching how an exhausted action budget already handles it.
        late = self._timed_out() and not self.player.has_native_artifact_offer
        # Doc 03 sec 2.10: the engine raises on illegal actions so *this*
        # wrapper can catch and mask them. An unmasked agent (or Gymnasium's
        # API checker, which samples the raw space) therefore gets a scored
        # no-op rather than a crash. Set strict_actions=True to surface the
        # error instead -- useful when debugging a policy that ignores the mask.
        self.executor.round_id = self.match.round_id
        if late:
            decoded = self.action_space_helper.decode(int(action))
            finished_planning = False
        else:
            try:
                if self._out_of_budget() and self.player.has_native_artifact_offer:
                    if self.action_space_helper.decode(int(action)).kind is not ActionKind.CHOOSE_NATIVE_ARTIFACT:
                        raise IllegalAction("only required native artifact choices remain after the action budget")
                decoded, finished_planning = self.executor.apply(
                    self.player, int(action), self.match.pool, self.match.rng
                )
            except IllegalAction:
                if self.strict_actions:
                    raise
                illegal = True
                decoded = self.action_space_helper.decode(int(action))
                finished_planning = False
                reward += self.invalid_action_penalty
            self.actions_left -= 1
            if self.clock is not None:
                self.clock.charge(decoded.kind.name)
        if self.player.has_native_artifact_offer:
            self.actions_left=max(self.actions_left,0)

        # A real Match settles every carousel pick before rolling anyone's
        # shop. The agent's offering is an action, so complete that boundary
        # immediately after PICK_OFFERING rather than in _begin_planning.
        if self._pending_realm and not self.player.has_pending_offering:
            self._start_realm_agent_planning()

        # Per-action potential (doc 99 entry 93). In `potential` mode the
        # shaping fires only at round transitions, so a round's entire Phi
        # change -- every purchase, every placement, the whole combat HP swing
        # -- is credited to whichever action advanced the round, which is
        # always END_PLANNING. Entry 92 measured that concentration at ~100x
        # the credit of any board-building action, on the one action the
        # collapsing policy already over-selects (89.1, 90).
        #
        # Applying `F = gamma*Phi(s') - Phi(s)` on *every* transition still
        # telescopes to a boundary term, so policy-invariance is unchanged
        # (Ng, Harada & Russell); what moves is where the credit lands.
        if self.shaping_mode == "per_action" and self.reward_shaping:
            reward += self._potential_delta()

        if (finished_planning or self._out_of_budget()) and not self.player.has_native_artifact_offer:
            reward += self._advance_round()
            if not self.match.finished and self.player.alive:
                self._begin_planning()
        elif not self._pending_realm and self.executor.wisp_match is not None:
            self.match.offer_natural_wisp(self.player)

        terminated = self.match.finished or not self.player.alive
        if terminated:
            reward += self._terminal_reward()

        self._episode_reward += reward
        info = self._info(decoded)
        info["illegal_action"] = illegal
        info["late_action"] = late
        return self._observe(), reward, terminated, False, info

    def step_batch(
        self, actions: Sequence[int], *, stop_on_illegal: bool = True
    ) -> tuple[Any, float, bool, bool, dict]:
        """Apply ``actions`` in order, within the current planning phase only.

        Stops early when the phase ends (``END_PLANNING``, the action budget,
        or the timer), when the game ends, or, by default, after an illegal
        action, since later actions in a batch usually depend on earlier ones.
        ``info["applied"]`` counts the actions sent to ``step``, including a
        late or illegal one; ``info["dropped"]`` lists the ones never sent.
        Reward is summed over the applied steps; ``info`` is from the last one.
        """
        if not actions:
            raise ValueError("a batch needs at least one action")
        phase = self._planning_phases
        total = 0.0
        applied = 0
        for action in actions:
            obs, reward, terminated, truncated, info = self.step(action)
            applied += 1
            total += reward
            if (
                terminated
                or truncated
                or self._planning_phases != phase
                or (stop_on_illegal and info["illegal_action"])
            ):
                break
        info["applied"] = applied
        info["dropped"] = list(actions[applied:])
        return obs, total, terminated, truncated, info

    def describe_action(self, index: int) -> str:
        """A readable label for ``index`` in the current state."""
        return describe_action(self, index)

    def legal_actions(self) -> list[tuple[int, str]]:
        """Every legal action index with its label, in index order."""
        return [
            (index, describe_action(self, index))
            for index, legal in enumerate(self.action_mask())
            if legal
        ]

    def render(self) -> str | None:
        if self.render_mode != "ansi" or self.match is None:
            return None
        player = self.player
        board = ", ".join(sorted(u.name for u in player.board_units)) or "(empty)"
        shop = ", ".join(
            self.data.champions[c].display_name if c else "-" for c in player.shop.slots
        )
        return (
            f"[{self.match.round_id}] seat {self.agent_seat}  hp={player.hp} "
            f"gold={player.gold} lvl={player.level} actions_left={self.actions_left}\n"
            f"  board: {board}\n  shop:  {shop}"
        )

    # -- internals --------------------------------------------------------

    @property
    def player(self) -> PlayerState:
        assert self.match is not None
        return self.match.players[self.agent_seat]

    @property
    def seconds_left(self) -> float | None:
        """Time left in the agent's planning phase, or None when untimed."""
        return None if self.clock is None else self.clock.remaining()

    def _timed_out(self) -> bool:
        return self.clock is not None and self.clock.expired

    def _out_of_budget(self) -> bool:
        return self.actions_left <= 0 or self._timed_out()

    def _begin_planning(self) -> None:
        """Advance the match until the agent's seat is mid-planning-phase.

        Non-realm rounds pause immediately after the agent's shop/setup. A
        realm round pauses first for the offering itself, then starts planning
        only after that draft has completely settled.
        """
        assert self.match is not None
        while not self.match.finished and self.player.alive:
            match = self.match
            if match.is_encounter_round:
                match._resolve_opening_encounter()
                continue
            self._pending_realm = match.is_realm_round
            if self._pending_realm:
                # Rolling now would draw against a pool which still contains
                # champions the later carousel seats will draft.
                match._realm_phase()
                self._realm_agent_planning_started = False
                self._pending_pve = False
            else:
                is_pve = match.structure.is_pve(
                    match.round_id.stage, match.round_id.round
                )
                match._planning_phase(is_pve, pause_after_player_id=self.agent_seat)
                self._pending_pve = is_pve
                if self.executor.wisp_match is not None:
                    match.offer_natural_wisp(self.player)
            self.executor.reset()
            self.actions_left = self.max_actions_per_round
            self._planning_phases += 1
            # Started last, so the engine's own setup time is never charged.
            if self.clock is not None:
                self.clock.start(self.config.planning_timer.seconds_for(match.round_id))
            return

    def _start_realm_agent_planning(self) -> None:
        """Finish a deferred carousel, then roll the agent's planning shop."""
        assert self.match is not None
        if self._realm_agent_planning_started:
            return
        self.match.resume_realm()
        self.match._planning_phase(False, pause_after_player_id=self.agent_seat)
        self._realm_agent_planning_started = True

    def _advance_round(self) -> float:
        """Resolve combat for the round the agent just finished planning."""
        assert self.match is not None
        match = self.match
        hp_before = self.player.hp

        # The action mask blocks END_PLANNING while an offer is pending, but
        # exhausting the action budget still lands here. TFT does not allow
        # declining either kind of pick, so take the first rather than carrying
        # a live offer into combat.
        offering = None
        if self.player.has_pending_offering:
            offering = next((i for i in range(len(self.player.realm_offer))
                             if self.player.can_pick_offering(i)), None)
            if offering is None:
                raise IllegalAction("no legal offering can be picked")
        if self.player.has_pending_augment:
            self.player.pick_augment(0, match.pool)
        if offering is not None:
            self.player.pick_offering(offering)
        match._resolve_lucky_chest(self.player)
        if self._pending_realm:
            # An exhausted action budget may force-pick the offering. It still
            # must settle the remaining draft before any shop can be rolled.
            self._start_realm_agent_planning()
            match.close_wisp_planning(self.player, reason="external_complete")
            match._planning_phase(False, start_after_player_id=self.agent_seat)
            # A realm round has no fight; income is still paid.
            for player in match.living_players:
                player.award_income(match.round_id)
            match.expire_wisp_rewards(match.round_id, reason="round_complete")
            match.rounds_played += 1
            match.round_id = match.round_id.next(
                match.structure.rounds_in_stage(match.round_id.stage)
            )
            self._last_hp = self.player.hp
            self._pending_realm = False
            self._realm_agent_planning_started = False
            if not self.reward_shaping:
                return 0.0
            return self._shaping_reward(hp_before)

        # The direct Match teacher plans seat 0 before seats 1..7.  Agent
        # planning paused there in `_begin_planning`; now that the agent has
        # finished, resume the opponents before combat so shared-pool shop
        # contention has the same order (doc 99 entry 159).
        match.close_wisp_planning(self.player, reason="external_complete")
        match._planning_phase(self._pending_pve, start_after_player_id=self.agent_seat)

        if self.before_combat is not None:
            self.before_combat()
        reports = match._combat_phase(self._pending_pve)
        match._resolution_phase(reports)
        match.expire_wisp_rewards(match.round_id, reason="round_complete")
        match.rounds_played += 1
        match.round_id = match.round_id.next(
            match.structure.rounds_in_stage(match.round_id.stage)
        )

        self._last_hp = self.player.hp
        if not self.reward_shaping:
            return 0.0
        return self._shaping_reward(hp_before)

    def _potential(self) -> float:
        """State value used by potential-based shaping: board strength + HP.

        Board strength is fielded units weighted by cost and star level,
        normalised against a plausible strong board for the current level.
        """
        player = self.player
        strength = sum(
            unit.champion.cost * unit.star_level for unit in player.board_units
        )
        reference = max(player.max_board_units * self._reference_unit_value, 1)
        board = self.board_reward_weight * min(strength / reference, 1.5)
        survival = self.survival_reward_weight * (
            player.hp / max(self.config.starting_hp, 1)
        )
        return board + survival

    def _shaping_reward(self, hp_before: int) -> float:
        """Dense per-round shaping (doc 03 sec 3.3).

        Sparse terminal reward alone gives PPO almost no gradient: an agent
        that does nothing and one that acts randomly both die around round
        13-14, so episode reward variance is ~1%.

        ``shaping_mode="potential"`` (default) uses potential-based shaping,
        ``F = gamma * phi(s') - phi(s)`` (Ng, Harada & Russell 1999). Because
        the per-round terms telescope, total shaping over an episode collapses
        to a boundary term, so it **cannot change which policy is optimal** --
        it only redistributes credit earlier in the episode.

        ``shaping_mode="bonus"`` is the earlier form: a standing per-round
        payment for holding a strong board. It is kept for comparison but is
        **not recommended** -- it was measured rewarding the agent for
        accruing board value rather than for winning. Over a 150k-step run
        episode reward rose 22% while average placement stayed flat, and 77%
        of that gain came from shaping rather than from placing better
        (doc 99 entry 6c.3).
        """
        if self.shaping_mode == "bonus":
            player = self.player
            hp_lost = max(hp_before - player.hp, 0)
            strength = sum(
                unit.champion.cost * unit.star_level for unit in player.board_units
            )
            reference = max(player.max_board_units * self._reference_unit_value, 1)
            board_term = self.board_reward_weight * min(strength / reference, 1.5)
            survival_term = self.survival_reward_weight * (
                1.0 - hp_lost / max(self.config.starting_hp, 1)
            )
            return board_term + survival_term

        # Potential-based. A terminal state has potential 0 by convention,
        # which is what makes the telescoping sum collapse cleanly.
        terminal = self.match.finished or not self.player.alive
        after = 0.0 if terminal else self._potential()
        shaped = self.shaping_gamma * after - self._last_potential
        self._last_potential = after
        return shaped

    def _potential_delta(self) -> float:
        """`gamma * Phi(s') - Phi(s)` for a single action transition.

        Shares `_last_potential` with the round-transition path so the two
        cannot double-count: whichever fires updates the stored value, and in
        `per_action` mode `_advance_round` contributes only the combat HP
        change, which is genuinely attributable to the round rather than to
        any one action.
        """
        terminal = self.match.finished or not self.player.alive
        after = 0.0 if terminal else self._potential()
        shaped = self.shaping_gamma * after - self._last_potential
        self._last_potential = after
        return shaped

    def _terminal_reward(self) -> float:
        """Placement-based terminal reward, ``(9 - placement) / 8``."""
        assert self.match is not None
        if self.player.placement is None:
            self.match._finalise_placements()
        placement = self.player.placement or self.n_players
        return (self.n_players + 1 - placement) / self.n_players

    def _observe(self) -> Any:
        assert self.match is not None
        opponents = [p for p in self.match.players if p.player_id != self.agent_seat]
        selected = self.executor.selected
        held = (
            self.executor.unit_at(self.player, selected)
            if selected is not None
            else None
        )
        return self.encoder.encode(
            self.player,
            self.match.round_id,
            opponents,
            self._board_hexes,
            actions_remaining=self.actions_left,
            max_actions=self.max_actions_per_round,
            selected_slot=selected,
            selected_unit=held,
        )

    def action_mask(self) -> np.ndarray:
        """Boolean mask of currently-legal actions (doc 03 sec 3.2).

        Exposed as a method so maskable-PPO wrappers can find it, and so a
        random policy can sample only legal actions.
        """
        if self.match is None or not self.player.alive:
            mask = np.zeros(self.action_space_helper.n, dtype=bool)
            mask[self.action_space_helper.end_index] = True
            return mask
        validate_generated_item_projection(self.player.all_units)
        validate_wisp_policy_projection(self.player, self.match.round_id)
        validate_rival_policy_projection(self.player)
        validate_wisp_reward_policy_projection(self.player, self.match.round_id)
        validate_wisp_effect_policy_projection(self.player, self.match.round_id)
        validate_wisp_ownership_policy_projection(self.player, self.match.round_id)
        validate_shop_offer_policy_projection(self.player, self.match.round_id)
        validate_shop_policy_projection(self.player, self.match.round_id)
        self.executor.round_id = self.match.round_id
        mask=self.executor.legal_mask(self.player, self.match.pool)
        if self.actions_left<=0 and self.player.has_native_artifact_offer:
            from engine.native_armory_planning import required_choice_mask
            mask=required_choice_mask(self.player,self.action_space_helper,mask)
        return np.array(mask,dtype=bool)

    def action_masks(self) -> np.ndarray:
        """Alias for :meth:`action_mask`.

        ``sb3_contrib``'s MaskablePPO discovers masks by calling a method with
        exactly this name, so the alias is what wires the mask into training.
        """
        return self.action_mask()

    def sample_legal_action(self, rng: random.Random | None = None) -> int:
        """Uniformly sample a legal action. The random-policy baseline."""
        mask = self.action_mask()
        legal = np.flatnonzero(mask)
        if len(legal) == 0:
            return self.action_space_helper.end_index
        chooser = rng or random
        return int(chooser.choice(list(legal)))

    def _info(self, action=None) -> dict:
        assert self.match is not None
        info = {
            "round": str(self.match.round_id),
            "hp": self.player.hp,
            "gold": self.player.gold,
            "level": self.player.level,
            "board_units": len(self.player.board),
            "alive_players": len(self.match.living_players),
            "seconds_left": self.seconds_left,
        }
        if self.info_mask:
            info["action_mask"] = self.action_mask()
        if action is not None:
            info["action"] = repr(action)
        if self.match.finished or not self.player.alive:
            info["placement"] = self.player.placement
            info["episode_reward"] = self._episode_reward
        return info


def make_env(**kwargs) -> TFTEnv:
    """Factory for vectorised training runs."""
    return TFTEnv(**kwargs)


def rollout(env: TFTEnv, policy=None, seed: int | None = None) -> dict:
    """Play one episode, returning summary stats. Used by tests and scripts."""
    rng = random.Random(seed)
    obs, info = env.reset(seed=seed)
    total_reward = 0.0
    steps = 0
    terminated = False
    while not terminated:
        action = (
            policy(obs, env.action_mask()) if policy else env.sample_legal_action(rng)
        )
        obs, reward, terminated, truncated, info = env.step(action)
        total_reward += reward
        steps += 1
        if steps > 5000:
            raise RuntimeError("episode did not terminate within 5000 steps")
    return {
        "steps": steps,
        "reward": total_reward,
        "placement": info.get("placement"),
        "rounds": env.match.rounds_played if env.match else 0,
    }


__all__ = ["TFTEnv", "make_env", "rollout", "ActionKind", "IllegalAction"]

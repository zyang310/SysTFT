"""Orchestrates 8 players through a full game (doc 01 sec 1, doc 03 sec 2.11).

Each round runs: planning phase (every seat's policy acts) -> pairing ->
combat -> damage and elimination. Seat behaviour is supplied as a list of
policies, so the same class serves "all 8 seats scripted" (self-play training)
and "seat 0 is the agent, 7 are bots" (evaluation) without special-casing
player 0.

Stage 1 is PvE; later stages are PvP with periodic creep rounds, per
``config.round_structure``. All randomness comes from a seeded
``random.Random`` so a whole match replays from its seed.
"""

from __future__ import annotations

import logging
import random
from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Callable, Protocol, Sequence

from engine import (
    augment_programs,
    economy,
    fae,
    item_economy,
    native_trait_grants,
    rival,
    set18_carousel,
    set18_draven_trait,
    set18_encounters,
    set18_greenfather,
    set18_rival_native,
    shop_traits,
    sprykin_ownership,
    wisp_effects,
    wisp_ownership,
    wisp_rewards,
    wisps,
)
from engine.augments import AugmentOffer, next_offer_tier, pvp_loss_damage, unit_bonuses
from engine.combat import CombatLog, CombatResult, CombatSimulator
from engine.economy import RoundId
from engine.hexgrid import Board, axial_to_offset
from engine.items import ItemRegistry
from engine.player import PlayerState
from engine.schema import CreepWave, GameData, RealmOffering
from engine.shop import SharedPool
from engine.unit import UnitInstance

log = logging.getLogger(__name__)


class Policy(Protocol):
    """What a seat must implement to play its planning phase."""

    def plan(self, player: PlayerState, context: "PlanningContext") -> None:
        """Take planning-phase actions. Exceptions propagate -- policies should
        use the ``can_*`` predicates rather than relying on caught errors."""

    # Three optional hooks, none required, so every existing policy keeps
    # working and simply takes the default:
    #   choose_augment(player, offers) -> int      -- augment reveal
    #   choose_component(player, offered) -> str   -- low-HP anvil pick
    #   choose_offering(player, offerings) -> int  -- realm-of-the-gods draft


@dataclass
class PlanningContext:
    """Everything a policy is allowed to see during its planning phase."""

    match: "Match"
    round_id: RoundId
    pool: SharedPool
    rng: random.Random
    is_pve: bool

    @property
    def data(self) -> GameData:
        return self.match.data

    def opponents(self, player: PlayerState) -> list[PlayerState]:
        """Public info on other seats (HP/level/streak only, per doc 03 sec 3.1)."""
        return [p for p in self.match.living_players if p.player_id != player.player_id]


@dataclass
class RoundReport:
    """What happened to one player in one round."""

    round_id: RoundId
    player_id: int
    opponent_id: int | None
    is_pve: bool
    won: bool
    damage_taken: int
    hp_after: int
    gold_after: int
    level_after: int
    combat_duration: float


@dataclass
class MatchResult:
    placements: dict[int, int]
    rounds_played: int
    final_round: RoundId
    reports: list[RoundReport] = field(default_factory=list)

    @property
    def winner(self) -> int | None:
        for player_id, placement in self.placements.items():
            if placement == 1:
                return player_id
        return None

    def placement_of(self, player_id: int) -> int:
        return self.placements[player_id]


class Match:
    """One full game."""

    def __init__(
        self,
        data: GameData,
        policies: Sequence[Policy],
        *,
        seed: int = 0,
        registry: ItemRegistry | None = None,
    ) -> None:
        structure = data.config.round_structure
        if len(policies) != structure.players:
            raise ValueError(
                f"expected {structure.players} seat policies, got {len(policies)}"
            )
        self.data = data
        self.config = data.config
        self.structure = structure
        self.policies = list(policies)
        self.rng = random.Random(seed)
        self.seed = seed
        self.registry = registry or ItemRegistry(
            data.items, self.config.max_items_per_unit
        )
        self.board = Board()
        self.pool = SharedPool(data)
        self.augment_offer = AugmentOffer(data)
        self.players = [
            PlayerState(data, self.registry, player_id=i, avatar_seed=seed, match_adaptor_enabled=True)
            for i in range(structure.players)
        ]
        self.round_id = RoundId(1, 1)
        self.opening_encounter = None
        self._encounter_reward_rounds = set()
        self._encounter_showdown_paid = False
        self.rounds_played = 0
        self.placements: dict[int, int] = {}
        self.reports: list[RoundReport] = []
        self._settled_ability_rounds: set[tuple[RoundId, int]] = set()
        self._settled_ability_results: set[tuple[object, int]] = set()
        self._shop_combat_authorizations: dict[tuple[object, int], tuple] = {}
        self._settled_shop_rounds: set[tuple[RoundId, int]] = set()
        self._settled_shop_results: set[tuple[object, int]] = set()
        self._wisp_authority = wisps.WispPlanningAuthority(
            "match", lambda: self.round_id
        )
        self._item_combat_authorizations = {}
        self._settled_item_rounds = set()
        self._settled_item_results = set()
        self._rival_combat_authorizations = {}
        self._settled_rival_rounds = set()
        self._settled_rival_results = set()
        self._fae_authorizations = {}
        self._settled_fae_rounds = set()
        self._paid_fae_planning_rounds = set()
        self._fae_planning_entry = None
        self._wisp_reward_authorizations = {}
        self._wisp_effect_authorizations = {}
        self._wisp_ownership_authorizations = {}
        self._settled_wisp_ownership_results = set()
        self._settled_wisp_ownership_rounds = set()
        self._settled_wisp_effect_rounds = set()
        self._settled_wisp_effect_results = set()
        self._settled_wisp_effect_purchases = set()
        self._settled_wisp_reward_rounds = set()
        self._settled_wisp_reward_results = set()
        self._settled_wisp_reward_purchases = set()
        self._recent_opponents: dict[int, list[int]] = {
            i: [] for i in range(structure.players)
        }
        # Realm draft state: the shared line-up still on the table, and the
        # seats yet to pick from it, in HP order.
        self._realm_offerings: list[RealmOffering] = []
        self._realm_queue: list[int] = []
        from engine.native_loot_match import NativeLootCoordinator

        self._native_loot_authority = object()
        self._native_loot_planning_entry = None
        self._native_loot_combat_entry = None
        self.native_loot = NativeLootCoordinator(
            self.data, self.players, random.Random(seed).randrange(2**31),
            authority=self._native_loot_authority,
            round_getter=lambda: self.round_id, fresh_match=True, grant_inventory_items=True, shared_pool=self.pool,
            item_chooser=lambda owner, offered, rng: self._pick_component(owner, offered, anvil=True, rng=rng),
            spawn_round_drops=(self.data.native_schedule or {}).get("CombatLootOnDrop") is True,
        )
        from engine.teemo_match import TeemoCoordinator

        self._native_teemo_authority = object()
        self._native_teemo_combat_entry = None
        self.native_teemo = TeemoCoordinator(
            self.data, self.players, random.Random(seed).randrange(2**31),
            authority=self._native_teemo_authority,
            round_getter=lambda: self.round_id, fresh_match=True,
        )
        from engine.native_ornn_match import OrnnCoordinator

        self._native_ornn_authority = object()
        self.native_ornn = OrnnCoordinator(self.data, self.players,
            authority=self._native_ornn_authority, round_getter=lambda: self.round_id)

        if self.data.native_armories is not None:
            from dataclasses import replace

            from engine.native_armory import fresh_sampling_rng_state

            armory_rng = random.Random(f"native-armory:{seed}")
            for player in self.players:
                state = player.native_armory_state
                if state is not None and state.known:
                    player.native_armory_state = replace(state,
                        sampling_rng_state=fresh_sampling_rng_state(armory_rng.randrange(2**31)))

        from engine.native_artifact_match import ArtifactCoordinator

        self._native_artifact_authority = object()
        self.native_artifacts = ArtifactCoordinator(self.data, self.players,
            authority=self._native_artifact_authority, round_getter=lambda: self.round_id)

    def _simulate_owned_teemo(self, team0, team1, owners, *, is_pvp):
        """Scope economic authority to the actual fight caller and its owners."""
        prior = self._native_teemo_combat_entry
        entry = (self.round_id, tuple(owners), is_pvp)
        self._native_teemo_combat_entry = entry
        from engine import set18_primal

        greenfather_fights = []
        bounties = []
        rival_evolutions = []
        trophy_hunters = []
        try:
            for side, player in entry[1]:
                # Primal blessings are picked before the fight (projection PJ3, 161.83).
                chooser = getattr(self.policies[player.player_id], "choose_primal_blessing", None)
                while set18_primal.resolve_offers(player, chooser=chooser, rng=self.rng) is not None:
                    pass
                if is_pvp:
                    pending = player.wisp_effect_state.next_player_combat
                    if pending is not None:
                        trophy_hunters.append((player, pending))
                    self._open_draven_bounty(player)
                    intent = set18_draven_trait.capture(player, self.round_id)
                    if intent is not None:
                        bounties.append((side, player, intent))
                    evolution = set18_rival_native.capture(player, self.round_id)
                    if evolution is not None:
                        rival_evolutions.append((side, player, evolution))
                board = set18_greenfather.prepare_board(player, self.rng)
                if board is not None:
                    units = (team0, team1)[side]
                    fight_board = deepcopy(board)
                    set18_greenfather.attach_board(units, fight_board)
                    greenfather_fights.append((board, units, fight_board))
            result = self._simulate(team0, team1)
            if isinstance(result, CombatResult):
                from engine.wisp_commerce import record_blossom_combat

                if is_pvp:
                    for _, player in entry[1]:
                        record_blossom_combat(player)
                for board, _, fight_board in greenfather_fights:
                    board.seeds = fight_board.seeds
                for side, player, intent in bounties:
                    provider = next((unit for unit in (team0, team1)[side]
                                     if unit.uid == intent.draven_uid), None)
                    cell = provider.position if provider is not None else None
                    origin = (cell.q, cell.r) if cell is not None else None

                    def queue_drop(drop, count, owner=player, origin=origin):
                        return self.native_loot.queue_combat_drop(
                            owner, self.round_id, drop, count,
                            authority=self._native_loot_authority, origin=origin)

                    set18_draven_trait.settle(
                        player, result, side, intent, self.pool, self.rng,
                        queue_drop=queue_drop if self.data.native_loot_support is not None else None,
                    )
                for side, player, intent in rival_evolutions:
                    set18_rival_native.settle(player, self.round_id, result, side, intent)
                for player, pending in trophy_hunters:
                    if player.wisp_effect_state.next_player_combat is pending:
                        player.wisp_effect_state = replace(player.wisp_effect_state, next_player_combat=None)
            return result
        finally:
            for _, units, _ in greenfather_fights:
                set18_greenfather.attach_board(units, None)
            self._native_teemo_combat_entry = prior

    def _bind_native_teemo_combat(self, entry, sim):
        if self._native_teemo_combat_entry is not entry or entry[0] != self.round_id:
            raise ValueError("native forage combat entry is no longer current")
        for side, player in entry[1]:
            self.native_teemo.bind_combat(
                player, self.round_id, sim, side,
                authority=self._native_teemo_authority, is_pvp=entry[2],
            )

    def _collect_native_loot_planning(self, player):
        if self.data.loot_rules is None:
            return None
        entry = self._native_loot_planning_entry
        if (entry is None or entry[0] != self.round_id or entry[1] is not player
                or not any(owner is player for owner in self.players)):
            raise ValueError("native loot requires actual current owner planning entry")
        # Actual NPC bodies are unavailable until combat resets. The historical
        # carousel/encounter schedule is qualified separately from native waves.
        if not any((wave.stage, wave.round) == (self.round_id.stage, self.round_id.round)
                   for wave in self.data.creep_waves):
            self.native_loot.prepare_round(
                player, self.round_id, authority=self._native_loot_authority
            )
        from engine import set18_coven

        chooser = getattr(self.policies[player.player_id], "choose_coven_cashout", None)
        self.native_loot.queue_coven_cashout(
            player, self.round_id, authority=self._native_loot_authority,
            choose=(lambda level, state, rules: chooser(player, level, state, rules))
            if chooser is not None else set18_coven.cash_out_when_offered,
        )
        return self.native_loot.collect_planning(
            player, self.round_id, authority=self._native_loot_authority
        )

    def _bind_native_loot_combat(self, entry, sim):
        if self._native_loot_combat_entry is not entry or entry[1] != self.round_id:
            raise ValueError("native loot combat entry is no longer current")
        player, round_id, enemies = entry
        if (not any(owner is player for owner in self.players)
                or len(sim.teams[0]) != len(player.board)
                or not all(any(unit is owned for owned in player.board.values())
                           for unit in sim.teams[0])):
            raise ValueError("native loot requires actual owned PvE army")
        def observe(actual, owner, before, after):
            self.native_artifacts.observe_pve_loot_progress(
                actual, owner, before, after, authority=self._native_artifact_authority)

        return self.native_loot.bind_combat(
            player, round_id, sim, enemies, authority=self._native_loot_authority, on_progress=observe)

    def _open_wisp_planning(self, player):
        if not any(p is player for p in self.players):
            raise wisps.WispError("Wisp planning owner is not in this match")
        self._wisp_authority.open(player, self.round_id)

    def offer_natural_wisp(self, player):
        """Install the current eligible shop's Wisp in the owner's planning window."""
        from engine.wisp_commerce import natural_offer

        current = self.round_id
        if self._wisp_authority._windows.get(id(player), (None,))[0] != (current.stage, current.round):
            return None
        offer = natural_offer(
            player, current,
            is_pvp=not self.is_realm_round and not self.structure.is_pve(current.stage, current.round),
        )
        if offer is not None and player.wisp_state.offer is None:
            upgraded = offer.variant != "base"
            self.install_wisp_offer(player, offer, base_no_modifiers_known=not upgraded,
                                    upgrade_eligible=upgraded, blossom_context_known=upgraded)
            player._natural_wisp_offer = player.wisp_state.offer
        return offer

    def natural_wisp_context(self, player):
        state = player.wisp_state
        if state.offer is None or state.offer is not getattr(player, "_natural_wisp_offer", None):
            raise wisps.WispError("no live natural Wisp offer")
        try:
            return self.wisp_planning_context(player)
        except wisps.WispError:
            return self.reattest_wisp_base_context(
                player, base_no_modifiers_known=state.base_no_modifiers_known,
                upgrade_eligible=state.upgrade_eligible, blossom_context_known=state.blossom_context_known,
            )

    def _resolve_natural_wisp(self, player):
        chooser = getattr(self.policies[player.player_id], "choose_wisp", None)
        if chooser is None:
            return
        offer = self.offer_natural_wisp(player)
        if offer is not None and chooser(player, self.data.wisps[offer.definition_id]):
            context = self.wisp_planning_context(player)
            if player.can_purchase_wisp(self.pool, self.rng, context):
                player.purchase_wisp(self.pool, self.rng, context)

    def _open_draven_bounty(self, player):
        chooser = getattr(self.policies[player.player_id], "choose_draven_bounty", None)
        return set18_draven_trait.open_bounty(player, self.round_id, self.rng, chooser)

    def wisp_planning_context(self, player):
        return self._wisp_authority.context(player)

    def install_wisp_offer(self, player, offer, *, base_no_modifiers_known=False,
                           upgrade_eligible=None, blossom_context_known=False):
        return self._wisp_authority.install_offer(
            player, offer, base_no_modifiers_known=base_no_modifiers_known,
            upgrade_eligible=upgrade_eligible, blossom_context_known=blossom_context_known
        )

    def supply_component_anvil_options(self, player, earned_id, options):
        window = self._wisp_authority._windows.get(id(player))
        if (
            not any(p is player for p in self.players)
            or window is None
            or window[0] != (self.round_id.stage, self.round_id.round)
        ):
            raise wisps.WispError(
                "actual current owner planning window required for anvil options"
            )
        return wisp_ownership.supply_component_anvil_options(
            player, earned_id, options, self.round_id
        )

    def reattest_wisp_base_context(self, player, *, base_no_modifiers_known=False,
                                  upgrade_eligible=None, blossom_context_known=False):
        return self._wisp_authority.reattest(
            player, base_no_modifiers_known=base_no_modifiers_known,
            upgrade_eligible=upgrade_eligible, blossom_context_known=blossom_context_known
        )

    def close_wisp_planning(self, player, *, reason="completed"):
        if not any(p is player for p in self.players):
            raise wisps.WispError("Wisp planning owner is not in this match")
        self._wisp_authority.close(player, reason=reason)

    def expire_wisp_rewards(self, round_id=None, *, reason="round_complete"):
        current = self.round_id if round_id is None else round_id
        for player in self.players:
            wisp_rewards.expire_wisp_combat_state(player, current, reason)
            wisp_effects.expire_wisp_effect_state(player, current, reason)
            wisp_ownership.expire_temporary_ownership(
                player, self.pool, current, reason
            )
            from engine.shop_offers import expire_shop_guarantee

            expire_shop_guarantee(player, current, reason)

    # -- state ------------------------------------------------------------

    @property
    def living_players(self) -> list[PlayerState]:
        return [p for p in self.players if p.alive]

    @property
    def finished(self) -> bool:
        return (
            len(self.living_players) <= 1
            or self.round_id.stage > self.structure.max_stages
        )

    # -- driving ----------------------------------------------------------

    def run(self) -> MatchResult:
        """Play until one player remains or the stage cap is reached."""
        while not self.finished:
            self.play_round()
        self.expire_wisp_rewards(reason="endgame")
        self._finalise_placements()
        return MatchResult(
            placements=dict(self.placements),
            rounds_played=self.rounds_played,
            final_round=self.round_id,
            reports=list(self.reports),
        )

    def play_round(self) -> list[RoundReport]:
        if self.is_encounter_round:
            self._resolve_opening_encounter()
            return []
        if self.is_realm_round:
            self._realm_phase()
            self._planning_phase(is_pve=False)
            # A carousel round has no fight (doc 01 sec 1: 2-4/3-4/4-4 sit
            # between combats), so nobody takes damage and no streak moves --
            # but income is still paid.
            for player in self.living_players:
                player.award_income(self.round_id)
            self.expire_wisp_rewards(reason="carousel")
            self.rounds_played += 1
            self.round_id = self.round_id.next(
                self.structure.rounds_in_stage(self.round_id.stage)
            )
            return []

        is_pve = self.structure.is_pve(self.round_id.stage, self.round_id.round)
        self._planning_phase(is_pve)
        reports = self._combat_phase(is_pve)
        self._resolution_phase(reports)
        self.expire_wisp_rewards()
        self.rounds_played += 1
        self.round_id = self.round_id.next(
            self.structure.rounds_in_stage(self.round_id.stage)
        )
        return reports

    # -- realm of the gods (the carousel draft) ---------------------------

    @property
    def is_encounter_round(self) -> bool:
        schedule = self.data.native_schedule or {}
        return bool(schedule.get("Encounters") and [self.round_id.stage, self.round_id.round] in schedule["EncounterRounds"])

    def _resolve_opening_encounter(self):
        if not self.is_encounter_round or self.opening_encounter is not None:
            raise ValueError("opening encounter must resolve once at its scheduled round")
        encounter_rng = random.Random(f"set18-opening:{self.seed}")
        self.opening_encounter = set18_encounters.choose(self.data.native_schedule["Encounters"], encounter_rng)
        set18_encounters.start(self, self.opening_encounter["Program"])
        for player in self.living_players:
            player.award_income(self.round_id)
        self.expire_wisp_rewards(reason="encounter")
        self.rounds_played += 1
        self.round_id = self.round_id.next(self.structure.rounds_in_stage(self.round_id.stage))

    @property
    def is_realm_round(self) -> bool:
        schedule = self.data.native_schedule or {}
        if "Carousel" in schedule:
            return [self.round_id.stage, self.round_id.round] in schedule["CarouselRounds"]
        return self.config.realm.is_realm_round(
            self.round_id.stage, self.round_id.round
        )

    def _realm_phase(self) -> bool:
        """Run the draft: lowest HP picks first, from one shared line-up.

        This is the only place in the engine where seats **contest** a shared
        resource in a fixed order -- every other planning action is independent
        per seat. An early picker genuinely denies a later one, which is what
        makes the HP ordering a comeback mechanic rather than a formality
        (doc 01 sec 1, doc 99 entry 21).

        Returns ``True`` if the draft paused waiting on an externally-driven
        seat (the RL env), which must then call :meth:`resume_realm`.
        """
        order = sorted(self.living_players, key=lambda p: (p.hp, p.player_id))
        schedule = self.data.native_schedule or {}
        if "Carousel" in schedule:
            if [self.round_id.stage, self.round_id.round] not in schedule["CarouselRounds"]:
                return False
            self._realm_offerings = set18_carousel.generate(self.data, self.pool, self.round_id, self.rng)
        else:
            tier = self.config.realm.cost_tier_at(self.round_id.stage, self.round_id.round)
            if tier is None:
                return False
            self._realm_offerings = self._generate_offerings(len(order), tier)
        self._realm_queue = [p.player_id for p in order]
        return self.resume_realm()

    def resume_realm(self) -> bool:
        """Advance the draft queue until it finishes or hits a deferring seat."""
        while self._realm_queue:
            player = self.players[self._realm_queue[0]]

            # Reconcile a pick already made by an externally-driven seat.
            if player.taken_offering is not None:
                self._reconcile_offering_pick(player)
                self._realm_queue.pop(0)
                continue

            if not player.alive or not self._realm_offerings:
                self._realm_queue.pop(0)
                player.realm_offer = ()
                continue

            player.offer_realm(self._realm_offerings)
            if getattr(self.policies[player.player_id], "defers_realm_pick", False):
                return True

            self._realm_queue.pop(0)
            index = self._ask_for_offering(player)
            player.pick_offering(index)
            self._reconcile_offering_pick(player)

        self._release_undrafted()
        return False

    def _release_undrafted(self) -> None:
        """Return the un-taken line-up to the shared pool.

        The draft always puts out more offerings than there are seats, so some
        are always left over. Without this they vanish from the pool for the
        rest of the game -- a leak the smoke test's pool-conservation invariant
        caught at exactly ``extra_offerings`` copies per realm round.
        """
        for offering in self._realm_offerings:
            self.pool.return_to_pool(offering.champion_id, 1)
        self._realm_offerings = []

    def _remove_offering(self, offering: "RealmOffering | None") -> None:
        if offering is not None and offering in self._realm_offerings:
            self._realm_offerings.remove(offering)

    def _reconcile_offering_pick(self, player: PlayerState) -> None:
        """Remove a drafted offering and settle its shared-pool ownership.

        A normally drafted champion remains in ``player.all_units``. A
        full-bench pick is converted to gold by ``PlayerState`` and therefore
        owns no champion copy; return that pre-drawn carousel copy exactly
        once before clearing the hand-off state. Keeping this in Match covers
        both direct bot picks and the deferred action-space path.
        """
        offering = player.taken_offering
        if offering is None:
            return
        self._remove_offering(offering)
        if player.realm_pick_was_sold:
            self.pool.return_to_pool(offering.champion_id, 1)
        player.taken_offering = None
        player.realm_pick_was_sold = False

    def _generate_offerings(self, seats: int, tier: int) -> list["RealmOffering"]:
        """Draw the shared line-up: one champion per offering, each with a component.

        Champions come out of the **shared pool**, so a drafted unit is one
        fewer copy available in everyone's shop -- exactly as in TFT. Real
        carousels put one more champion out than there are players, so the last
        picker still gets a choice rather than a leftover.
        """
        count = seats + self.config.realm.extra_offerings
        components = tuple(sorted(i.id for i in self.registry.components))
        offerings: list[RealmOffering] = []
        for _ in range(count):
            champion_id = self.pool.draw(tier, self.rng)
            if champion_id is None:
                break
            offerings.append(
                RealmOffering(
                    champion_id=champion_id,
                    component_id=self.rng.choice(list(components))
                    if components
                    else None,
                )
            )
        return offerings

    def _ask_for_offering(self, player: PlayerState) -> int:
        """Let the seat's policy choose, defaulting to the first offering."""
        chooser = getattr(self.policies[player.player_id], "choose_offering", None)
        if chooser is None:
            return 0
        try:
            index = int(chooser(player, tuple(player.realm_offer)))
        except (TypeError, ValueError) as exc:
            log.warning(
                "policy for player %d returned an unusable offering choice (%s); "
                "taking the first offering",
                player.player_id,
                exc,
            )
            return 0
        if not 0 <= index < len(player.realm_offer):
            log.warning(
                "policy for player %d chose offering %d of %d; taking the first",
                player.player_id,
                index,
                len(player.realm_offer),
            )
            return 0
        return index

    # -- phases -----------------------------------------------------------

    def _planning_phase(
        self,
        is_pve: bool,
        *,
        pause_after_player_id: int | None = None,
        start_after_player_id: int | None = None,
        hold_player_ids: frozenset[int] = frozenset(),
    ) -> bool:
        """Run planning, optionally pausing after one seat for an external agent.

        The shared pool makes planning order observable.  ``TFTEnv`` pauses
        after its seat has received shop/augment setup, lets it take an action
        sub-episode, then resumes later seats; this preserves Match's normal
        seat-order timing (doc 99 entry 159).

        ``hold_player_ids`` (SysTFT multi-seat): seats whose planning window
        stays open after setup, so several external seats can plan at once.
        The caller closes each one with ``close_wisp_planning``.
        """
        started = start_after_player_id is None
        if start_after_player_id is not None:
            self.close_wisp_planning(
                self.players[start_after_player_id], reason="external_complete"
            )
        context = PlanningContext(self, self.round_id, self.pool, self.rng, is_pve)
        set18_encounters.round_start(self)
        tier = set18_encounters.augment_tier(self, self.config.augments.tier_at(self.round_id.stage, self.round_id.round))
        schedule = self.data.native_schedule or {}
        automatic_shop = [self.round_id.stage, self.round_id.round] not in schedule.get("NoShopPhaseRounds", ())
        previous_stage = self.round_id.stage - (self.round_id.round == 1)
        previous_round = (self.round_id.round - 1 if self.round_id.round > 1
                          else self.structure.rounds_in_stage(previous_stage))
        previous_was_pvp = (previous_stage >= 2
                            and not self.structure.is_pve(previous_stage, previous_round)
                            and [previous_stage, previous_round] not in schedule.get("CarouselRounds", ()))
        for player in self.living_players:
            if not started:
                if player.player_id == start_after_player_id:
                    started = True
                continue
            from engine.native_context import enter_planning

            enter_planning(player, self.round_id)
            from engine.set18_akali_ap import refresh_owned_form

            for unit in player.all_units:
                refresh_owned_form(player, unit)
            set18_greenfather.prepare_board(player, self.rng)
            self._open_draven_bounty(player)
            from engine import set18_primal

            primal_chooser = getattr(self.policies[player.player_id], "choose_primal_blessing", None)
            while set18_primal.resolve_offers(player, chooser=primal_chooser, rng=self.rng) is not None:
                pass
            evolution_chooser = getattr(self.policies[player.player_id], "choose_rival_evolution", None)
            set18_rival_native.resolve_offers(player, evolution_chooser, rng=self.rng)
            prior_entry = self._fae_planning_entry
            self._fae_planning_entry = (self.round_id, player)
            try:
                self._pay_fae_planning(player)
            finally:
                self._fae_planning_entry = prior_entry
            native_trait_grants.tick_planning(player, self.round_id, previous_was_pvp=previous_was_pvp)
            native_trait_grants.retry_pending(player, self.pool)
            previous_loot_entry = self._native_loot_planning_entry
            self._native_loot_planning_entry = (self.round_id, player)
            try:
                self._collect_native_loot_planning(player)
            finally:
                self._native_loot_planning_entry = previous_loot_entry
            self.native_teemo.enter_planning(
                player, self.round_id, authority=self._native_teemo_authority
            )
            self.native_ornn.enter_planning(
                player, self.round_id, authority=self._native_ornn_authority
            )
            if self.data.native_artifacts is not None:
                from engine.native_hull import observe_planning

                observe_planning(player)
            if (self.data.native_armories is not None
                    and player.native_armory_state is not None
                    and player.native_armory_state.known):
                from engine.native_armory_planning import (
                    advance_clock,
                    enter_progression,
                )
                from engine.native_inventory import validate_owned_inventory

                progression = self.data.native_armories.armories["DA_ArmoryArtifacts"]["timerless_progression"]
                enter_progression(player, current_progression=progression,
                                  planning_progression=progression)
                if validate_owned_inventory(player).known:
                    advance_clock(player, now=player.native_armory_state.planning_clock)
            round_kind = (
                "carousel"
                if self.is_realm_round
                else "pve"
                if is_pve
                else "player_combat"
            )
            current_round = (self.round_id.stage, self.round_id.round, round_kind)
            first_augment_entry = player.augment_round != current_round
            from engine.augment_lifecycle import on_round_start, shop_locked

            augment_programs.apply_round_start(player, self.round_id, round_kind, pool=self.pool)
            if first_augment_entry:
                on_round_start(player, self.pool, self.round_id, self.living_players)
            if tier is not None and first_augment_entry:
                player.offer_augments(
                    self.augment_offer.offer(next_offer_tier(tier, player.augments), self.rng, exclude=player.augments,
                                             stage=self.round_id.stage, player=player)
                )
            if automatic_shop and not shop_locked(player):
                shop_traits.automatic_shop(player, self.pool, self.rng, self.round_id)
            player.reroll_thiefs_gloves(self.rng)
            self._open_wisp_planning(player)
            self.policies[player.player_id].plan(player, context)
            self._resolve_augment_pick(player)
            self._resolve_natural_wisp(player)
            set18_greenfather.prepare_board(player, self.rng)
            if not getattr(self.policies[player.player_id], "defers_lucky_chest_pick", False):
                self._resolve_lucky_chest(player)
            if player.player_id == pause_after_player_id:
                return True
            if player.player_id in hold_player_ids:
                continue
            self.close_wisp_planning(player)
        return False

    def _resolve_lucky_chest(self, player):
        offer = player.lucky_chest_offer
        if offer is None:
            return
        available = tuple(key for i, key in enumerate(offer.options) if player.can_choose_lucky_chest(i))
        if available:
            chosen = self._pick_component(player, available, anvil=True)
            player.choose_lucky_chest(offer.options.index(chosen))

    def _pay_fae_planning(self, player):
        """Pay native pending rewards only at the actual original owner entry."""
        if not fae.native_fae_enabled(self.data):
            return None
        entry = self._fae_planning_entry
        if (entry is None or entry[0] != self.round_id or entry[1] is not player
                or not any(owner is player for owner in self.players)):
            return None
        key = (self.round_id, player.player_id)
        if key in self._paid_fae_planning_rounds:
            return None
        plan = fae.prepare_planning_payout(self.data, player.fae_progress,
                                          gold=player.gold, owner_alive=player.alive)
        # Even a zero-pending entry consumes this round: combat earned later in
        # this round waits for the next actual owner planning entry.
        self._paid_fae_planning_rounds.add(key)
        player.fae_progress, player.gold = plan.progress, plan.gold
        fae.publish_receipt(plan)
        return plan

    def _deploy_owned(self, player, side):
        return player.deploy_for_combat(side, self.board, stage=self.round_id.stage)

    def _resolve_augment_pick(self, player: PlayerState) -> None:
        """Ensure a revealed augment is actually taken.

        Real TFT forces the choice -- there is no "decline". A policy that
        ignores the offer would otherwise silently fall behind every seat that
        picked, so an unanswered offer defaults to the first choice. Policies
        that *do* care implement ``choose_augment`` (see
        :meth:`_ask_for_augment`).
        """
        if not player.has_pending_augment:
            return
        # A seat driven from outside the match loop -- the RL env -- picks
        # through its own action space over several steps, so it must be left
        # holding the offer. It is responsible for resolving it before combat.
        if getattr(self.policies[player.player_id], "defers_augment_pick", False):
            return
        player.pick_augment(self._ask_for_augment(player), self.pool)

    def _ask_for_augment(self, player: PlayerState) -> int:
        """Let the seat's policy choose, falling back to the first offer."""
        policy = self.policies[player.player_id]
        chooser = getattr(policy, "choose_augment", None)
        if chooser is None:
            return 0
        try:
            index = int(chooser(player, tuple(player.augment_offer)))
        except (TypeError, ValueError) as exc:
            log.warning(
                "policy for player %d returned an unusable augment choice (%s); "
                "defaulting to the first offer",
                player.player_id,
                exc,
            )
            return 0
        if not 0 <= index < len(player.augment_offer):
            log.warning(
                "policy for player %d chose augment %d of %d offered; "
                "defaulting to the first offer",
                player.player_id,
                index,
                len(player.augment_offer),
            )
            return 0
        return index

    def _combat_phase(self, is_pve: bool) -> list[RoundReport]:
        for player in self.living_players:
            wisp_ownership.validate_wisp_ownership_combat_projection(
                player, self.round_id
            )
            wisp_effects.validate_wisp_effect_combat_projection(player, self.round_id)
            wisp_rewards.validate_wisp_reward_combat_projection(player, self.round_id)
        for player in self.players:
            self.close_wisp_planning(player, reason="combat")
        for player in self.living_players:
            set18_greenfather.prepare_board(player, self.rng)
        if is_pve:
            return [self._fight_creeps(p) for p in self.living_players]
        return self._fight_pvp()

    def _resolution_phase(self, reports: Sequence[RoundReport]) -> None:
        for report in reports:
            player = self.players[report.player_id]
            if not report.is_pve:
                player.record_result(report.won)
            elif self.data.native_loot_support is not None:
                receipt = self.native_loot.collect_planning(
                    player, self.round_id, authority=self._native_loot_authority, pve_end=True)
                if receipt is not None and receipt.applied:
                    report.gold_after, report.level_after = player.gold, player.level
            player.award_income(self.round_id, won_pvp=report.won and not report.is_pve)
            from engine.augment_lifecycle import check_wealth

            check_wealth(player, self.pool)
        self.reports.extend(reports)
        self._eliminate_dead()

    # -- pairing ----------------------------------------------------------

    def _pair_players(self) -> list[tuple[PlayerState, PlayerState | None]]:
        """Pair living players, preferring opponents not recently faced.

        With an odd number of players one seat faces a *ghost* -- a copy of
        another player's board, as in TFT -- represented by a ``None`` partner
        that :meth:`_fight_pvp` fills in.
        """
        players = list(self.living_players)
        self.rng.shuffle(players)
        pairs: list[tuple[PlayerState, PlayerState | None]] = []
        unpaired = list(players)

        while len(unpaired) >= 2:
            player = unpaired.pop(0)
            recent = self._recent_opponents[player.player_id]
            fresh = [p for p in unpaired if p.player_id not in recent]
            opponent = fresh[0] if fresh else unpaired[0]
            unpaired.remove(opponent)
            pairs.append((player, opponent))

        if unpaired:
            pairs.append((unpaired[0], None))
        return pairs

    def _remember_pairing(self, a: int, b: int, keep: int = 2) -> None:
        for owner, other in ((a, b), (b, a)):
            history = self._recent_opponents[owner]
            history.append(other)
            del history[:-keep]

    # -- fights -----------------------------------------------------------

    def _fight_pvp(self) -> list[RoundReport]:
        reports: list[RoundReport] = []
        for player, opponent in self._pair_players():
            if opponent is None:
                reports.append(self._fight_ghost(player))
                continue
            self._remember_pairing(player.player_id, opponent.player_id)
            reports.extend(self._resolve_fight(player, opponent))
        return reports

    def _resolve_fight(
        self, player: PlayerState, opponent: PlayerState
    ) -> list[RoundReport]:
        # Both owners must be admissible before either owned deployment mutates.
        wisp_ownership.validate_wisp_ownership_combat_projection(player, self.round_id)
        wisp_ownership.validate_wisp_ownership_combat_projection(
            opponent, self.round_id
        )
        rival.validate_rival_combat_projection(player)
        rival.validate_rival_combat_projection(opponent)
        fae.validate_fae_projection(player)
        fae.validate_fae_projection(opponent)
        sprykin_ownership.project_context(player, self.round_id.stage)
        sprykin_ownership.project_context(opponent, self.round_id.stage)
        wisp_effects.validate_wisp_effect_combat_projection(player, self.round_id)
        wisp_rewards.validate_wisp_reward_combat_projection(player, self.round_id)
        wisp_effects.validate_wisp_effect_combat_projection(opponent, self.round_id)
        wisp_rewards.validate_wisp_reward_combat_projection(opponent, self.round_id)
        team0 = self._deploy_owned(player, 0)
        team1 = self._deploy_owned(opponent, 1)
        intents = (
            shop_traits.capture_combat_intent(player, self.round_id, "player_combat"),
            shop_traits.capture_combat_intent(opponent, self.round_id, "player_combat"),
        )
        item_intents = tuple(
            item_economy.capture_owned_item_intent(
                owner, self.round_id, "player_combat"
            )
            for owner in (player, opponent)
        )
        rival_intents = tuple(
            rival.capture_rival_intent(owner, self.round_id, "player_combat")
            for owner in (player, opponent)
        )
        reward_intents = tuple(
            wisp_rewards.capture_wisp_reward_intent(
                owner, self.round_id, "player_combat"
            )
            for owner in (player, opponent)
        )
        effect_intents = tuple(
            wisp_effects.capture_wisp_effect_intent(
                owner, self.round_id, "player_combat"
            )
            for owner in (player, opponent)
        )
        ownership_intents = tuple(
            wisp_ownership.capture_wisp_ownership_intent(
                owner, self.round_id, "player_combat"
            )
            for owner in (player, opponent)
        )
        fae_intents = tuple(fae.capture_intent(owner, self.round_id, "player_combat", side)
                            for side, owner in enumerate((player, opponent)))
        result = self._simulate_owned_teemo(
            team0, team1, ((0, player), (1, opponent)), is_pvp=True
        )
        wisp_ownership.validate_result_intents(
            self.data, result, self.round_id, list(enumerate(ownership_intents))
        )
        for side, owner in enumerate((player, opponent)):
            self._register_fae_combat(owner, result, side, fae_intents[side])
            self._register_shop_combat(owner, result, side, intents[side])
            self._register_item_combat(owner, result, side, item_intents[side])
            self._register_rival_combat(owner, result, side, rival_intents[side])
            self._register_wisp_reward_combat(owner, result, side, reward_intents[side])
            self._register_wisp_effect_combat(owner, result, side, effect_intents[side])
            self._register_wisp_ownership_combat(
                owner, result, side, ownership_intents[side]
            )

        winner_side = result.winner
        reports = []
        for side, (me, foe) in enumerate(((player, opponent), (opponent, player))):
            won = winner_side == side
            damage = 0
            if winner_side is not None and not won:
                damage = pvp_loss_damage(me, self._damage_from(result, winner_side))
            elif winner_side is None:
                damage = self.config.stage_base_damage.get(
                    min(self.round_id.stage, max(self.config.stage_base_damage)), 0
                )
            taken = me.take_damage(damage)
            me.gain_hp(result.player_health_earned[side])
            self._settle_player_abilities(me, result, side)
            self._settle_shop_combat(me, result, side)
            self._settle_item_combat(me, result, side)
            self._settle_rival_combat(me, result, side)
            self._settle_fae_combat(me, result, side)
            from engine import set18_coven

            set18_coven.settle_combat(me, result, side, is_pvp=True)
            self._settle_wisp_reward_combat(me, result, side)
            self._settle_wisp_effect_combat(me, result, side)
            self._settle_wisp_ownership_combat(me, result, side)
            me.consume_combat_potions()
            reports.append(
                RoundReport(
                    round_id=self.round_id,
                    player_id=me.player_id,
                    opponent_id=foe.player_id,
                    is_pve=False,
                    won=won,
                    damage_taken=taken,
                    hp_after=me.hp,
                    gold_after=me.gold,
                    level_after=me.level,
                    combat_duration=result.duration,
                )
            )
        return reports

    def _register_shop_combat(self, player, result, side, intent):
        """Bind only actual fight paths to their immutable pre-fight intent."""
        if (
            side not in (0, 1)
            or not any(p is player for p in self.players)
            or intent.owner_id != player.player_id
            or intent.round_id != (self.round_id.stage, self.round_id.round)
        ):
            return
        key = (result.settlement_token, side)
        if key not in self._settled_shop_results:
            self._shop_combat_authorizations.setdefault(
                key, (player, self.round_id, intent)
            )

    def _settle_shop_combat(self, player, result, side):
        """Consume actual owner/result authorization before economic callbacks."""
        key = (result.settlement_token, side)
        auth = self._shop_combat_authorizations.get(key)
        if auth is None or auth[0] is not player or auth[1] != self.round_id:
            return None
        self._shop_combat_authorizations.pop(key)
        owner_key = (self.round_id, player.player_id)
        if owner_key in self._settled_shop_rounds or key in self._settled_shop_results:
            log.warning(
                "duplicate shop-trait combat for owner %d round %s",
                player.player_id,
                self.round_id,
            )
            self._settled_shop_results.add(key)
            return None
        self._settled_shop_rounds.add(owner_key)
        self._settled_shop_results.add(key)
        state, receipt = shop_traits.advance_combat_intent(
            self.data, player.shop_trait_state, auth[2], owner_alive=player.alive
        )
        player.shop_trait_state = state
        shop_traits.publish_receipt(receipt)
        return receipt

    def _register_item_combat(self, player, result, side, intent):
        if (
            side not in (0, 1)
            or not any(owner is player for owner in self.players)
            or intent.owner_id != player.player_id
            or intent.round_id != (self.round_id.stage, self.round_id.round)
        ):
            return
        key = (result.settlement_token, side)
        if key not in self._settled_item_results:
            self._item_combat_authorizations.setdefault(
                key, (player, self.round_id, intent)
            )

    def _settle_item_combat(self, player, result, side):
        key = (result.settlement_token, side)
        auth = self._item_combat_authorizations.get(key)
        if auth is None or auth[0] is not player or auth[1] != self.round_id:
            return ()
        self._item_combat_authorizations.pop(key)
        owner_key = (self.round_id, player.player_id)
        if owner_key in self._settled_item_rounds or key in self._settled_item_results:
            self._settled_item_results.add(key)
            return ()
        self._settled_item_rounds.add(owner_key)
        self._settled_item_results.add(key)
        return item_economy.settle_authorized_item_gold(
            player, auth[2], result, side, self.rng
        )

    def _register_rival_combat(self, player, result, side, intent):
        """Only actual fight call sites bind exact returned result identity."""
        if (
            side not in (0, 1)
            or not any(owner is player for owner in self.players)
            or intent.owner_id != player.player_id
            or intent.round_id != (self.round_id.stage, self.round_id.round)
        ):
            return
        key = (result.settlement_token, side)
        if key not in self._settled_rival_results:
            self._rival_combat_authorizations.setdefault(
                key, (player, self.round_id, intent, result)
            )

    def _settle_rival_combat(self, player, result, side):
        key = (result.settlement_token, side)
        auth = self._rival_combat_authorizations.get(key)
        if (
            auth is None
            or auth[0] is not player
            or auth[1] != self.round_id
            or auth[3] is not result
        ):
            return None
        self._rival_combat_authorizations.pop(key)
        owner_key = (self.round_id, player.player_id)
        if (
            owner_key in self._settled_rival_rounds
            or key in self._settled_rival_results
        ):
            self._settled_rival_results.add(key)
            return None
        self._settled_rival_rounds.add(owner_key)
        self._settled_rival_results.add(key)
        trait = self.data.traits.get(rival.TRAIT)
        cashout = next((bp.params["RengarCashoutNative"] for bp in trait.breakpoints
                        if "RengarCashoutNative" in bp.params), None) if trait is not None else None
        queue_coins = cashout is not None and self.data.loot_rules is not None
        plan = rival.prepare_rival_settlement(
            self.data,
            player.rival_progress,
            auth[2],
            result,
            side,
            owner_alive=player.alive,
            gold=player.gold,
            queue_gold=queue_coins,
        )
        if plan.receipt.queued_gold:
            self.native_loot.queue_combat_drop(
                player, self.round_id, cashout, plan.receipt.queued_gold,
                authority=self._native_loot_authority,
            )
        player.rival_progress, player.gold = plan.progress, plan.gold
        rival.publish_receipt(plan.receipt)
        return plan.receipt

    def _register_fae_combat(self, player, result, side, intent):
        if (side not in (0, 1) or not any(owner is player for owner in self.players)
                or intent.owner_id != player.player_id
                or intent.round_id != (self.round_id.stage, self.round_id.round)
                or (self.round_id, player.player_id) in self._settled_fae_rounds):
            return
        self._fae_authorizations.setdefault((result.settlement_token, side),
                                             (player, self.round_id, intent, result))

    def _settle_fae_combat(self, player, result, side):
        key = (result.settlement_token, side)
        auth = self._fae_authorizations.get(key)
        if auth is None or auth[0] is not player or auth[1] != self.round_id or auth[3] is not result:
            return None
        owner_key = (self.round_id, player.player_id)
        if owner_key in self._settled_fae_rounds:
            self._fae_authorizations.pop(key)
            return None
        plan = fae.prepare_settlement(self.data, player.fae_progress, auth[2], result, side,
                                      gold=player.gold, owner_alive=player.alive)
        self._fae_authorizations.pop(key)
        self._settled_fae_rounds.add(owner_key)
        player.fae_progress, player.gold = plan.progress, plan.gold
        fae.publish_receipt(plan)
        return plan

    def _register_wisp_reward_combat(self, player, result, side, intent):
        if (
            type(side) is not int
            or side not in (0, 1)
            or not any(owner is player for owner in self.players)
            or not isinstance(intent, wisp_rewards.WispCombatIntent)
            or intent.owner_id != player.player_id
            or intent.round_id != (self.round_id.stage, self.round_id.round)
        ):
            return
        key = (result.settlement_token, side)
        if key not in self._settled_wisp_reward_results:
            self._wisp_reward_authorizations.setdefault(
                key, (player, self.round_id, intent, result)
            )

    def _settle_wisp_reward_combat(self, player, result, side):
        if type(side) is not int or side not in (0, 1):
            return None
        key = (result.settlement_token, side)
        auth = self._wisp_reward_authorizations.get(key)
        if (
            auth is None
            or auth[0] is not player
            or auth[1] != self.round_id
            or auth[3] is not result
        ):
            return None
        self._wisp_reward_authorizations.pop(key)
        intent = auth[2]
        owner_key = (self.round_id, player.player_id)
        pending = intent.pending
        purchase_key = (
            None
            if pending is None
            else (
                player.player_id,
                pending.purchase_round,
                pending.offer_token,
                pending.purchase_revision,
            )
        )
        if (
            owner_key in self._settled_wisp_reward_rounds
            or key in self._settled_wisp_reward_results
            or (
                purchase_key is not None
                and purchase_key in self._settled_wisp_reward_purchases
            )
        ):
            self._settled_wisp_reward_results.add(key)
            return None
        # Authentication fences are consumed even if pure validation or callbacks fail.
        self._settled_wisp_reward_rounds.add(owner_key)
        self._settled_wisp_reward_results.add(key)
        if purchase_key is not None:
            self._settled_wisp_reward_purchases.add(purchase_key)
        return wisp_rewards.deliver_wisp_reward(player, intent, result, side)

    @staticmethod
    def _ownership_result_snapshot(result):
        return wisp_ownership._typed(
            (
                result.winner,
                result.duration,
                result.ticks,
                result.player_health_earned,
                result.participants,
                result.wisp_ownership_facts,
                result.wisp_ownership_deaths,
            )
        )

    def _register_wisp_ownership_combat(self, player, result, side, intent):
        if (
            intent is None
            or not wisp_ownership._active(intent.state)
            or {p.team for p in result.participants} != {0, 1}
        ):
            return
        if (
            not any(p is player for p in self.players)
            or type(side) is not int
            or side not in (0, 1)
            or intent.owner_id != player.player_id
            or intent.round_id != (self.round_id.stage, self.round_id.round)
        ):
            raise wisps.WispError("invalid actual ownership result authorization")
        wisp_ownership.validate_result_intents(
            self.data, result, self.round_id, [(side, intent)]
        )
        key = (result.settlement_token, side)
        if key not in self._settled_wisp_ownership_results:
            self._wisp_ownership_authorizations.setdefault(
                key,
                (
                    player,
                    self.round_id,
                    intent,
                    result,
                    self._ownership_result_snapshot(result),
                ),
            )

    def _settle_wisp_ownership_combat(self, player, result, side):
        if type(side) is not int or side not in (0, 1):
            return None
        key = (result.settlement_token, side)
        auth = self._wisp_ownership_authorizations.get(key)
        if (
            auth is None
            or auth[0] is not player
            or auth[1] != self.round_id
            or auth[3] is not result
            or auth[4] != self._ownership_result_snapshot(result)
        ):
            return None
        owner = (self.round_id, player.player_id)
        if (
            key in self._settled_wisp_ownership_results
            or owner in self._settled_wisp_ownership_rounds
        ):
            return None
        # Validate every side/actual owned shape before consuming or delivery.
        wisp_ownership.validate_result_intents(
            self.data, result, self.round_id, [(side, auth[2])]
        )
        wisp_ownership.validate_wisp_ownership_settlement(
            player, self.pool, result, side, auth[2]
        )
        self._wisp_ownership_authorizations.pop(key)
        self._settled_wisp_ownership_results.add(key)
        self._settled_wisp_ownership_rounds.add(owner)
        return wisp_ownership.settle_wisp_ownership(
            player, self.pool, result, side, auth[2]
        )

    def _register_wisp_effect_combat(self, player, result, side, intent):
        if (
            {participant.team for participant in result.participants} != {0, 1}
            or type(side) is not int
            or side not in (0, 1)
            or not any(owner is player for owner in self.players)
            or not isinstance(intent, wisp_effects.WispEffectIntent)
            or intent.pending is None
            or intent.owner_id != player.player_id
            or intent.round_id != (self.round_id.stage, self.round_id.round)
        ):
            return
        key = (result.settlement_token, side)
        if key not in self._settled_wisp_effect_results:
            self._wisp_effect_authorizations.setdefault(
                key,
                (
                    player,
                    self.round_id,
                    intent,
                    result,
                    deepcopy(
                        (
                            result.wisp_effect_facts,
                            result.participants,
                            result.duration,
                            result.wisp_effect_diagnostics,
                            result.wisp_effect_bodies,
                        )
                    ),
                ),
            )

    def _settle_wisp_effect_combat(self, player, result, side):
        if type(side) is not int or side not in (0, 1):
            return None
        key = (result.settlement_token, side)
        auth = self._wisp_effect_authorizations.get(key)
        if (
            auth is None
            or auth[0] is not player
            or auth[1] != self.round_id
            or auth[3] is not result
            or auth[4]
            != (
                result.wisp_effect_facts,
                result.participants,
                result.duration,
                result.wisp_effect_diagnostics,
                result.wisp_effect_bodies,
            )
        ):
            return None
        self._wisp_effect_authorizations.pop(key)
        intent = auth[2]
        owner_key = (self.round_id, player.player_id)
        purchase_keys = {
            (player.player_id, pending.purchase_round, pending.offer_token, pending.purchase_revision)
            for pending in intent.round_purchases
        }
        if (
            owner_key in self._settled_wisp_effect_rounds
            or key in self._settled_wisp_effect_results
            or self._settled_wisp_effect_purchases.intersection(purchase_keys)
        ):
            self._settled_wisp_effect_results.add(key)
            return None
        # Authentication fences are consumed even if pure validation or callbacks fail.
        self._settled_wisp_effect_rounds.add(owner_key)
        self._settled_wisp_effect_results.add(key)
        self._settled_wisp_effect_purchases.update(purchase_keys)
        return wisp_effects.deliver_wisp_effect(player, intent, result, side, self.rng)

    def _settle_player_abilities(self, player, result, side):
        """Consume once per real owner/round and result/side (161.36)."""
        from engine import augment_lifecycle, player_ability_effects

        if side not in (0, 1) or not any(p is player for p in self.players):
            return ()
        owner_key = (self.round_id, player.player_id)
        result_key = (result.settlement_token, side)
        if (
            owner_key in self._settled_ability_rounds
            or result_key in self._settled_ability_results
        ):
            return ()
        self._settled_ability_rounds.add(owner_key)
        self._settled_ability_results.add(result_key)
        if player.alive:
            player.gold += getattr(result, "augment_gold", (0, 0))[side]
        bench_empty = not player.bench_units
        receipts = player_ability_effects.settle(
            player, self.pool, self.rng, result, side
        )
        augment_programs.apply_player_combat_end(
            player, self.round_id, won=result.winner == side, lost=result.winner == 1 - side,
            bench_empty=bench_empty, pool=self.pool
        )
        augment_lifecycle.on_combat(player, self.pool, result, side, self.round_id)
        return receipts

    def _fight_ghost(self, player: PlayerState) -> RoundReport:
        """Fight a copy of another living player's board (odd-player-count bye)."""
        others = [p for p in self.living_players if p.player_id != player.player_id]
        if not others:
            return RoundReport(
                self.round_id,
                player.player_id,
                None,
                False,
                True,
                0,
                player.hp,
                player.gold,
                player.level,
                0.0,
            )
        choice_state = self.rng.getstate()
        source = self.rng.choice(others)
        try:
            wisp_ownership.validate_wisp_ownership_combat_projection(
                player, self.round_id
            )
            wisp_ownership.validate_wisp_ownership_combat_projection(
                source, self.round_id
            )
            rival.validate_rival_combat_projection(player)
            rival.validate_rival_combat_projection(source)
            fae.validate_fae_projection(player)
            fae.validate_fae_projection(source)
            sprykin_ownership.project_context(player, self.round_id.stage)
            sprykin_ownership.project_context(source, self.round_id.stage)
            wisp_effects.validate_wisp_effect_combat_projection(source, self.round_id)
            wisp_effects.validate_wisp_effect_combat_projection(player, self.round_id)
            wisp_rewards.validate_wisp_reward_combat_projection(player, self.round_id)
        except ValueError:
            # A rejected selected side must not consume the existing ghost draw.
            self.rng.setstate(choice_state)
            raise
        team0 = self._deploy_owned(player, 0)
        team1 = self._clone_board(source, team=1, include_wisp_rewards=False)
        if source.greenfather_board is not None:
            set18_greenfather.attach_board(team1, deepcopy(source.greenfather_board))
        intent = shop_traits.capture_combat_intent(player, self.round_id, "ghost")
        item_intent = item_economy.capture_owned_item_intent(
            player, self.round_id, "ghost"
        )
        rival_intent = rival.capture_rival_intent(player, self.round_id, "ghost")
        fae_intent = fae.capture_intent(player, self.round_id, "ghost", 0)
        reward_intent = wisp_rewards.capture_wisp_reward_intent(
            player, self.round_id, "ghost"
        )
        effect_intent = wisp_effects.capture_wisp_effect_intent(
            player, self.round_id, reward_intent.kind
        )
        ownership_intent = wisp_ownership.capture_wisp_ownership_intent(
            player, self.round_id, "ghost"
        )
        result = self._simulate_owned_teemo(
            team0, team1, ((0, player),), is_pvp=True
        )
        wisp_ownership.validate_result_intents(
            self.data, result, self.round_id, [(0, ownership_intent)]
        )
        self._register_shop_combat(player, result, 0, intent)
        self._register_item_combat(player, result, 0, item_intent)
        self._register_rival_combat(player, result, 0, rival_intent)
        self._register_fae_combat(player, result, 0, fae_intent)
        self._register_wisp_reward_combat(player, result, 0, reward_intent)
        self._register_wisp_effect_combat(player, result, 0, effect_intent)
        self._register_wisp_ownership_combat(player, result, 0, ownership_intent)

        won = result.winner == 0
        damage = pvp_loss_damage(player, self._damage_from(result, 1)) if result.winner == 1 else 0
        taken = player.take_damage(damage)
        player.gain_hp(result.player_health_earned[0])
        self._settle_player_abilities(player, result, 0)
        self._settle_shop_combat(player, result, 0)
        self._settle_item_combat(player, result, 0)
        self._settle_rival_combat(player, result, 0)
        self._settle_fae_combat(player, result, 0)
        from engine import set18_coven

        set18_coven.settle_combat(player, result, 0, is_pvp=True)
        self._settle_wisp_reward_combat(player, result, 0)
        self._settle_wisp_effect_combat(player, result, 0)
        self._settle_wisp_ownership_combat(player, result, 0)
        player.consume_combat_potions()
        return RoundReport(
            round_id=self.round_id,
            player_id=player.player_id,
            opponent_id=None,
            is_pve=False,
            won=won,
            damage_taken=taken,
            hp_after=player.hp,
            gold_after=player.gold,
            level_after=player.level,
            combat_duration=result.duration,
        )

    def _fight_creeps(self, player: PlayerState) -> RoundReport:
        """PvE round: a real fight against the round's creep wave.

        Doc 01 sec 1 permitted stubbing stage 1 as a fixed sequence, and that
        stub used to resolve *every* PvE round as a free win. Two consequences
        made it untenable: a weak board could never be punished (real TFT lets
        you lose to Krugs), and nothing ever dropped loot, which left the whole
        item system unreachable in a real game.

        With no ``creeps.json`` loaded the old free-win behaviour is kept, so a
        dataset without creep data still runs.
        """
        wave = self.data.wave_for(self.round_id.stage, self.round_id.round)
        if wave is None:
            return self._free_win(player)

        wisp_ownership.validate_wisp_ownership_combat_projection(player, self.round_id)
        wisp_effects.validate_wisp_effect_combat_projection(player, self.round_id)
        wisp_rewards.validate_wisp_reward_combat_projection(player, self.round_id)
        team0 = self._deploy_owned(player, 0)
        team1 = self._deploy_creeps(wave)
        intent = shop_traits.capture_combat_intent(player, self.round_id, "pve")
        item_intent = item_economy.capture_owned_item_intent(
            player, self.round_id, "pve"
        )
        rival_intent = rival.capture_rival_intent(player, self.round_id, "pve")
        fae_intent = fae.capture_intent(player, self.round_id, "pve", 0)
        reward_intent = wisp_rewards.capture_wisp_reward_intent(
            player, self.round_id, "pve"
        )
        effect_intent = wisp_effects.capture_wisp_effect_intent(
            player, self.round_id, reward_intent.kind
        )
        ownership_intent = wisp_ownership.capture_wisp_ownership_intent(
            player, self.round_id, "pve"
        )
        prior_loot_entry = self._native_loot_combat_entry
        self._native_loot_combat_entry = (player, self.round_id, tuple(team1))
        try:
            result = self._simulate_owned_teemo(
                team0, team1, ((0, player),), is_pvp=False
            )
        finally:
            self._native_loot_combat_entry = prior_loot_entry
        wisp_ownership.validate_result_intents(
            self.data, result, self.round_id, [(0, ownership_intent)]
        )
        self._register_shop_combat(player, result, 0, intent)
        self._register_item_combat(player, result, 0, item_intent)
        self._register_rival_combat(player, result, 0, rival_intent)
        self._register_wisp_reward_combat(player, result, 0, reward_intent)
        self._register_fae_combat(player, result, 0, fae_intent)
        self._register_wisp_effect_combat(player, result, 0, effect_intent)
        self._register_wisp_ownership_combat(player, result, 0, ownership_intent)
        won = result.winner == 0

        damage = 0
        if not won:
            # Doc 01 sec 7: PvE loss damage is "smaller/fixed" rather than
            # scaled by surviving units, so the stage base is used directly
            # instead of economy.round_damage's per-survivor formula.
            damage = self.config.stage_base_damage.get(
                min(self.round_id.stage, max(self.config.stage_base_damage)), 0
            )
        if self.data.native_loot_support is not None and damage >= player.hp:
            # Give this owner the same tracked pickup boundary as other PvE
            # seats before elimination closes collection for good.
            self.native_loot.collect_planning(
                player, self.round_id, authority=self._native_loot_authority, pve_end=True
            )
        taken = player.take_damage(damage)
        if won:
            self._award_loot(player, wave)
        self._settle_shop_combat(player, result, 0)
        self._settle_item_combat(player, result, 0)
        self._settle_rival_combat(player, result, 0)
        self._settle_wisp_reward_combat(player, result, 0)
        self._settle_fae_combat(player, result, 0)
        self._settle_wisp_effect_combat(player, result, 0)
        self._settle_wisp_ownership_combat(player, result, 0)
        player.consume_combat_potions()

        return RoundReport(
            round_id=self.round_id,
            player_id=player.player_id,
            opponent_id=None,
            is_pve=True,
            won=won,
            damage_taken=taken,
            hp_after=player.hp,
            gold_after=player.gold,
            level_after=player.level,
            combat_duration=result.duration,
        )

    def _free_win(self, player: PlayerState) -> RoundReport:
        """The pre-creep-data behaviour: PvE is a walkover paying no loot."""
        return RoundReport(
            round_id=self.round_id,
            player_id=player.player_id,
            opponent_id=None,
            is_pve=True,
            won=True,
            damage_taken=0,
            hp_after=player.hp,
            gold_after=player.gold,
            level_after=player.level,
            combat_duration=0.0,
        )

    def _deploy_creeps(self, wave: CreepWave) -> list[UnitInstance]:
        """Build the monster board for ``wave`` on team 1."""
        units: list[UnitInstance] = []
        for placement in wave.units:
            creep = self.data.creeps[placement.creep_id]
            unit = UnitInstance(creep, 1, registry=self.registry)
            unit.position = self.board.to_combat(1, placement.row, placement.col)
            unit.team = 1
            units.append(unit)
        return units

    def _award_loot(self, player: PlayerState, wave: CreepWave) -> None:
        """Pay out a beaten wave's drop (doc 01 sec 5).

        Components are drawn from the component pool. Lower-HP players get a
        *chosen* component rather than a random one -- Set 17's catch-up rule
        gives them component anvils on PvE rounds instead of random components
        (doc 99 entry 20.3). The choice is delegated to the seat's policy via
        an optional ``choose_component`` hook, defaulting to a random draw.
        """
        option = wave.pick_loot(self.rng)
        if option is None:
            return
        if option.gold:
            player.gold += option.gold
        if not option.components:
            return
        components = tuple(sorted(i.id for i in self.registry.components))
        if not components:
            return
        anvil = self._has_anvil_priority(player)
        for _ in range(option.components):
            player.add_item(self._pick_component(player, components, anvil))

    def _has_anvil_priority(self, player: PlayerState) -> bool:
        """Whether ``player`` is low enough in the standings to get anvils.

        Set 17's stated catch-up rule: players lower in the HP standings
        receive component anvils rather than random components. Modelled as
        the bottom half of living players, which is the same population the
        carousel's lowest-HP-first ordering favours.
        """
        living = sorted(self.living_players, key=lambda p: (p.hp, p.player_id))
        if len(living) < 2:
            return False
        cutoff = len(living) // 2
        return player.player_id in {p.player_id for p in living[:cutoff]}

    def _pick_component(
        self, player: PlayerState, components: Sequence[str], anvil: bool, *, rng: random.Random | None = None
    ) -> str:
        """A random component, or the policy's choice when it is an anvil."""
        rng = self.rng if rng is None else rng
        if not anvil:
            return rng.choice(list(components))
        chooser = getattr(self.policies[player.player_id], "choose_component", None)
        if chooser is None:
            return rng.choice(list(components))
        try:
            chosen = chooser(player, tuple(components))
        except (TypeError, ValueError) as exc:
            log.warning(
                "policy for player %d returned an unusable component choice (%s); "
                "drawing at random",
                player.player_id,
                exc,
            )
            return rng.choice(list(components))
        if chosen not in components:
            log.warning(
                "policy for player %d chose component %r, which is not on offer; "
                "drawing at random",
                player.player_id,
                chosen,
            )
            return rng.choice(list(components))
        return chosen

    def _simulate(
        self, team0: list[UnitInstance], team1: list[UnitInstance]
    ) -> CombatResult:
        if (not team0 and not team1
                and not any(getattr(team, context, None) is not None
                            for team in (team0, team1) for context in ("fae_context", "owned_augment_state"))):
            return _empty_result()
        entry = self._native_loot_combat_entry
        teemo_entry = self._native_teemo_combat_entry

        def prepared(actual):
            if teemo_entry is not None:
                from engine import set18_primal

                for side, player in teemo_entry[1]:
                    set18_primal.bind_team(actual, side, player)
            if self.data.loot_rules is not None and entry is not None:
                self._bind_native_loot_combat(entry, actual)
            if self.native_teemo.profile is not None and teemo_entry is not None:
                self._bind_native_teemo_combat(teemo_entry, actual)
            if self.native_ornn.rules is not None and teemo_entry is not None:
                if self._native_teemo_combat_entry is not teemo_entry or teemo_entry[0] != self.round_id:
                    raise ValueError('native forge combat entry is no longer current')
                for side, player in teemo_entry[1]:
                    self.native_ornn.bind_combat(player, self.round_id, actual, side,
                        authority=self._native_ornn_authority, is_pvp=teemo_entry[2])
            if self.data.native_artifacts is not None and teemo_entry is not None:
                self.native_artifacts.bind_combat(actual, self.round_id, teemo_entry[1],
                    authority=self._native_artifact_authority, is_pvp=teemo_entry[2])
        sim = CombatSimulator(
            team0, team1, self.data, seed=self.rng.randrange(2**31), board=self.board,
            on_units_prepared=prepared, is_player_combat=teemo_entry is not None and teemo_entry[2],
        )
        try:
            result = sim.run()
            if isinstance(result, CombatResult):
                artifact_plan = None
                if getattr(sim, "_native_artifact_coordinator", None) is self.native_artifacts:
                    artifact_plan = self.native_artifacts.prepare_settlement(
                        sim, result, authority=self._native_artifact_authority)
                forge_plan = self.native_ornn.prepare_settlement(
                    sim, result, authority=self._native_ornn_authority)
                self.native_ornn.validate_settlement(forge_plan, authority=self._native_ornn_authority)
                if artifact_plan is not None:
                    self.native_artifacts.validate_settlement(artifact_plan,
                        authority=self._native_artifact_authority)
                self.native_ornn.commit_settlement(forge_plan, authority=self._native_ornn_authority)
                if artifact_plan is not None:
                    self.native_artifacts.commit_settlement(artifact_plan,
                        authority=self._native_artifact_authority)
                if teemo_entry is not None:
                    from engine import set18_primal

                    for side, player in teemo_entry[1]:
                        cell = self.board.to_combat(side, self.board.half_rows - 1, self.board.cols // 2)

                        def queue_components(phoenix, count, owner=player, cell=cell):
                            self.native_loot.queue_primal_components(
                                owner, self.round_id, phoenix, count, authority=self._native_loot_authority,
                                origin=(cell.q, cell.r))

                        set18_primal.settle(
                            sim, side, player, self.rng,
                            queue_components=queue_components if self.data.native_loot_support is not None else None,
                        )
            return result
        except BaseException:
            self.native_ornn.abandon(sim)
            self.native_artifacts.abandon(sim)
            raise

    def _damage_from(self, result: CombatResult, winner_side: int) -> int:
        from engine.combat_children import ChildIdentity, identity_for

        # The authentic receipt belongs to the simulator, so result bodies
        # carry no authority merely by exposing a similarly named field.
        def contributes(unit):
            # Source TacticianDamage Override 0 on Elder-created actors (161.85).
            if getattr(unit, "native_tactician_damage", None) == 0:
                return False
            claimed = getattr(unit, "_native_combat_child", None)
            sim = claimed.sim if type(claimed) is ChildIdentity else None
            identity = identity_for(sim, unit) if sim is not None else None
            return identity is None or identity.profile.tactician_damage != 0

        survivors = [
            (u.champion.cost, u.star_level)
            for u in result.survivors
            if u.team == winner_side and contributes(u)
        ]
        return economy.round_damage(self.config, self.round_id, survivors)

    def _clone_board(
        self, source: PlayerState, team: int, *, include_wisp_rewards=True
    ) -> list[UnitInstance]:
        """Copy a player's fielded board so a ghost fight cannot touch the original.

        Positions are derived from the source's own-frame hexes directly rather
        than by calling ``deploy_for_combat``, which would move the real units.
        """
        rider_context = sprykin_ownership.project_context(source, self.round_id.stage)
        wisp_ownership.validate_wisp_ownership_combat_projection(source, self.round_id)
        rival.validate_rival_combat_projection(source)
        wisp_effects.validate_wisp_effect_combat_projection(source, self.round_id)
        owner_bonuses = source.augment_bonuses()
        from engine.combat_ownership import owner_augment_ids
        from engine.set18_coven import owner_bonuses as coven_owner_bonuses

        owned_augment_ids = owner_augment_ids(source)
        from engine.augment_lifecycle import combat_state

        augment_state = combat_state(source)
        from engine.set18_teemo import native_profile

        native_owned_domain = self.data.native_artifacts is not None or native_profile(self.data) is not None
        clones: list[UnitInstance] = []
        for own_hex in sorted(source.board):
            original = source.board[own_hex]
            clone = UnitInstance(
                original.champion,
                original.star_level,
                original.items,
                item_grants=original.item_grants,
                temporary_ownership_known=original.temporary_ownership_known,
                temporary_unit_lease=original.temporary_unit_lease,
                temporary_item_grants=original.temporary_item_grants,
                registry=self.registry,
                owned_fourth_star=original.owned_fourth_star,
                **({'native_owned_actor_id': original.native_owned_actor_id,
                    'native_artifact_refs': original.native_artifact_refs}
                   if native_owned_domain else {}),
            )
            if self.data.native_artifacts is not None:
                from engine.native_context import current_owner_context

                clone.native_artifact_defaults = self.data.native_artifacts.constructor_defaults
                clone.set_native_artifact_context(current_owner_context(source))
                from engine.native_hull import readonly_facts_for_unit

                history = source.native_artifact_ledger
                clone.native_artifact_planning_fact_provider = lambda clone=clone, history=history: readonly_facts_for_unit(history, clone)
            row, col = axial_to_offset(own_hex)
            clone.position = self.board.to_combat(team, row - self.board.half_rows, col)
            clone.team = team
            # A ghost is a copy of the *player*, augments included -- omitting
            # them would make ghost fights systematically easier than the real
            # board they are standing in for.
            bonuses = owner_bonuses.merged_with(unit_bonuses(source.augments, clone, player=source))
            clone.set_owner_bonuses(coven_owner_bonuses(source, clone, bonuses))
            clone._combat_owner_augment_ids = owned_augment_ids
            clone._combat_augment_state = augment_state
            clone.add_permanent_bonuses(original.permanent_bonuses)
            clone.emerald_choice = original.emerald_choice
            clone.granted_traits = original.granted_traits
            from engine.alpha import project

            project(original, clone, source)
            clones.append(clone)
        from engine.set18_elderwood import attach_placements

        attach_placements(source, clones, self.board, team, remember=False)
        deployed = rival.attach_rival_context(source, clones)
        reward_deployed = (
            wisp_rewards.attach_wisp_context(source, deployed, allow_unknown=True)
            if include_wisp_rewards
            else deployed
        )
        deployed = wisp_effects.attach_wisp_effect_context(
            source,
            reward_deployed,
            source_role="owner" if include_wisp_rewards else "ghost_source",
            side=team,
        )

        deployed = fae.attach_context(source, wisp_ownership.attach_wisp_ownership_context(
            source,
            deployed,
            side=team,
            source_role="owner" if include_wisp_rewards else "ghost_source",
        ), team)
        if rider_context is None:
            return deployed
        mapped = {source.board[slot].uid: clone.uid
                  for slot, clone in zip(sorted(source.board), clones, strict=True)}
        context = replace(rider_context,
                          ordinary_rider_uid=(mapped[rider_context.ordinary_rider_uid]
                                              if rider_context.ordinary_rider_uid is not None else None),
                          augment_rider_uid=(mapped[rider_context.augment_rider_uid]
                                             if rider_context.augment_rider_uid is not None else None))
        return sprykin_ownership.SprykinDeployment(
            deployed, getattr(deployed, "rival_context", None), sprykin_context=context,
            fae_context=getattr(deployed, "fae_context", None),
            wisp_context=getattr(deployed, "wisp_context", None),
            wisp_effect_context=getattr(deployed, "wisp_effect_context", None),
            wisp_ownership_context=getattr(deployed, "wisp_ownership_context", None))

    # -- elimination ------------------------------------------------------

    def _eliminate_dead(self) -> None:
        newly_dead = [p for p in self.players if not p.alive and p.placement is None]
        if not newly_dead:
            return
        # Everyone knocked out this round shares the next placements down; ties
        # break by remaining HP (all zero here) then seat, deterministically.
        remaining = len([p for p in self.players if p.placement is None])
        newly_dead.sort(key=lambda p: p.player_id)
        for offset, player in enumerate(newly_dead):
            placement = remaining - offset
            player.placement = placement
            self.placements[player.player_id] = placement
            from engine.augment_lifecycle import on_elimination

            on_elimination(self.players, player)
            player.release_all_to_pool(self.pool)
            log.debug(
                "player %d eliminated in %s at placement %d",
                player.player_id,
                self.round_id,
                placement,
            )

    def _finalise_placements(self) -> None:
        survivors = [p for p in self.players if p.placement is None]
        # Highest HP first; seat id breaks ties so results stay reproducible.
        survivors.sort(key=lambda p: (-p.hp, p.player_id))
        for offset, player in enumerate(survivors):
            player.placement = offset + 1
            self.placements[player.player_id] = player.placement

    def __repr__(self) -> str:
        return f"<Match round={self.round_id} alive={len(self.living_players)}>"


def _empty_result() -> CombatResult:
    """Result of a fight where neither side fielded anything."""
    return CombatResult(
        winner=None,
        survivors=(),
        duration=0.0,
        ticks=0,
        log=CombatLog(),
        timed_out=False,
    )


# --- convenience ---------------------------------------------------------


def run_match(
    data: GameData,
    policy_factory: Callable[[int], Policy],
    *,
    seed: int = 0,
    registry: ItemRegistry | None = None,
) -> MatchResult:
    """Build 8 seats from ``policy_factory(seat_index)`` and play a full game."""
    structure = data.config.round_structure
    policies = [policy_factory(i) for i in range(structure.players)]
    return Match(data, policies, seed=seed, registry=registry).run()

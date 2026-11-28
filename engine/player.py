"""``PlayerState``: one seat's board, bench, gold, HP and items (doc 03 sec 2.10).

The methods here are the planning-phase primitives from doc 03 sec 3.2 -- buy,
sell, move, equip, reroll, buy XP. They are the *same* primitives the RL action
space calls and that a human-facing UI would call, so each one validates its
inputs and **raises** :class:`IllegalAction` rather than silently ignoring a bad
request. That lets the RL wrapper mask illegal actions cleanly instead of
learning from no-ops.

Board coordinates are :class:`~engine.hexgrid.Hex` keys in the player's own
frame (the team-0 half-board). :meth:`PlayerState.deploy_for_combat` mirrors
them onto whichever side the player occupies in a given fight.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field, replace
from typing import Iterable, Iterator, Sequence

from engine import (
    augment_programs,
    board_transitions,
    economy,
    fae,
    rival,
    set18_greenfather,
    set18_rival_native,
    shop_traits,
    sprykin_ownership,
    trait_effects,
    wisp_effects,
    wisp_rewards,
)
from engine import augments as augment_hooks
from engine.economy import RoundId, StreakType
from engine.hexgrid import Board, Hex, axial_to_offset
from engine.items import (
    ItemError,
    ItemRegistry,
    generated_item_eligible,
    generated_item_policy,
)
from engine.schema import AugmentDef, GameData, ItemDef, RealmOffering
from engine.shop import SharedPool, Shop, ShopError
from engine.traits import used_team_slots
from engine.unit import UnitInstance

# Riot's own variable name on the three Tactician items. Read as data rather
# than matched by item id, so a fourth such item needs no code change.
MAX_ARMY_SIZE_PARAM = "MaxArmySizeIncrease"

# The one item that grants other items; it occupies all three slots. Matched
# by behaviour id, not item id: Set 18's live `DA_ThiefsGloves` shares its
# legacy twin's behaviour (doc 99 entry 161.13).
THIEFS_GLOVES_EFFECT = "item_TFT_Item_ThiefsGloves"

MAX_STAR_LEVEL = 3
COPIES_TO_UPGRADE = 3
_NATIVE_HEALTH_UNSET = object()
_NATIVE_CONTEXT_UNSET = object()
_NATIVE_INVENTORY_UNSET = object()


class IllegalAction(ValueError):
    """Raised when a requested planning-phase action is not legal."""


@dataclass
class PlayerState:
    """Everything one player owns."""

    data: GameData
    registry: ItemRegistry
    player_id: int = 0
    name: str = ""

    gold: int = 0
    level: int = 1
    xp: int = 0
    hp: int = 100
    streak_count: int = 0
    streak_type: StreakType = "none"
    placement: int | None = None

    board: dict[Hex, UnitInstance] = field(default_factory=dict)
    bench: list[UnitInstance | None] = field(default_factory=list)
    item_bag: list[ItemDef] = field(default_factory=list)
    augments: list[AugmentDef] = field(default_factory=list)
    # Set by the match at a reveal round and cleared by :meth:`pick_augment`.
    augment_offer: tuple[AugmentDef, ...] = ()
    lucky_chest_offer: object | None = None
    augment_progress: dict[str, augment_programs.AugmentProgramProgress] = field(
        default_factory=dict
    )
    augment_round: tuple[int, int, str] | None = None
    # Realm-of-the-Gods draft: what is still on the table when this seat's turn
    # comes, and what it took. The *match* owns the shared line-up; this is the
    # seat's view of it, and ``taken_offering`` is how the match learns what
    # was removed without needing a callback into it.
    # Running state for between-rounds traits (Anima's Tech, Oracle's round
    # counter, Factory New's armoury cadence). Keyed by trait, kept as floats
    # so a partial accumulation survives a round.
    trait_progress: dict[str, float] = field(default_factory=dict)
    # Rerolls owed by a trait, spent before gold is (Timebreaker).
    free_rerolls: int = 0
    encounter_xp_delta: int = 0
    wisp_combat_state: wisp_rewards.WispCombatState | None = None
    wisp_effect_state: wisp_effects.WispEffectState | None = None
    wisp_ownership_state: object | None = None
    rival_progress: rival.RivalProgress | None = None
    rival_evolution: set18_rival_native.EvolutionState | None = None
    fae_progress: fae.FaeProgress | None = None
    sprykin_rider_state: object | None = None
    native_loot_state: object | None = None
    native_trait_grant_state: object | None = None
    shop_trait_state: shop_traits.ShopTraitState | None = None
    realm_offer: tuple[RealmOffering, ...] = ()
    taken_offering: RealmOffering | None = None
    # A carousel champion is drawn from the shared pool before the player sees
    # it.  If the bench is full, TFT converts that champion to gold instead of
    # retaining a UnitInstance; Match uses this flag to return the unowned copy
    # when it reconciles the pick (doc 99 entry 156).
    realm_pick_was_sold: bool = False
    shop: Shop = field(init=False)
    hex_board: Board = field(default_factory=Board)
    # Append optional native fields to preserve legacy positional construction.
    # None is an unobserved maximum or the legacy health model.
    native_max_hp: int | None = _NATIVE_HEALTH_UNSET
    native_teemo_state: object | None = None
    native_artifact_planning_context: object | None = _NATIVE_CONTEXT_UNSET
    native_artifact_ledger: object | None = _NATIVE_INVENTORY_UNSET
    native_artifact_bag_refs: tuple | None = _NATIVE_INVENTORY_UNSET
    native_armory_state: object | None = _NATIVE_INVENTORY_UNSET
    native_ornn_states: object | None = _NATIVE_INVENTORY_UNSET
    greenfather_board: set18_greenfather.GreenfatherBoard | None = None
    avatar_seed: int = 0
    avatar_draws: int = 0
    draven_bounty: object | None = None
    match_adaptor_enabled: bool = False
    elderwood_placements: tuple[Hex | None, ...] | None = None
    offgrid_champions: tuple[UnitInstance, ...] = ()

    def avatar_origin(self) -> str | None:
        from engine.set18_avatar import chosen_origin, program_for

        program = program_for(self.data)
        return chosen_origin(program, self.all_units) if program is not None else None

    def _avatar_refresh_options(self) -> dict:
        origin = self.avatar_origin()
        return {"avatar_origin": origin} if origin is not None else {}

    def __post_init__(self) -> None:
        config = self.data.config
        from engine.set18_teemo import native_profile

        profile = native_profile(self.data)
        if self.native_max_hp is _NATIVE_HEALTH_UNSET:
            self.native_max_hp = config.starting_hp if profile is not None else None
        from engine import wisp_ownership

        if self.wisp_ownership_state is None:
            self.wisp_ownership_state = wisp_ownership.fresh_wisp_ownership_state(
                self.data
            )
        wisp_ownership.validate_wisp_ownership_state(
            self.data, self.wisp_ownership_state
        )
        if self.wisp_effect_state is None:
            self.wisp_effect_state = wisp_effects.fresh_wisp_effect_state(self.data)
        wisp_effects.validate_wisp_effect_state(self.data, self.wisp_effect_state)
        if self.wisp_combat_state is None:
            self.wisp_combat_state = wisp_rewards.fresh_wisp_combat_state(self.data)
        wisp_rewards.validate_wisp_combat_state(self.data, self.wisp_combat_state)
        if self.rival_progress is None:
            self.rival_progress = rival.fresh_rival_progress(self.data)
        rival.validate_rival_progress(self.data, self.rival_progress)
        if self.fae_progress is None:
            self.fae_progress = fae.fresh_fae_progress(self.data)
        fae.validate_fae_progress(self.data, self.fae_progress)
        if self.shop_trait_state is None:
            self.shop_trait_state = shop_traits.fresh_shop_trait_state(self.data)
        if self.sprykin_rider_state is None:
            self.sprykin_rider_state = sprykin_ownership.initial_state(self.data)
        sprykin_ownership.validate_player(self)
        if self.native_loot_state is not None:
            from engine.native_loot import dump_owned_loot_state, parse_owned_loot_state

            parse_owned_loot_state(
                dump_owned_loot_state(self.native_loot_state),
                self.data.loot_rules,
                self.player_id,
            )
        from engine import native_trait_grants

        if self.native_trait_grant_state is None:
            self.native_trait_grant_state = native_trait_grants.initial_state(
                self.data,
                history_known=not native_trait_grants.has_owned_native_augments(self),
            )
        native_trait_grants.validate_player(self)
        self.shop = Shop(config, data=self.data)
        if not self.bench:
            self.bench = [None] * config.bench_size
        if type(self.offgrid_champions) is not tuple:
            raise ValueError("native off-grid ownership must be an ordered tuple")
        if self.offgrid_champions:
            if ((self.data.native_schedule or {}).get("ChampionPickupOverflowOffGrid") is not True
                    or any(not isinstance(unit, UnitInstance)
                           or self.data.champions.get(unit.champion.id) is not unit.champion
                           or unit.champion.pool_id not in self.data.pool_champion_ids
                           or unit.temporary_unit_lease is not None
                           for unit in self.offgrid_champions)):
                raise ValueError("invalid native off-grid champion ownership")
            if len({id(unit) for unit in self.all_units}) != len(self.all_units):
                raise ValueError("duplicate native off-grid champion ownership")
        if self.gold == 0:
            self.gold = config.starting_gold
        if self.hp == 100:
            self.hp = config.starting_hp
        if self.native_teemo_state is not None:
            from engine.teemo_forage import (
                dump_owned_forage_state,
                parse_owned_forage_state,
            )

            if profile is None:
                raise ValueError("native Teemo history requires its source profile")
            parse_owned_forage_state(
                dump_owned_forage_state(self.native_teemo_state), self.player_id
            )
        # Match owns the forage RNG seed.  A standalone player cannot invent it.
        if self.native_max_hp is not None:
            from engine.army_health import validate_max_health

            validate_max_health(self.native_max_hp, self.hp, allow_unknown=False)
        self.name = self.name or f"P{self.player_id}"
        self._own_hexes = frozenset(self.hex_board.half_board_hexes(0))
        if self.elderwood_placements is not None:
            from engine.set18_elderwood import project_placements

            project_placements(self)
        from engine.native_artifacts import NativeArtifactSourceContext

        if self.native_artifact_planning_context is _NATIVE_CONTEXT_UNSET:
            self.native_artifact_planning_context = (
                NativeArtifactSourceContext(
                    army_uid=self.player_id, army_gold=self.gold
                )
                if self.data.native_artifacts is not None
                else None
            )
        context = self.native_artifact_planning_context
        if context is not None and (
            self.data.native_artifacts is None
            or type(context) is not NativeArtifactSourceContext
            or context.army_uid not in (None, self.player_id)
        ):
            raise ValueError("native artifact context requires actual source owner")
        enabled = self.data.native_artifacts is not None
        from engine.native_armory import NativeArmoryState
        from engine.native_artifact_ownership import empty_ledger

        if self.native_artifact_ledger is _NATIVE_INVENTORY_UNSET:
            self.native_artifact_ledger = (
                empty_ledger(self.player_id) if enabled else None
            )
        if self.native_armory_state is _NATIVE_INVENTORY_UNSET:
            self.native_armory_state = (
                NativeArmoryState(self.player_id) if enabled else None
            )
        if self.native_artifact_bag_refs is _NATIVE_INVENTORY_UNSET:
            self.native_artifact_bag_refs = (
                (None,) * len(self.item_bag) if enabled else None
            )
        if self.native_ornn_states is _NATIVE_INVENTORY_UNSET:
            self.native_ornn_states = {} if enabled else None
        if not enabled and any(
            value is not None
            for value in (
                self.native_artifact_ledger,
                self.native_artifact_bag_refs,
                self.native_armory_state,
                self.native_ornn_states,
            )
        ):
            raise ValueError("native inventory fields require complete source catalogs")
        if enabled:
            from collections.abc import Mapping

            from engine.native_inventory import (
                key_bench_claims,
                validate_owned_inventory,
            )
            from engine.set18_ornn import (
                OwnedOrnnState,
                dump_ornn_state,
                parse_ornn_state,
            )

            validate_owned_inventory(self)
            key_bench_claims(self)
            states = self.native_ornn_states
            if states is not None:
                if not isinstance(states, Mapping):
                    raise ValueError("native Ornn histories require an owned mapping")
                for uid, state in states.items():
                    if (
                        type(uid) is not int
                        or uid < 0
                        or type(state) is not OwnedOrnnState
                    ):
                        raise ValueError("native Ornn history identity differs")
                    parse_ornn_state(
                        dump_ornn_state(state),
                        owner_army_uid=self.player_id,
                        original_owned_uid=uid,
                    )
                self.native_ornn_states = dict(states)
            self.registry.bind_native_policies(
                self.data.native_armories.raw.get("inventory_item_policies")
            )
            for unit in self.all_units:
                self.registry.validate_loadout(
                    [item.id for item in unit.items],
                    item_grants=unit.item_grants,
                    temporary_item_grants=unit.temporary_item_grants,
                )
        if enabled or profile is not None:
            from engine.native_inventory import (
                NativeInventoryHistory,
                inventory_owned_actor_ids,
                inventory_physical_item_ids,
                reserve_owned_actor_ids,
                validate_armory_outcome_bindings,
            )
            from engine.native_item_grants import reserve_physical_item_ids

            history = NativeInventoryHistory(
                self.native_artifact_ledger,
                self.native_artifact_bag_refs,
                self.native_armory_state,
                None
                if self.native_ornn_states is None
                else tuple(sorted(self.native_ornn_states.items())),
                self.native_artifact_planning_context,
            )
            actor_ids = inventory_owned_actor_ids(
                self, history, self.native_teemo_state
            )
            validate_armory_outcome_bindings(history.ledger,history.armory_state)
            reserve_physical_item_ids(inventory_physical_item_ids(history))
            reserve_owned_actor_ids(actor_ids)
        if enabled:
            from engine.native_context import bind_owned_unit

            for unit in self.all_units:
                bind_owned_unit(self, unit)

    # -- derived views ----------------------------------------------------

    @property
    def config(self):
        return self.data.config

    @property
    def alive(self) -> bool:
        return self.hp > 0

    @property
    def max_board_units(self) -> int:
        """Current prospective-board capacity, including registered structural rules."""
        return self.capacity_for_board(self.board.values())

    @property
    def board_slots_used(self) -> int:
        """Occupied team slots; one physical body may consume several (161.42)."""
        return used_team_slots(self.board.values())

    def board_fits(self, units: Iterable[UnitInstance]) -> bool:
        """Whether this complete prospective membership fits, without mutation."""
        units = tuple(units)
        return used_team_slots(units) <= self.capacity_for_board(units)

    def capacity_for_board(self, units) -> int:
        return board_transitions.capacity_for_board(self, units)

    @property
    def extra_board_slots_from_items(self) -> int:
        """Extra team size granted by equipped and bagged Tactician items."""
        held = [item for unit in self.all_units for item in unit.items]
        return sum(
            int(item.params.get(MAX_ARMY_SIZE_PARAM, 0))
            for item in held + list(self.item_bag)
        )

    @property
    def board_units(self) -> list[UnitInstance]:
        """Fielded units, ordered by position for deterministic iteration."""
        return [self.board[h] for h in sorted(self.board)]

    @property
    def bench_units(self) -> list[UnitInstance]:
        return [u for u in self.bench if u is not None]

    @property
    def all_units(self) -> list[UnitInstance]:
        return [*self.board_units, *self.bench_units, *self.offgrid_champions]

    def can_set_emerald_partner(self, unit: UnitInstance | None) -> bool:
        from engine.emerald_pairing import can_set

        return can_set(self, unit)

    def set_emerald_partner(self, unit: UnitInstance | None) -> None:
        from engine.emerald_pairing import set_choice

        set_choice(self, unit)

    @property
    def alpha_capacity(self) -> int:
        from engine.alpha import capacity

        return capacity(self)

    def can_set_sprykin_rider(self, mode: str, unit: UnitInstance | None) -> bool:
        return sprykin_ownership.can_set(self, mode, unit)

    def set_sprykin_rider(self, mode: str, unit: UnitInstance | None):
        return sprykin_ownership.commit_choice(
            self, sprykin_ownership.prepare_choice(self, mode, unit)
        )

    def can_set_alpha(self, slot: int, unit: UnitInstance | None) -> bool:
        from engine.alpha import can_set

        return can_set(self, slot, unit)

    def set_alpha(self, slot: int, unit: UnitInstance | None) -> None:
        from engine.alpha import set_choice

        set_choice(self, slot, unit)

    @property
    def free_bench_slots(self) -> list[int]:
        if self.data.native_artifacts is not None:
            from engine.native_inventory import key_bench_claims

            claims = key_bench_claims(self)
            if claims is None:
                return []
        else:
            claims = {}
        return [
            i for i, slot in enumerate(self.bench) if slot is None and i not in claims
        ]

    @property
    def free_board_hexes(self) -> list[Hex]:
        return sorted(h for h in self._own_hexes if h not in self.board)

    def move_elderwood_plant(self, index: int, target: Hex) -> None:
        from engine.set18_elderwood import plan_plant_move

        try:
            self.elderwood_placements = plan_plant_move(self, index, target)
        except ValueError as error:
            raise IllegalAction(str(error)) from error

    def __iter__(self) -> Iterator[UnitInstance]:
        return iter(self.all_units)

    # -- buying -----------------------------------------------------------

    @property
    def wisp_state(self):
        return self.shop.wisp_state

    @wisp_state.setter
    def wisp_state(self, value):
        from engine import wisps

        wisps.validate_wisp_state(self.data, value)
        self.shop.wisp_state = value

    @property
    def shop_guarantee_state(self):
        return self.shop.guarantee_state

    @shop_guarantee_state.setter
    def shop_guarantee_state(self, value):
        from engine.shop_offers import validate_shop_guarantee_state

        validate_shop_guarantee_state(self.data, value)
        self.shop.guarantee_state = value

    def preview_wisp_purchase(self, pool, rng, context):
        from engine import wisps

        return wisps.prepare_wisp_purchase(self, pool, rng, context)

    def can_purchase_wisp(self, pool, rng, context):
        from engine import wisps

        try:
            self.preview_wisp_purchase(pool, rng, context)
        except (wisps.WispError, ShopError):
            return False
        return True

    def purchase_wisp(self, pool, rng, context):
        from engine import wisps

        return wisps.commit_wisp_purchase(
            self, pool, rng, self.preview_wisp_purchase(pool, rng, context)
        )

    def cost_of_slot(self, slot: int) -> int:
        champion_id = self.shop.peek(slot)
        if champion_id is None:
            raise IllegalAction(f"shop slot {slot} is empty")
        return self.data.champions[champion_id].cost

    def can_buy(self, slot: int) -> bool:
        try:
            self.preview_buy(slot)
        except IllegalAction:
            return False
        return True

    def preview_buy(self, slot: int, pool: SharedPool | None = None):
        from engine.augment_lifecycle import shop_locked

        if shop_locked(self):
            raise IllegalAction("this player's shop is temporarily disabled")
        return board_transitions.plan_owned_transition(
            self, "buy", slot=slot, pool=pool
        )

    def _check_buy(self, slot: int) -> str:
        self.preview_buy(slot)
        return self.shop.peek(slot)

    def buy(self, slot: int, pool: SharedPool | None = None) -> UnitInstance:
        """Commit the exact purchase/cascade/reflow only after full validation."""
        return board_transitions.commit_owned_transition(
            self, self.preview_buy(slot, pool), pool
        )

    def _highest_star(self, champion_id: str) -> UnitInstance | None:
        candidates = [u for u in self.all_units if u.champion.id == champion_id]
        if not candidates:
            return None
        return max(candidates, key=lambda u: u.star_level)

    def grant_champion(self, champion_id: str, pool: SharedPool, *, star_level: int = 1) -> UnitInstance | None:
        """Deliver a pool-backed champion or decline the entire grant."""
        try:
            plan = board_transitions.plan_owned_transition(
                self, "grant", champion_id=champion_id, pool=pool, star_level=star_level
            )
        except IllegalAction:
            return None
        return board_transitions.commit_owned_transition(self, plan, pool)

    def _trim_bench_overflow(self) -> None:
        """Collapse the temporary overflow slot used by an immediate combine."""
        size = self.config.bench_size
        if len(self.bench) <= size:
            return
        stranded = [u for u in self.bench[size:] if u is not None]
        del self.bench[size:]
        for unit in stranded:
            free = self.free_bench_slots
            if not free:
                raise IllegalAction(
                    f"{self.name}'s bench overflowed and {unit.name} has nowhere "
                    "to go -- this indicates a combine bookkeeping bug"
                )
            self.bench[free[0]] = unit

    # -- combining --------------------------------------------------------

    def _units_of(self, champion_id: str, star_level: int) -> list[UnitInstance]:
        return [
            u
            for u in self.all_units
            if u.champion.id == champion_id and u.star_level == star_level
        ]

    def _would_upgrade(self, champion_id: str) -> bool:
        """Whether buying one more copy immediately triggers a combine."""
        return len(self._units_of(champion_id, 1)) >= COPIES_TO_UPGRADE - 1

    def _resolve_upgrades(self, champion_id: str, pool: SharedPool | None) -> None:
        plan = board_transitions.plan_owned_transition(
            self, "upgrades", champion_id=champion_id, pool=pool
        )
        board_transitions.commit_owned_transition(self, plan, pool)

    def _combine(self, group: Sequence[UnitInstance], pool: SharedPool | None) -> None:
        plan = board_transitions.plan_owned_transition(
            self, "combine", group=group, pool=pool
        )
        board_transitions.commit_owned_transition(self, plan, pool)

    # -- selling ----------------------------------------------------------

    def sell(self, unit: UnitInstance, pool: SharedPool | None = None) -> int:
        return board_transitions.commit_owned_transition(
            self, self.preview_sell(unit, pool), pool
        )

    def preview_sell(self, unit: UnitInstance, pool: SharedPool | None = None):
        return board_transitions.plan_owned_transition(
            self, "sell", unit=unit, pool=pool
        )

    def can_sell(self, unit: UnitInstance, pool: SharedPool | None = None) -> bool:
        try:
            self.preview_sell(unit, pool)
        except IllegalAction:
            return False
        return True

    def sell_bench_slot(self, index: int, pool: SharedPool | None = None) -> int:
        if not 0 <= index < len(self.bench):
            raise IllegalAction(f"bench slot {index} is out of range")
        unit = self.bench[index]
        if unit is None:
            raise IllegalAction(f"bench slot {index} is empty")
        return self.sell(unit, pool)

    def sell_board_hex(self, hex_: Hex, pool: SharedPool | None = None) -> int:
        unit = self.board.get(hex_)
        if unit is None:
            raise IllegalAction(f"no unit on {hex_}")
        return self.sell(unit, pool)

    def _remove_unit(self, unit: UnitInstance, pool: SharedPool | None) -> None:
        hex_ = self._hex_of(unit)
        if hex_ is not None:
            del self.board[hex_]
        else:
            for i, benched in enumerate(self.bench):
                if benched is unit:
                    self.bench[i] = None
                    break
            else:
                raise IllegalAction(
                    f"{unit.name} is not on this player's board or bench"
                )
        unit.alpha_choice = None
        unit.emerald_choice = False
        if pool is not None:
            pool.return_to_pool(unit.champion.id, unit.pool_copies)

    def _hex_of(self, unit: UnitInstance) -> Hex | None:
        for hex_, placed in self.board.items():
            if placed is unit:
                return hex_
        return None

    # -- moving -----------------------------------------------------------

    def _check_move_to_board(self, bench_index: int, hex_: Hex):
        self.preview_move_to_board(bench_index, hex_)
        return self.bench[bench_index], self.board.get(hex_)

    def preview_move_to_board(self, bench_index: int, hex_: Hex):
        return board_transitions.plan_owned_transition(
            self, "move_to_board", bench_index=bench_index, hex_=hex_
        )

    def can_move_to_board(self, bench_index: int, hex_: Hex) -> bool:
        try:
            self.preview_move_to_board(bench_index, hex_)
        except IllegalAction:
            return False
        return True

    def move_to_board(self, bench_index: int, hex_: Hex) -> None:
        board_transitions.commit_owned_transition(
            self, self.preview_move_to_board(bench_index, hex_)
        )

    def move_to_bench(self, hex_: Hex, bench_index: int | None = None) -> None:
        board_transitions.commit_owned_transition(
            self, self.preview_move_to_bench(hex_, bench_index)
        )

    def preview_move_to_bench(self, hex_: Hex, bench_index: int | None = None):
        return board_transitions.plan_owned_transition(
            self, "move_to_bench", hex_=hex_, bench_index=bench_index
        )

    def can_move_to_bench(self, hex_: Hex, bench_index: int | None = None) -> bool:
        try:
            self.preview_move_to_bench(hex_, bench_index)
        except IllegalAction:
            return False
        return True

    def move_on_board(self, source: Hex, destination: Hex) -> None:
        board_transitions.commit_owned_transition(
            self, self.preview_move_on_board(source, destination)
        )

    def preview_move_on_board(self, source: Hex, destination: Hex):
        return board_transitions.plan_owned_transition(
            self, "move_on_board", hex_=source, destination=destination
        )

    def can_move_on_board(self, source: Hex, destination: Hex) -> bool:
        try:
            self.preview_move_on_board(source, destination)
        except IllegalAction:
            return False
        return True

    def _check_own_hex(self, hex_: Hex) -> None:
        if hex_ not in self._own_hexes:
            raise IllegalAction(
                f"{hex_} is not on {self.name}'s half-board "
                f"(rows {self.hex_board.half_rows}-{self.hex_board.rows - 1})"
            )

    # -- items ------------------------------------------------------------

    def equip_from_bag(self, item_id: str, unit: UnitInstance, *, pool: SharedPool | None = None) -> ItemDef:
        incoming = self.data.items.get(item_id)
        completed = board_transitions.commit_owned_transition(
            self, self.preview_equip_from_bag(item_id, unit, pool=pool), pool
        )
        augment_hooks.on_craft(self, incoming, completed)
        return completed

    def preview_equip_from_bag(self, item_id: str, unit: UnitInstance, *, pool: SharedPool | None = None):
        item = next((item for item in self.item_bag if item.id == item_id), None)
        return board_transitions.plan_owned_transition(
            self, "equip", unit=unit, item_id=item_id,
            pool=pool if item and item.params.get("InstantUse") == "duplicate_champion" else None,
        )

    def can_equip_from_bag(self, item_id: str, unit: UnitInstance, *, pool: SharedPool | None = None) -> bool:
        try:
            self.preview_equip_from_bag(item_id, unit, pool=pool)
        except IllegalAction:
            return False
        return True

    def equip_occurrence_from_bag(self, bag_index: int, unit: UnitInstance, *, pool: SharedPool | None = None) -> ItemDef:
        plan = self.preview_equip_occurrence_from_bag(bag_index, unit, pool=pool)
        incoming = self.item_bag[bag_index]
        completed = board_transitions.commit_owned_transition(self, plan, pool)
        augment_hooks.on_craft(self, incoming, completed)
        return completed

    def preview_equip_occurrence_from_bag(self, bag_index: int, unit: UnitInstance, *, pool: SharedPool | None = None):
        item = self.item_bag[bag_index] if type(bag_index) is int and 0 <= bag_index < len(self.item_bag) else None
        return board_transitions.plan_owned_transition(
            self, "equip", unit=unit, bag_index=bag_index,
            pool=pool if item and item.params.get("InstantUse") == "duplicate_champion" else None,
        )

    def can_equip_occurrence_from_bag(self, bag_index: int, unit: UnitInstance, *, pool: SharedPool | None = None) -> bool:
        try:
            self.preview_equip_occurrence_from_bag(bag_index, unit, pool=pool)
        except IllegalAction:
            return False
        return True

    def _loadout_is_legal(self, item_ids: list[str]) -> bool:
        try:
            self.registry.validate_loadout(item_ids)
        except ItemError:
            return False
        return True

    def _take_from_bag(self, item_id: str) -> ItemDef:
        for i, item in enumerate(self.item_bag):
            if item.id == item_id:
                if self.data.native_artifacts is not None:
                    refs = self.native_artifact_bag_refs
                    if (
                        refs is None
                        or len(refs) != len(self.item_bag)
                        or refs[i] is not None
                    ):
                        raise IllegalAction(
                            "native item removal requires an owned transition"
                        )
                    self.native_artifact_bag_refs = (*refs[:i], *refs[i + 1 :])
                return self.item_bag.pop(i)
        raise IllegalAction(f"{self.name} has no {item_id!r} in the item bag")

    def _preflight_item_addition(self, item_id):
        if (item_id in {"DA_Consumable_ItemRemover", "DA_Consumable_GoldenItemRemover"}
                and any(item.id == "DA_Consumable_GoldenItemRemover" and item.params.get("Reusable")
                        for item in self.item_bag)):
            item_id = "DA_Reforger"
        item = self.registry.get(item_id)
        if item.native_artifact is not None:
            raise IllegalAction("native artifact grants require a physical grant receipt")
        refs = self.native_artifact_bag_refs
        if self.data.native_artifacts is not None:
            from engine.native_inventory import (
                validate_item_holder,
                validate_owned_inventory,
            )

            try:
                observed = validate_owned_inventory(self)
                if not observed.known:
                    raise ValueError("native inventory references unavailable")
                validate_item_holder((*self.item_bag, item), self.registry.native_item_policies,
                    capacity=self.data.native_armories.native_defaults["item_holder_capacity"])
            except ValueError as error:
                raise IllegalAction(str(error)) from error
            refs = (*observed.bag_refs, None)
        return item, refs

    def can_add_item(self, item_id: str) -> bool:
        try:
            self._preflight_item_addition(item_id)
        except (IllegalAction, ItemError):
            return False
        return True

    def add_item(self, item_id: str) -> None:
        item, refs = self._preflight_item_addition(item_id)
        if self.data.native_artifacts is not None:
            self.native_artifact_bag_refs = refs
        if item.id == "DA_Consumable_GoldenItemRemover" and item.params.get("Reusable"):
            reforger = self.registry.get("DA_Reforger")
            self.item_bag[:] = [reforger if held.id == "DA_Consumable_ItemRemover" else held for held in self.item_bag]
        self.item_bag.append(item)

    # -- augments ---------------------------------------------------------

    def offer_augments(self, choices: Sequence[AugmentDef]) -> None:
        """Present ``choices`` for this player to pick from (doc 01 sec 8)."""
        self.augment_offer = tuple(choices)

    @property
    def has_pending_augment(self) -> bool:
        return bool(self.augment_offer)

    def pick_augment(self, index: int, pool: SharedPool | None = None) -> AugmentDef:
        """Take one of the offered augments and fire its on-pick effect.

        Picking is permanent: augments are never sold or swapped, which is why
        nothing here mirrors :meth:`sell`.
        """
        if not self.augment_offer:
            raise IllegalAction(f"{self.name} has no augment offer pending")
        if not 0 <= index < len(self.augment_offer):
            raise IllegalAction(
                f"augment choice {index} is out of range "
                f"(0..{len(self.augment_offer) - 1})"
            )
        chosen = self.augment_offer[index]
        augment_hooks.validate_on_pick(chosen, pool, data=self.data, player=self)
        self.augment_offer = ()
        self.augments.append(chosen)
        augment_hooks.apply_on_pick(self, chosen, pool)
        return chosen

    def augment_bonuses(self, unit=None):
        """Held-augment stats, with optional combat-start holder conditions."""
        bonuses = augment_hooks.board_bonuses(self.augments, player=self)
        if unit is not None:
            bonuses = bonuses.merged_with(augment_hooks.unit_bonuses(self.augments, unit, player=self))
        return bonuses

    def consume_combat_potions(self) -> None:
        if any(
            key.startswith("single_use_item:")
            for unit in self.board_units
            for key in getattr(unit, "_effect_once", ())
        ):
            plan = board_transitions.plan_owned_transition(self, "consume_combat_potions")
            board_transitions.commit_owned_transition(self, plan)
            for unit in self.board_units:
                flags = getattr(unit, "_effect_once", None)
                if flags is not None:
                    flags.difference_update({key for key in flags if key.startswith("single_use_item:")})

    def can_choose_lucky_chest(self, index: int) -> bool:
        offer = self.lucky_chest_offer
        return (offer is not None and type(index) is int and 0 <= index < len(offer.options)
                and self.can_add_item(offer.options[index]))

    def choose_lucky_chest(self, index: int) -> ItemDef:
        return board_transitions.commit_owned_transition(
            self, board_transitions.plan_owned_transition(self, "choose_lucky_chest", slot=index)
        )

    # -- realm of the gods (carousel draft) -------------------------------

    def offer_realm(self, offerings: Sequence[RealmOffering]) -> None:
        """Present what is still un-taken when this seat's turn arrives."""
        self.realm_offer = tuple(offerings)

    @property
    def has_pending_offering(self) -> bool:
        return bool(self.realm_offer)

    def pick_offering(self, index: int) -> RealmOffering:
        """Commit the same complete plan used by the offering legality mask."""
        return board_transitions.commit_owned_transition(
            self, self.preview_pick_offering(index)
        )

    def preview_pick_offering(self, index: int):
        return board_transitions.plan_owned_transition(
            self, "pick_offering", slot=index
        )

    def can_pick_offering(self, index: int) -> bool:
        try:
            self.preview_pick_offering(index)
        except IllegalAction:
            return False
        return True

    def preview_choose_component_anvil(self, index, *, bag_limit=None):
        from engine.wisp_ownership import prepare_component_anvil_choice

        return prepare_component_anvil_choice(self, index, bag_limit=bag_limit)

    def can_choose_component_anvil(self, index, *, bag_limit=None):
        try:
            self.preview_choose_component_anvil(index, bag_limit=bag_limit)
        except IllegalAction:
            return False
        return True

    def choose_component_anvil(self, index, *, bag_limit=None):
        from engine.wisp_ownership import commit_component_anvil_choice

        return commit_component_anvil_choice(
            self, self.preview_choose_component_anvil(index, bag_limit=bag_limit)
        )

    @property
    def has_native_artifact_offer(self):
        from engine.native_armory_planning import has_native_artifact_offer
        return has_native_artifact_offer(self)

    def can_open_native_armory_key(self,key_uid):
        from engine.native_armory_planning import can_open_native_armory_key
        return can_open_native_armory_key(self,key_uid)

    def open_native_armory_key(self,key_uid):
        from engine.native_armory_planning import open_native_armory_key
        return open_native_armory_key(self,key_uid)

    def can_choose_native_artifact(self,index):
        from engine.native_armory_planning import can_choose_native_artifact
        return can_choose_native_artifact(self,index)

    def choose_native_artifact(self,index):
        from engine.native_armory_planning import choose_native_artifact
        return choose_native_artifact(self,index)

    # -- shop and XP ------------------------------------------------------

    def roll_shop(self, pool: SharedPool, rng: random.Random) -> list[str | None]:
        """Refresh the shop for free (start of a planning phase)."""
        from engine.augment_lifecycle import shop_locked
        from engine.shop_offers import validate_owned_shop_offer_facts

        validate_owned_shop_offer_facts(self)
        if shop_locked(self):
            return self.shop.slots
        return self.shop.roll(self.level, pool, rng, **self._avatar_refresh_options())

    def can_reroll(self) -> bool:
        """Is a reroll legal? Asks the same question ``reroll`` answers.

        Exists so the RL action mask can ask the engine instead of restating
        the rule. ``rl/action.py`` used to test ``gold >= reroll_cost``
        directly, which silently disagreed with the engine the moment free
        rerolls became real (doc 99 entry 160.86).
        """
        from engine.augment_lifecycle import shop_locked

        if getattr(self, "_native_reroll_inflight", None) is not None or shop_locked(self):
            return False
        return self.available_free_rerolls > 0 or self.gold >= self.config.reroll_cost

    @property
    def available_free_rerolls(self) -> int:
        """Legacy charges plus observed source-owned zero-cost entitlements."""
        from engine.set18_teemo import native_profile

        if native_profile(self.data) is None:
            return self.free_rerolls
        from engine.teemo_forage import available_rerolls

        return self.free_rerolls + available_rerolls(self)

    def reroll(self, pool: SharedPool, rng: random.Random) -> list[str | None]:
        """Commit refresh and payment before publishing a guarantee attempt."""
        from engine.augment_lifecycle import on_paid_reroll, shop_locked

        if shop_locked(self):
            raise IllegalAction("this player's shop is temporarily disabled")
        before = self.gold
        result = self._commit_reroll(pool, rng)
        on_paid_reroll(self, max(0, before - self.gold))
        augment_hooks.after_reroll(self, rng)
        return result

    def _commit_reroll(self, pool: SharedPool, rng: random.Random) -> list[str | None]:
        from engine.shop_offers import validate_owned_shop_offer_facts

        if getattr(self, "_native_reroll_inflight", None) is not None:
            raise IllegalAction("native reroll is already in progress")
        validate_owned_shop_offer_facts(self)
        from engine.set18_teemo import native_profile

        if native_profile(self.data) is not None:
            from engine.teemo_forage import prepare_reroll

            reservation = prepare_reroll(self)
            if reservation is not None:
                return self._reroll_with_native_entitlement(pool, rng, reservation)
        free = self.free_rerolls > 0
        cost = 0 if free else self.config.reroll_cost
        if self.gold < cost:
            raise IllegalAction(
                f"{self.name} has {self.gold} gold, a reroll costs {cost}"
            )
        if self.shop.guarantee_state.pending is None:
            result = self.shop.roll(self.level, pool, rng, **self._avatar_refresh_options())
            if free:
                self.free_rerolls -= 1
            else:
                self.gold -= cost
            return result
        prepared = self.shop.prepare_refresh(pool, rng, level=self.level, **self._avatar_refresh_options())
        result = self.shop.commit_refresh(prepared, pool, rng, publish=False)
        if free:
            self.free_rerolls -= 1
        else:
            self.gold -= cost
        if prepared.guarantee_receipt is not None:
            from engine import shop_offers

            shop_offers.publish_search_party_receipt(prepared.guarantee_receipt)
        return result

    def _reroll_with_native_entitlement(self, pool, rng, reservation):
        """Fence reentrant spending; commit the captured charge before publication."""
        from engine.teemo_forage import commit_reroll

        self._native_reroll_inflight = reservation
        try:
            if self.shop.guarantee_state.pending is None:
                result = self.shop.roll(self.level, pool, rng, **self._avatar_refresh_options())
                if not commit_reroll(self, reservation):
                    raise IllegalAction("native reroll entitlement was not committed")
                return result
            prepared = self.shop.prepare_refresh(pool, rng, level=self.level, **self._avatar_refresh_options())
            result = self.shop.commit_refresh(prepared, pool, rng, publish=False)
            if not commit_reroll(self, reservation):
                raise IllegalAction("native reroll entitlement was not committed")
            if prepared.guarantee_receipt is not None:
                from engine import shop_offers

                shop_offers.publish_search_party_receipt(prepared.guarantee_receipt)
            return result
        finally:
            self._native_reroll_inflight = None

    @property
    def max_level(self) -> int:
        return augment_hooks.level_cap(self.config, self.augments)

    def xp_to_next_level(self, level: int) -> int | None:
        return economy.xp_to_next_level(self.config, level, max_level=self.max_level,
                                        cost_delta=self.encounter_xp_delta)

    def xp_purchase(self) -> tuple[int, int]:
        gold, xp = economy.xp_purchase(self.config)
        discount = sum(int(a.params.get("xp_purchase_discount", 0)) for a in self.augments)
        bonus = sum(int(a.params.get("xp_purchase_bonus", 0)) for a in self.augments)
        return max(0, gold - discount), xp + bonus

    def can_buy_xp(self) -> bool:
        gold_cost, _ = self.xp_purchase()
        return self.gold >= gold_cost and self.level < self.max_level

    def buy_xp(self) -> int:
        """Buy one XP increment (4 gold for 4 XP). Returns the new level."""
        gold_cost, xp_gain = self.xp_purchase()
        if self.level >= self.max_level:
            raise IllegalAction(f"{self.name} is already max level")
        if self.gold < gold_cost:
            raise IllegalAction(
                f"{self.name} has {self.gold} gold, buying XP costs {gold_cost}"
            )
        self.gold -= gold_cost
        self.grant_xp(xp_gain)
        return self.level

    def grant_xp(self, amount: int) -> int:
        old_level = self.level
        self.level, self.xp = economy.apply_xp(
            self.config, self.level, self.xp, amount, cost_delta=self.encounter_xp_delta,
            max_level=self.max_level
        )
        augment_programs.apply_level_reached(self, old_level, self.level)
        return self.level

    # -- round transitions ------------------------------------------------

    def award_income(
        self, round_id: RoundId, won_pvp: bool = False
    ) -> economy.IncomeBreakdown:
        """Pay end-of-round gold and the passive XP trickle (doc 01 sec 4)."""
        breakdown = economy.round_income(
            self.config,
            round_id,
            self.gold,
            self.streak_count,
            self.streak_type,
            won_pvp,
        )
        if any("interest_cap_override" in a.params or "interest_cap_bonus" in a.params
               for a in self.augments):
            cap = self.config.interest_cap
            bonus = 0
            overrides = []
            for augment in self.augments:
                if "interest_cap_override" in augment.params:
                    overrides.append(int(augment.params["interest_cap_override"]))
                bonus += int(augment.params.get("interest_cap_bonus", 0))
            cap = min(overrides) if 0 in overrides else max(overrides, default=cap) + bonus
            breakdown = replace(breakdown, interest=min(self.gold // self.config.interest_per_gold, cap))
        self.gold += breakdown.total
        from engine.augment_lifecycle import on_income

        on_income(self, breakdown.interest)
        self.grant_xp(economy.passive_xp_per_round(self.config))
        # Per-round augment payouts sit outside the income breakdown so the
        # economy tables stay a faithful record of doc 01 sec 4's rules.
        augment_hooks.apply_on_round_end(self)
        trait_effects.apply_round_end(self)
        return breakdown

    def reroll_thiefs_gloves(self, rng: random.Random) -> None:
        """Replace source-authored temporary bundles only at real round setup."""
        completed = sorted(
            (i for i in self.data.items.values() if generated_item_eligible(i)),
            key=lambda i: i.id,
        )
        for unit in self.all_units:
            # Permanent ordinal survives child removal/reindexing between providers.
            providers = [
                (ordinal, item)
                for ordinal, item in enumerate(unit.owned_items)
                if item.effect_id == THIEFS_GLOVES_EFFECT
            ]
            for ordinal, gloves in providers:
                policy = generated_item_policy(gloves)
                pairs = gloves.params.get("NativeRoundItemPairs")
                if pairs is not None:
                    (pair,) = rng.choices(pairs, weights=[row["Weight"] for row in pairs])
                    index = unit.owned_item_indices[ordinal]
                    unit.replace_item_grants(index, [self.data.items[key] for key in pair["Items"]])
                    continue
                if not completed:
                    continue
                if policy is None:
                    # Preserve the pre-source legacy model, including its two draws.
                    unit.replace_item_loadout(
                        [gloves, rng.choice(completed), rng.choice(completed)]
                    )
                    break
                index = unit.owned_item_indices[ordinal]
                unit.replace_item_grants(
                    index, [rng.choice(completed) for _ in range(policy[1])]
                )

    def record_result(self, won: bool) -> None:
        """Update the win/loss streak after a PvP round."""
        streak_type: StreakType = "win" if won else "loss"
        if self.streak_type == streak_type:
            self.streak_count += 1
        else:
            self.streak_type = streak_type
            self.streak_count = 1

    def gain_hp(self, amount: int) -> None:
        """Restore player health, capped at its known maximum or legacy total.

        A player already at 0 stays eliminated: health earned in the fight
        that knocked them out does not revive them (doc 99 entry 161.14).
        """
        if amount <= 0 or self.hp <= 0 or any(a.params.get("PreventPlayerHealing") for a in self.augments):
            return
        cap = self.native_max_hp
        if cap is None:
            from engine.set18_teemo import native_profile

            if native_profile(self.data) is not None:
                raise IllegalAction("native maximum health is unobserved")
        if cap is not None:
            from engine.army_health import validate_max_health

            validate_max_health(cap, self.hp, allow_unknown=False)
        self.hp = min(self.hp + amount, self.config.starting_hp if cap is None else cap)

    def apply_native_max_health_delta(self, amount: int):
        """Apply an owned Army attribute change after collection authorization."""
        from engine.army_health import project_max_health_delta

        if self.hp <= 0:
            raise IllegalAction("eliminated player cannot receive native health")
        # Construct the complete change before mutating either owned attribute.
        change = project_max_health_delta(self.native_max_hp, self.hp, amount)
        self.native_max_hp, self.hp = change.after_max, change.after_hp
        return change

    def take_damage(self, amount: int) -> int:
        """Apply HP loss, returning the amount actually lost."""
        if amount < 0:
            raise ValueError(f"damage must be >= 0, got {amount}")
        lost = min(amount, self.hp)
        self.hp -= lost
        return lost

    def release_all_to_pool(self, pool: SharedPool) -> None:
        """Return every owned unit to the shared pool (on elimination, doc 01 sec 7)."""
        from engine import wisps

        sprykin_ownership.validate_player(self)
        wisps.before_shop_refresh(self.shop)
        prepared = pool.detached()
        for unit in self.all_units:
            prepared.return_to_pool(unit.champion.id, unit.pool_copies)
        from engine.shop_offers import ShopGuaranteeState, offer_copies

        for offer in self.shop.offers:
            if offer is not None:
                prepared.return_to_pool(offer.champion_id, offer_copies(offer))
        for unit in self.all_units:
            unit.alpha_choice = None
            unit.emerald_choice = False
        pool._remaining = prepared.snapshot()
        from engine.wisp_ownership import compile_wisp_ownership_capabilities

        if compile_wisp_ownership_capabilities(self.data).enabled:
            from dataclasses import replace

            self.wisp_ownership_state = replace(
                self.wisp_ownership_state,
                temporary_purchase=None,
                revision=self.wisp_ownership_state.revision + 1,
            )
        self.board.clear()
        self.sprykin_rider_state = sprykin_ownership.prune_state(
            self.data, self.sprykin_rider_state, self.board, augments=self.augments
        )
        self.bench = [None] * self.config.bench_size
        self.offgrid_champions = ()
        self.shop.slots = [None] * self.config.shop_slots
        self.shop.revision += 1
        self.wisp_state = wisps.refreshed_wisp_state(self.wisp_state)
        self.shop.guarantee_state = ShopGuaranteeState(
            self.shop.guarantee_state.history_known, None
        )

    # -- combat handoff ---------------------------------------------------

    def deploy_for_combat(
        self, team: int, board: Board | None = None, *, stage: int = 1
    ) -> list[UnitInstance]:
        """Position this player's fielded units on ``team``'s side of a fight.

        The player's own-frame hexes are converted back to ``(row, col)`` slots
        and re-projected onto whichever half of the battlefield they occupy.
        """
        from engine.wisp_ownership import validate_wisp_ownership_combat_projection

        # Validate every owned choice before projecting any unit in place.
        sprykin_ownership.project_context(self, stage)
        validate_wisp_ownership_combat_projection(self)
        fae.validate_fae_projection(self)
        rival.validate_rival_combat_projection(self)
        wisp_effects.validate_wisp_effect_combat_projection(self)
        wisp_rewards.validate_wisp_reward_combat_projection(self)
        board = board or self.hex_board
        from engine.native_context import bind_owned_unit

        for unit in self.all_units:
            bind_owned_unit(self, unit)
        owner_bonuses = self.augment_bonuses()
        from engine.combat_ownership import owner_augment_ids
        from engine.set18_coven import owner_bonuses as coven_owner_bonuses

        owned_augment_ids = owner_augment_ids(self)
        from engine.augment_lifecycle import combat_state

        augment_state = combat_state(self)
        deployed: list[UnitInstance] = []
        for own_hex in sorted(self.board):
            unit = self.board[own_hex]
            row, col = axial_to_offset(own_hex)
            unit.position = board.to_combat(team, row - board.half_rows, col)
            unit.team = team
            bonuses = owner_bonuses.merged_with(augment_hooks.unit_bonuses(self.augments, unit, player=self))
            unit.set_owner_bonuses(coven_owner_bonuses(self, unit, bonuses))
            unit._combat_owner_augment_ids = owned_augment_ids
            unit._combat_augment_state = augment_state
            from engine.alpha import project

            project(unit, unit, self)
            deployed.append(unit)
        from engine.set18_elderwood import attach_placements

        attach_placements(self, deployed, board, team, remember=True)
        deployed = wisp_effects.attach_wisp_effect_context(
            self,
            wisp_rewards.attach_wisp_context(
                self, rival.attach_rival_context(self, deployed)
            ),
            side=team,
        )

        from engine.wisp_ownership import attach_wisp_ownership_context

        army = sprykin_ownership.attach_context(
            self,
            fae.attach_context(
                self, attach_wisp_ownership_context(self, deployed, side=team), team
            ),
            team,
            stage,
        )
        if augment_state:
            if not hasattr(army, "__dict__"):
                army = sprykin_ownership.SprykinDeployment(army, None)
            army.owned_augment_state = augment_state
        return army

    def __repr__(self) -> str:
        return (
            f"<{self.name} hp={self.hp} gold={self.gold} lvl={self.level} "
            f"board={len(self.board)}/{self.max_board_units} "
            f"streak={self.streak_type}:{self.streak_count}>"
        )

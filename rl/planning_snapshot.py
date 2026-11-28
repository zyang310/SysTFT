"""Forkable mutable planning state for counterfactual shop actions (doc 99 160.64)."""

from __future__ import annotations

import copy
import random
from dataclasses import dataclass
from typing import TYPE_CHECKING

from engine.fae import FaeProgress, validate_fae_progress
from engine.items import GeneratedItemGrant, ItemRegistry
from engine.player import PlayerState
from engine.schema import GameData
from engine.shop import SharedPool
from engine.stats import StatBonuses
from engine.unit import UnitInstance

if TYPE_CHECKING:
    from engine.augment_programs import AugmentProgramProgress
    from engine.hexgrid import Hex
    from engine.rival import RivalProgress
    from engine.set18_lucky_chests import LuckyChestOffer
    from engine.shop_offers import ShopGuaranteeState, ShopOffer, UnknownShopOffer
    from engine.shop_traits import ShopTraitState
    from engine.wisp_effects import WispEffectState
    from engine.wisp_rewards import WispCombatState
    from engine.wisps import WispOwnerState


@dataclass(frozen=True)
class UnitSnapshot:
    champion_id: str
    star_level: int
    item_ids: tuple[str, ...]
    position: object | None
    permanent_bonuses: tuple[tuple[str, float], ...] = ()
    alpha_choice: int | None = None
    emerald_choice: bool = False
    item_grants: tuple[GeneratedItemGrant, ...] = ()
    temporary_state: object | None = None
    native_owned_actor_id: int | None = None
    native_artifact_refs: tuple | None = None


@dataclass(frozen=True)
class PlanningSnapshot:
    """All mutable state one planning primitive may read or mutate.

    Definitions in ``GameData`` are immutable and deliberately excluded.  The
    snapshot is not a combat or whole-match clone: it is the smallest state
    required to fork a shop decision safely.
    """

    player_id: int
    name: str
    gold: int
    level: int
    xp: int
    hp: int
    streak_count: int
    streak_type: str
    placement: int | None
    board: tuple[UnitSnapshot, ...]
    bench: tuple[UnitSnapshot | None, ...]
    item_ids: tuple[str, ...]
    augment_ids: tuple[str, ...]
    augment_offer_ids: tuple[str, ...]
    trait_progress: tuple[tuple[str, float], ...]
    augment_progress: tuple[tuple[str, AugmentProgramProgress], ...]
    augment_round: tuple[int, int, str] | None
    shop_trait_state: ShopTraitState
    free_rerolls: int
    realm_offer: tuple[object, ...]
    taken_offering: object | None
    realm_pick_was_sold: bool
    shop_slots: tuple[str | None, ...]
    shop_revision: int
    wisp_state: WispOwnerState
    rival_progress: RivalProgress
    fae_progress: FaeProgress
    pool_remaining: tuple[tuple[str, int], ...]
    rng_state: object
    wisp_combat_state: WispCombatState | None = None
    shop_offers: tuple[ShopOffer | UnknownShopOffer | None, ...] | None = None
    shop_guarantee_state: ShopGuaranteeState | None = None
    wisp_effect_state: WispEffectState | None = None
    wisp_ownership_state: object | None = None
    sprykin_riders: tuple | None = None
    native_loot_state: object | None = None
    native_trait_grants: object | None = None
    native_max_hp: int | None = None
    native_teemo_state: object | None = None
    native_artifact_ledger: object | None = None
    native_artifact_bag_refs: tuple | None = None
    native_armory_state: object | None = None
    native_ornn_states: tuple | None = None
    native_artifact_planning_context: object | None = None
    lucky_chest_offer: LuckyChestOffer | None = None
    avatar_seed: int = 0
    avatar_draws: int = 0
    elderwood_placements: tuple[Hex | None, ...] | None = None
    offgrid_champions: tuple[UnitSnapshot, ...] = ()

    @staticmethod
    def _unit(unit, position=None, *, data=None) -> UnitSnapshot:
        from engine.set18_teemo import native_profile
        from engine.teemo_transport import validate_owned_actor_ids
        from engine.wisp_ownership import (
            TemporaryUnitState,
            compile_wisp_ownership_capabilities,
        )
        temporary = (TemporaryUnitState(unit.temporary_ownership_known,unit.temporary_unit_lease,unit.temporary_item_grants)
                     if data is not None and compile_wisp_ownership_capabilities(data).enabled else None)
        actor_id = None
        if data is not None and (native_profile(data) is not None or data.native_artifacts is not None):
            actor_id = validate_owned_actor_ids((getattr(unit, "native_owned_actor_id", None),))[0]
        return UnitSnapshot(
            unit.champion.id,
            unit.star_level,
            tuple(item.id for item in unit.items),
            position,
            tuple(sorted(unit.permanent_bonuses.values.items())),
            unit.alpha_choice,
            unit.emerald_choice,
            unit.item_grants,
            temporary,
            actor_id,
            getattr(unit,'native_artifact_refs',None) if data is not None and data.native_artifacts is not None else None,
        )

    @classmethod
    def capture(
        cls, player: PlayerState, pool: SharedPool, rng: random.Random
    ) -> "PlanningSnapshot":
        """Capture mutable planning state without copying immutable definitions."""
        validate_fae_progress(player.data, player.fae_progress)
        from engine.teemo_transport import capture_native_teemo

        maximum, teemo = capture_native_teemo(player)
        from engine.native_inventory import capture_inventory_history
        inventory = capture_inventory_history(player)
        riders, loot, grants = _capture_native_state(player)
        from engine.set18_lucky_chests import validate_offer

        validate_offer(player.data, player.lucky_chest_offer)
        return cls(
            lucky_chest_offer=player.lucky_chest_offer,
            avatar_seed=player.avatar_seed,
            avatar_draws=player.avatar_draws,
            elderwood_placements=player.elderwood_placements,
            offgrid_champions=tuple(cls._unit(unit, data=player.data) for unit in player.offgrid_champions),
            native_max_hp=maximum,
            native_teemo_state=teemo,
            native_artifact_ledger=inventory.ledger,
            native_artifact_bag_refs=inventory.bag_refs,
            native_armory_state=inventory.armory_state,
            native_ornn_states=inventory.ornn_states,
            native_artifact_planning_context=inventory.planning_context,
            sprykin_riders=riders,
            native_loot_state=loot,
            native_trait_grants=grants,
            player_id=player.player_id,
            name=player.name,
            gold=player.gold,
            level=player.level,
            xp=player.xp,
            hp=player.hp,
            streak_count=player.streak_count,
            streak_type=player.streak_type,
            placement=player.placement,
            board=tuple(
                cls._unit(unit, hex_, data=player.data) for hex_, unit in sorted(player.board.items())
            ),
            bench=tuple(
                cls._unit(unit, data=player.data) if unit is not None else None for unit in player.bench
            ),
            item_ids=tuple(item.id for item in player.item_bag),
            augment_ids=tuple(augment.id for augment in player.augments),
            augment_offer_ids=tuple(augment.id for augment in player.augment_offer),
            trait_progress=tuple(sorted(player.trait_progress.items())),
            augment_progress=tuple(sorted(player.augment_progress.items())),
            augment_round=player.augment_round,
            shop_trait_state=player.shop_trait_state,
            free_rerolls=player.free_rerolls,
            realm_offer=tuple(player.realm_offer),
            taken_offering=player.taken_offering,
            realm_pick_was_sold=player.realm_pick_was_sold,
            shop_slots=tuple(player.shop.slots),
            shop_revision=player.shop.revision,
            wisp_state=player.wisp_state,
            rival_progress=player.rival_progress,
            fae_progress=player.fae_progress,
            wisp_combat_state=player.wisp_combat_state,
            wisp_effect_state=player.wisp_effect_state,
            wisp_ownership_state=getattr(player,"wisp_ownership_state",None),
            shop_offers=player.shop.offers,
            shop_guarantee_state=player.shop.guarantee_state,
            pool_remaining=tuple(sorted(pool.snapshot().items())),
            rng_state=rng.getstate(),
        )

    def restore(
        self, data: GameData, registry: ItemRegistry
    ) -> tuple[PlayerState, SharedPool, random.Random]:
        """Construct independent mutable planning objects sharing only data."""
        from types import SimpleNamespace

        from engine.teemo_transport import preflight_native_teemo

        identities = tuple(getattr(unit, "native_owned_actor_id", None)
                           for unit in (*self.board, *self.bench, *self.offgrid_champions) if unit is not None)
        native_max_hp, native_teemo_state = preflight_native_teemo(
            data, self.player_id, self.hp, getattr(self, "native_max_hp", None),
            getattr(self, "native_teemo_state", None), identities,
        )
        inventory,inventory_view = _inventory_from_snapshot(self,data)
        from engine.set18_lucky_chests import validate_offer
        from engine.wisps import validate_wisp_state

        validate_offer(data, self.lucky_chest_offer)
        validate_wisp_state(data, self.wisp_state, shop_revision=self.shop_revision, slots=self.shop_slots)

        from engine.rival import validate_rival_progress
        from engine.wisp_rewards import (
            unknown_wisp_combat_state,
            validate_owned_wisp_reward_facts,
            validate_wisp_combat_state,
        )

        paid_state = getattr(self, "wisp_combat_state", None)
        if paid_state is None:
            paid_state = unknown_wisp_combat_state(data)
        validate_wisp_combat_state(data, paid_state)
        validate_owned_wisp_reward_facts(SimpleNamespace(
            data=data, wisp_combat_state=paid_state, wisp_state=self.wisp_state,
            shop=SimpleNamespace(revision=self.shop_revision)))

        from engine.shop_offers import (
            shop_offer_state_from_primitive,
            unknown_shop_guarantee_state,
            validate_owned_shop_offer_facts,
            validate_shop_guarantee_state,
            validate_shop_offers,
        )
        offers = getattr(self, "shop_offers", None)
        if offers is None:
            offers, _unused = shop_offer_state_from_primitive(data, None, slots=self.shop_slots, wisp_state=self.wisp_state)
        guarantee = getattr(self, "shop_guarantee_state", None)
        if guarantee is None:
            guarantee = unknown_shop_guarantee_state(data)
        validate_shop_offers(data, offers, slots=self.shop_slots)
        validate_shop_guarantee_state(data, guarantee)
        validate_owned_shop_offer_facts(SimpleNamespace(
            data=data, shop=SimpleNamespace(offers=offers, guarantee_state=guarantee, revision=self.shop_revision),
            wisp_state=self.wisp_state, wisp_combat_state=paid_state))
        from engine.wisp_effects import (
            unknown_wisp_effect_state,
            validate_owned_wisp_effect_facts,
            validate_wisp_effect_state,
        )

        effect_state = getattr(self, "wisp_effect_state", None)
        if effect_state is None:
            effect_state = unknown_wisp_effect_state(data)
        validate_wisp_effect_state(data, effect_state)
        validate_owned_wisp_effect_facts(
            SimpleNamespace(
                data=data,
                wisp_effect_state=effect_state,
                wisp_combat_state=paid_state,
                wisp_state=self.wisp_state,
                shop=SimpleNamespace(
                    revision=self.shop_revision, guarantee_state=guarantee
                ),
            ))
        validate_rival_progress(data, self.rival_progress)
        from engine import fae
        progress = self.fae_progress
        if fae.native_fae_enabled(data) and type(progress) is FaeProgress:
            progress = fae.fae_progress_from_primitive(data, {
                "history_known": progress.history_known, "attraction": progress.attraction, "golden_paid": progress.golden_paid})
        validate_fae_progress(data, progress)
        rider_raw, loot, grants = _preflight_native_state(self, data)
        from engine.wisp_ownership import (
            TemporaryUnitState,
            compile_wisp_ownership_capabilities,
            temporary_unit_state_from_primitive,
            unknown_wisp_ownership_state,
            validate_wisp_ownership_state,
        )
        from rl.ownership import validate_ownership_value_view
        ownership = getattr(self,"wisp_ownership_state",None)
        if ownership is None:
            ownership = unknown_wisp_ownership_state(data)
        validate_wisp_ownership_state(data,ownership)
        temp_states, rows, offgrid_values = {}, [], []
        for place,position,index,snapshot in [
            *(("board",u.position,None,u) for u in self.board),
            *(("bench",None,i,u) for i,u in enumerate(self.bench) if u is not None),
            *(("offgrid",None,None,u) for u in self.offgrid_champions),
        ]:
            temp = getattr(snapshot,"temporary_state",None)
            items = tuple(data.items[k] for k in snapshot.item_ids)
            if temp is None:
                temp = temporary_unit_state_from_primitive(data,None,champion_id=snapshot.champion_id,
                    star_level=snapshot.star_level,items=items,item_grants=snapshot.item_grants)
            if type(temp) is not TemporaryUnitState:
                raise ValueError("invalid snapshot temporary state")
            from engine.wisp_ownership import _validate_temporary_unit
            _validate_temporary_unit(data,temp,snapshot.champion_id,snapshot.star_level,items,snapshot.item_grants)
            temp_states[id(snapshot)] = temp
            unit = SimpleNamespace(champion=data.champions[snapshot.champion_id],star_level=snapshot.star_level,
                items=items,item_grants=snapshot.item_grants,temporary_ownership_known=temp.history_known,
                temporary_unit_lease=temp.lease,temporary_item_grants=temp.grants)
            if place == "offgrid":
                if temp.lease is not None:
                    raise ValueError("native off-grid champion must be permanently owned")
                offgrid_values.append(unit)
            else:
                rows.append((None if position is None else (position.q,position.r),index,unit))
        validate_ownership_value_view(data,ownership,rows,level=self.level,
            augments=[data.augments[k] for k in self.augment_ids],item_bag=[data.items[k] for k in self.item_ids],
            wisp_state=self.wisp_state,paid_state=paid_state,effect_state=effect_state,
            shop=SimpleNamespace(revision=self.shop_revision,guarantee_state=guarantee,offers=offers), offgrid=offgrid_values)
        from engine.native_inventory import (
            inventory_owned_actor_ids,
            reserve_owned_actor_ids,
        )
        if data.native_artifacts is not None:
            registry.bind_native_policies(data.native_armories.raw.get('inventory_item_policies'))
        reserve_owned_actor_ids(inventory_owned_actor_ids(inventory_view,inventory,native_teemo_state))

        def unit_from(snapshot: UnitSnapshot) -> UnitInstance:
            temp = temp_states[id(snapshot)]
            extra = dict(temporary_ownership_known=temp.history_known,temporary_unit_lease=temp.lease,temporary_item_grants=temp.grants) if compile_wisp_ownership_capabilities(data).enabled else {}
            unit = UnitInstance(
                data.champions[snapshot.champion_id],
                snapshot.star_level,
                [data.items[item_id] for item_id in snapshot.item_ids],
                registry=registry,
                item_grants=snapshot.item_grants,
                native_artifact_refs=snapshot.native_artifact_refs,
                native_owned_actor_id=snapshot.native_owned_actor_id,
                **extra,
            )
            unit.add_permanent_bonuses(StatBonuses(dict(snapshot.permanent_bonuses)))
            unit.alpha_choice = snapshot.alpha_choice
            unit.emerald_choice = snapshot.emerald_choice
            return unit

        restored_board = {snapshot.position:unit_from(snapshot) for snapshot in self.board}
        restored_bench = [unit_from(unit) if unit is not None else None for unit in self.bench]
        from engine.sprykin_ownership import from_primitive as riders_from_primitive
        riders = riders_from_primitive(data,rider_raw,restored_board,augments=[data.augments[k] for k in self.augment_ids])
        player = PlayerState(data,registry,player_id=self.player_id,name=self.name,
            gold=self.gold,level=self.level,xp=self.xp,hp=self.hp,
            streak_count=self.streak_count,streak_type=self.streak_type,placement=self.placement,
            board=restored_board,bench=restored_bench,item_bag=[data.items[k] for k in self.item_ids],
            augments=[data.augments[k] for k in self.augment_ids],native_trait_grant_state=grants,
            native_max_hp=native_max_hp,native_teemo_state=native_teemo_state,
            wisp_combat_state=paid_state,wisp_effect_state=effect_state,wisp_ownership_state=ownership,
            rival_progress=self.rival_progress,fae_progress=progress,sprykin_rider_state=riders,
            lucky_chest_offer=self.lucky_chest_offer,avatar_seed=self.avatar_seed,avatar_draws=self.avatar_draws,
            elderwood_placements=self.elderwood_placements,
            offgrid_champions=tuple(unit_from(unit) for unit in self.offgrid_champions),
            native_loot_state=loot,**inventory.player_fields())
        player.shop.restore_state(self.shop_slots,revision=self.shop_revision,wisp_state=self.wisp_state,
            offers=offers,guarantee_state=guarantee)
        player.augments = [data.augments[augment_id] for augment_id in self.augment_ids]
        player.augment_offer = tuple(
            data.augments[augment_id] for augment_id in self.augment_offer_ids
        )
        player.trait_progress = dict(self.trait_progress)
        player.augment_progress = dict(self.augment_progress)
        player.augment_round = self.augment_round
        player.shop_trait_state = self.shop_trait_state
        player.free_rerolls = self.free_rerolls
        player.realm_offer = self.realm_offer
        player.taken_offering = self.taken_offering
        player.realm_pick_was_sold = self.realm_pick_was_sold

        from engine.native_context import bind_owned_unit
        for unit in player.all_units:
            bind_owned_unit(player,unit)
        pool = SharedPool(data)
        pool._remaining = dict(self.pool_remaining)
        rng = random.Random()
        rng.setstate(self.rng_state)
        return player, pool, rng


def _inventory_from_snapshot(snapshot,data):
    """Validate typed native histories against immutable definition occurrences."""
    from types import SimpleNamespace

    from engine.hexgrid import Hex
    from engine.native_inventory import preflight_inventory_history
    from engine.schema import STAR_LEVELS
    def unit_view(unit,*,board=False):
        if type(unit) is not UnitSnapshot or unit.champion_id not in data.champions:
            raise ValueError('native inventory snapshot champion differs')
        if type(unit.star_level) is not int or not 1 <= unit.star_level <= STAR_LEVELS:
            raise ValueError('native inventory snapshot star level differs')
        if board and (type(unit.position) is not Hex or type(unit.position.q) is not int or type(unit.position.r) is not int):
            raise ValueError('native inventory snapshot board coordinate differs')
        try:
            items = tuple(data.items[key] for key in unit.item_ids)
        except KeyError as error:
            raise ValueError('native inventory snapshot ItemDef unavailable') from error
        return SimpleNamespace(items=items,native_owned_actor_id=unit.native_owned_actor_id,
            native_artifact_refs=unit.native_artifact_refs,item_grants=unit.item_grants,
            temporary_item_grants=getattr(unit.temporary_state,'grants',()))
    board = {index:unit_view(unit,board=True) for index,unit in enumerate(snapshot.board)}
    if len({unit.position for unit in snapshot.board}) != len(snapshot.board):
        raise ValueError('native inventory snapshot duplicate board position')
    bench = [None if unit is None else unit_view(unit) for unit in snapshot.bench]
    offgrid = snapshot.offgrid_champions
    if (type(offgrid) is not tuple
            or offgrid and (data.native_schedule or {}).get("ChampionPickupOverflowOffGrid") is not True
            or any(type(unit) is not UnitSnapshot or unit.position is not None for unit in offgrid)):
        raise ValueError("native off-grid snapshot champion differs")
    try:
        bag = tuple(data.items[key] for key in snapshot.item_ids)
    except KeyError as error:
        raise ValueError('native inventory snapshot bag ItemDef unavailable') from error
    states = getattr(snapshot,'native_ornn_states',None)
    if states is not None:
        if type(states) is not tuple or any(type(pair) is not tuple or len(pair)!=2 for pair in states):
            raise ValueError('native inventory snapshot Ornn states must be frozen pairs')
        pairs = states
        states = dict(pairs)
        if len(states) != len(pairs):
            raise ValueError('native inventory snapshot duplicate Ornn identity')
    view = SimpleNamespace(data=data,player_id=snapshot.player_id,gold=snapshot.gold,item_bag=bag,
        board=board,bench=bench,native_ornn_states=states,offgrid_champions=tuple(unit_view(unit) for unit in offgrid),
        **{name:getattr(snapshot,name,None) for name in ('native_artifact_ledger','native_artifact_bag_refs',
            'native_armory_state','native_artifact_planning_context')})
    return preflight_inventory_history(view),view


def _capture_native_state(player):
    from engine.native_loot import dump_owned_loot_state, parse_owned_loot_state
    from engine.sprykin_ownership import enabled, to_primitive
    raw = to_primitive(player) if enabled(player.data) else None
    slots = (tuple((key, tuple(value) if type(value) is list else value) for key, value in sorted(raw.items()))
             if raw is not None else None)
    loot = getattr(player, "native_loot_state", None)
    if loot is not None:
        policy = getattr(player.data, "loot_rules", None)
        if policy is None:
            raise ValueError("native loot snapshot requires explicit policy")
        loot = parse_owned_loot_state(dump_owned_loot_state(loot), policy, player.player_id)
    from engine.native_trait_grants import validate_player
    grants = validate_player(player)
    return slots, copy.deepcopy(loot), copy.deepcopy(grants)


def _preflight_native_state(snapshot, data):
    from types import SimpleNamespace

    from engine.native_loot import dump_owned_loot_state, parse_owned_loot_state
    from engine.sprykin_ownership import enabled, from_primitive
    slots = getattr(snapshot, "sprykin_riders", None)
    if slots is not None and (type(slots) is not tuple or any(type(pair) is not tuple or len(pair) != 2 for pair in slots)):
        raise ValueError("Sprykin snapshot slot primitive must be frozen pairs")
    raw = None if slots is None else dict(slots)
    if slots is not None and len(raw) != len(slots):
        raise ValueError("Sprykin snapshot slot primitive has duplicate fields")
    board = {u.position: SimpleNamespace(uid=i, champion=data.champions[u.champion_id],
                                        items=[data.items[k] for k in u.item_ids])
             for i, u in enumerate(snapshot.board)} if enabled(data) else {}
    if enabled(data) and len(board) != len(snapshot.board):
        raise ValueError("Sprykin snapshot board has duplicate slots")
    from_primitive(data, raw, board, augments=[data.augments[k] for k in snapshot.augment_ids])
    loot = getattr(snapshot, "native_loot_state", None)
    if loot is not None:
        policy = getattr(data, "loot_rules", None)
        if policy is None:
            raise ValueError("native loot snapshot requires explicit policy")
        loot = parse_owned_loot_state(dump_owned_loot_state(loot), policy, snapshot.player_id)
    from engine.native_trait_grants import unknown_state, validate_state
    grants = getattr(snapshot, "native_trait_grants", None)
    if grants is None:
        grants = unknown_state(data)
    validate_state(data,grants,augments=[data.augments[key] for key in snapshot.augment_ids])
    return raw, copy.deepcopy(loot), copy.deepcopy(grants)

"""Pure complete ownership plans and atomic commits (doc 99 entry 161.45).

Projected units are values with references to their original survivors. Planning
never constructs a UnitInstance, consumes a UID, or runs a reward callback.
"""

from __future__ import annotations

import math
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from functools import cache
from types import MappingProxyType
from typing import TYPE_CHECKING, Mapping

from engine import augments, economy
from engine.items import GeneratedItemGrant, ItemError
from engine.stats import StatBonuses
from engine.traits import active_traits, used_team_slots
from engine.unit import UnitInstance

if TYPE_CHECKING:
    from engine.hexgrid import Hex
    from engine.player import PlayerState
    from engine.schema import ChampionDef, ItemDef
    from engine.shop import SharedPool

RIFT_TRAIT = "DA_Riftbeast18"
SLOT_ITEM_PARAM = "MaxArmySizeIncrease"


def _illegal(message):
    from engine.player import IllegalAction

    return IllegalAction(message)


@dataclass(frozen=True)
class ProjectedUnit:
    source: UnitInstance | None
    champion: ChampionDef
    star_level: int
    items: tuple[ItemDef, ...]
    permanent: tuple[tuple[str, float], ...]
    alpha_choice: int | None
    emerald_choice: bool
    item_grants: tuple[GeneratedItemGrant, ...] = ()
    temporary_ownership_known: bool = True
    temporary_unit_lease: object | None = None
    temporary_item_grants: tuple = ()
    native_artifact_refs: tuple | None = None

    @property
    def owned_item_indices(self):
        children = {
            i
            for grant in (*self.item_grants, *self.temporary_item_grants)
            for i in grant.child_indices
        }
        return tuple(i for i in range(len(self.items)) if i not in children)

    @property
    def owned_items(self):
        return tuple(self.items[i] for i in self.owned_item_indices)

    @property
    def granted_traits(self):
        return self.source.granted_traits if self.source is not None else frozenset()

    @property
    def uid(self):
        return self.source.uid if self.source is not None else None

    @property
    def native_owned_actor_id(self):
        return self.source.native_owned_actor_id if self.source is not None else None

    @property
    def permanent_bonuses(self):
        return StatBonuses(dict(self.permanent))

    @classmethod
    def of(cls, unit, *, ownership=True, native_inventory=False):
        return cls(
            unit,
            unit.champion,
            unit.star_level,
            unit.items,
            tuple(sorted(unit.permanent_bonuses.values.items())),
            unit.alpha_choice,
            unit.emerald_choice,
            unit.item_grants,
            unit.temporary_ownership_known if ownership else True,
            unit.temporary_unit_lease if ownership else None,
            unit.temporary_item_grants if ownership else (),
            unit.native_artifact_refs if native_inventory else None,
        )


@dataclass(frozen=True)
class CapacityReceipt:
    request: str
    before_capacity: int
    after_capacity: int
    before_weight: int
    after_weight: int
    # Original own hex, original UID, final physical bench index.
    displacements: tuple[tuple[object, int | None, int], ...]


def publish_receipt(receipt: CapacityReceipt) -> None:
    """Dynamic diagnostic patch surface; a preview never publishes delivery."""


def _slot_items(units, bag):
    return sum(
        int(item.params.get(SLOT_ITEM_PARAM, 0))
        for item in (*bag, *(i for u in units for i in u.items))
    )


def capacity_for_board(player, units, *, owned_units=None, item_bag=None):
    """Read only the registered structural rule on the prospective membership."""
    units = tuple(units)
    owned = tuple(player.all_units) if owned_units is None else tuple(owned_units)
    bag = player.item_bag if item_bag is None else item_bag
    structural = 0
    bp = active_traits(units, player.data).get(RIFT_TRAIT)
    if bp is not None and "TeamSize" in bp.params:
        amount = bp.params["TeamSize"]
        if (
            isinstance(amount, bool)
            or not isinstance(amount, (int, float))
            or not math.isfinite(amount)
            or amount < 0
            or int(amount) != amount
        ):
            raise _illegal("registered TeamSize must be a nonnegative integer")
        structural = int(amount)
    return (
        player.config.board_size_for_level(player.level)
        + augments.extra_board_slots(player.augments)
        + _slot_items(owned, bag)
        + structural
    )


def _fingerprint(player):
    from engine import native_trait_grants, sprykin_ownership
    from engine.fae import compile_fae_capability
    from engine.rival import compile_rival_capability
    from engine.wisp_rewards import compile_wisp_reward_capabilities

    grant_history = native_trait_grants.validate_player(player)
    rider = sprykin_ownership.validate_player(player)
    native_history = (rider,) if sprykin_ownership.native_enabled(player.data) else ()
    if player.data.loot_rules is not None:
        native_history += (player.native_loot_state,)
    if native_trait_grants.enabled(player.data):
        native_history += (grant_history,)
    from engine.teemo_policy import owned_fingerprint

    native_history += owned_fingerprint(player)
    from engine.native_context import owned_inventory_identity

    native_history += owned_inventory_identity(player)
    history = (
        (player.rival_progress,)
        if compile_rival_capability(player.data) is not None
        else ()
    )
    if compile_fae_capability(player.data) is not None:
        history += (player.fae_progress,)
    pending = (
        (player.wisp_combat_state,)
        if compile_wisp_reward_capabilities(player.data)
        else ()
    )
    from engine.shop_offers import compile_shop_offer_capabilities

    shop_history = (
        ((player.shop.offers, player.shop.guarantee_state),)
        if compile_shop_offer_capabilities(player.data).enabled
        else ()
    )
    from engine.wisp_effects import compile_wisp_effect_capabilities

    combat_effects = (
        (player.wisp_effect_state,)
        if compile_wisp_effect_capabilities(player.data)
        else ()
    )
    from engine.wisp_ownership import private_ownership_identity

    ownership = private_ownership_identity(player)
    return (
        (
            id(player),
            player.player_id,
            player.hp,
            id(player.data),
            id(player.registry),
            player.level,
            player.gold,
            player.avatar_seed,
            player.avatar_draws,
            tuple(player.augments),
            tuple(player.shop.slots),
            player.shop.revision,
            player.wisp_state,
            player.shop._restore_epoch,
            tuple(player.item_bag),
            player.lucky_chest_offer,
            player.elderwood_placements,
            tuple(player.realm_offer),
            player.taken_offering,
            player.realm_pick_was_sold,
            tuple(
                (h, ProjectedUnit.of(u, ownership=bool(ownership)))
                for h, u in sorted(player.board.items())
            ),
            tuple(
                ProjectedUnit.of(u, ownership=bool(ownership))
                if u is not None
                else None
                for u in player.bench
            ),
            tuple(ProjectedUnit.of(u, ownership=bool(ownership)) for u in player.offgrid_champions),
        )
        + history
        + native_history
        + pending
        + shop_history
        + combat_effects
        + ownership
    )


@dataclass(frozen=True)
class OwnedTransitionPlan:
    board: Mapping[Hex, ProjectedUnit]
    bench: tuple[ProjectedUnit | None, ...]
    item_bag: tuple[ItemDef, ...]
    unit_updates: tuple[ProjectedUnit, ...]
    affected: ProjectedUnit | None
    result: object
    gold: int
    shop_slots: tuple[str | None, ...]
    fresh: ProjectedUnit | None
    expected: tuple
    expected_pool: tuple[tuple[str, int], ...] | None
    final_pool: tuple[tuple[str, int], ...] | None
    receipt: CapacityReceipt
    offering: object | None
    offering_converted: bool
    shop_offers: tuple
    shop_guarantee: object
    native_artifact_ledger: object | None = None
    native_artifact_bag_refs: tuple | None = None
    avatar_draws: int = 0
    artifact_reforges: tuple[tuple[int, int], ...] = ()
    inventory_operation_uid: str | None = None
    lucky_chest_offer: object | None = None
    artifact_bag_grants: tuple[int, ...] = ()
    elderwood_placements: tuple[Hex | None, ...] | None = None
    offgrid_champions: tuple[ProjectedUnit, ...] = ()


def _project_transition_inventory(player, bag, bag_refs, units, board, operation_uid, reforges, bag_grants):
    from engine.native_inventory import project_owned_inventory, validate_item_holder
    from engine.native_item_grants import propose_physical_item_ids

    references = list(bag_refs)
    if reforges:
        validate_item_holder(
            bag, player.registry.native_item_policies,
            capacity=player.data.native_armories.native_defaults["item_holder_capacity"],
        )
    count = len(reforges) + len(bag_grants)
    new_uids = propose_physical_item_ids(player.native_artifact_ledger, count) if count else ()
    grants = []
    for (slot, old_uid), new_uid in zip(reforges, new_uids[:len(reforges)], strict=True):
        references[slot] = new_uid
        grants.append((old_uid, new_uid, bag[slot].id))
    new_bag_grants = []
    for slot, new_uid in zip(bag_grants, new_uids[len(reforges):], strict=True):
        references[slot] = new_uid
        new_bag_grants.append((new_uid, bag[slot].id, f"{operation_uid}:offering:{slot}"))
    ledger = project_owned_inventory(
        player, bag, tuple(references), units,
        operation_uid=operation_uid, final_board=board,
        allowed_retire_uids=frozenset(old_uid for _, old_uid in reforges),
        replacement_grants=tuple(grants),
        new_bag_grants=tuple(new_bag_grants),
    )
    return ledger, tuple(references), new_uids


_mask_fingerprint = ContextVar("mask_fingerprint", default=None)


@contextmanager
def previewing_action_mask(player):
    """Reuse the initial fingerprint across read-only previews for this player."""
    @cache
    def fingerprint():
        return _fingerprint(player)

    token = _mask_fingerprint.set((player, fingerprint))
    try:
        yield
    finally:
        _mask_fingerprint.reset(token)


class _Candidate:
    def __init__(self, player, kind, pool):
        self.p, self.kind, self.pool = player, kind, pool
        scope = _mask_fingerprint.get()
        if scope is not None and scope[0] is player:
            self.expected = scope[1]()
        else:
            self.expected = _fingerprint(player)
        self.native_inventory = player.data.native_artifacts is not None
        self.board = {
            h: ProjectedUnit.of(u, native_inventory=self.native_inventory)
            for h, u in player.board.items()
        }
        self.bench = [
            ProjectedUnit.of(u, native_inventory=self.native_inventory) if u else None
            for u in player.bench
        ]
        self.offgrid = [
            ProjectedUnit.of(u, native_inventory=self.native_inventory)
            for u in player.offgrid_champions
        ]
        self.bag = list(player.item_bag)
        self.lucky_chest_offer = player.lucky_chest_offer
        self.bag_refs = None
        self.artifact_reforges = []
        self.artifact_bag_grants = []
        self.key_slots = frozenset()
        if self.native_inventory:
            from engine.native_inventory import (
                key_bench_claims,
                validate_owned_inventory,
            )

            try:
                view = validate_owned_inventory(player)
                claims = key_bench_claims(player)
            except ValueError as error:
                raise _illegal(str(error)) from error
            if not view.known or claims is None:
                raise _illegal("native inventory and key history must be observed")
            self.bag_refs = list(view.bag_refs)
            self.key_slots = frozenset(claims)
        self.updates = {u.source: u for u in self.units()}
        self.gold, self.slots = player.gold, list(player.shop.slots)
        self.offers = list(player.shop.offers)
        self.guarantee = player.shop_guarantee_state
        self.avatar_draws = player.avatar_draws
        self.fresh = self.affected = None
        self.offering, self.offering_converted = None, False
        self.result = None
        self.protected = set()
        self.displacements = []
        self.elderwood_placements = player.elderwood_placements
        self.old_capacity = capacity_for_board(player, player.board.values())
        self.old_weight = used_team_slots(player.board.values())
        self.expected_pool = (
            tuple(sorted(pool.snapshot().items())) if pool is not None else None
        )
        self.final_pool = (
            dict(self.expected_pool) if self.expected_pool is not None else None
        )

    def free_bench(self):
        return next(
            (
                i
                for i, unit in enumerate(self.bench)
                if unit is None and i not in self.key_slots
            ),
            None,
        )

    def grid_units(self):
        return [self.board[h] for h in sorted(self.board)] + [
            u for u in self.bench if u is not None
        ]

    def units(self):
        return [*self.grid_units(), *self.offgrid]

    def find(self, source):
        return next((u for u in self.units() if u.source is source), None)

    def update(self, old, new):
        self.board = {h: new if u is old else u for h, u in self.board.items()}
        self.bench = [new if u is old else u for u in self.bench]
        self.offgrid = [new if u is old else u for u in self.offgrid]
        if new.source is not None:
            self.updates[new.source] = new
        if self.affected is old:
            self.affected = new

    def remove(self, unit):
        self.board = {h: u for h, u in self.board.items() if u is not unit}
        self.bench = [None if u is unit else u for u in self.bench]
        self.offgrid = [u for u in self.offgrid if u is not unit]
        if unit.source is not None:
            self.updates[unit.source] = replace(
                unit,
                alpha_choice=None,
                emerald_choice=False,
                native_artifact_refs=(None,) * len(unit.items)
                if self.native_inventory
                else None,
            )

    def combine(self, group):
        if any(
            u is None or u.temporary_unit_lease is not None or u.temporary_item_grants
            for u in group
        ):
            raise _illegal("temporary ownership cannot be consumed by a merge")
        fielded = [u for u in group if any(u is b for b in self.board.values())]
        keeper = fielded[0] if fielded else group[0]
        consumed = [u for u in group if u is not keeper]
        earned = keeper.permanent_bonuses
        for u in consumed:
            earned.add_all(u.permanent_bonuses.values)
        if any(not math.isfinite(v) for v in earned.values.values()):
            raise ValueError("permanent bonuses must be finite")
        items, grants = list(keeper.items), list(keeper.item_grants)
        physical_refs = (
            list(keeper.native_artifact_refs) if self.native_inventory else None
        )
        for u in consumed:
            bundles = {grant.provider_index: grant for grant in u.item_grants}
            for index in u.owned_item_indices:
                item = u.items[index]
                grant = bundles.get(index)
                additions, next_grants = [item], list(grants)
                added_refs = (
                    [u.native_artifact_refs[index]] if self.native_inventory else None
                )
                if grant is not None:
                    positions = sorted((index, *grant.child_indices))
                    remap = {
                        old: len(items) + offset for offset, old in enumerate(positions)
                    }
                    additions = [u.items[old] for old in positions]
                    if self.native_inventory:
                        added_refs = [u.native_artifact_refs[old] for old in positions]
                    next_grants.append(
                        GeneratedItemGrant(
                            remap[index],
                            tuple(remap[old] for old in grant.child_indices),
                            grant.kind,
                        )
                    )
                try:
                    self.p.registry.validate_loadout(
                        [i.id for i in (*items, *additions)], item_grants=next_grants
                    )
                except ItemError:
                    self.bag.append(
                        item
                    )  # Temporary children disappear with an overflowing provider.
                    if self.native_inventory:
                        self.bag_refs.append(u.native_artifact_refs[index])
                else:
                    items.extend(additions)
                    if self.native_inventory:
                        physical_refs.extend(added_refs)
                    grants = next_grants
            self.remove(u)
        choices = [u.alpha_choice for u in group if u.alpha_choice is not None]
        new = replace(
            keeper,
            star_level=keeper.star_level + 1,
            items=tuple(items),
            item_grants=tuple(grants),
            native_artifact_refs=tuple(physical_refs)
            if self.native_inventory
            else None,
            permanent=tuple(sorted(earned.values.items())),
            alpha_choice=min(choices) if choices else None,
            emerald_choice=any(u.emerald_choice for u in group),
        )
        self.update(keeper, new)
        self.affected = new
        if fielded:
            self.protected.add(new.source)

    def upgrades(self, champion_id):
        from engine.player import COPIES_TO_UPGRADE, MAX_STAR_LEVEL

        pool_id = self.p.data.champions[champion_id].pool_id
        for star in range(1, MAX_STAR_LEVEL):
            while True:
                group = [
                    u
                    for u in self.grid_units()
                    if u.champion.pool_id == pool_id and u.star_level == star
                ]
                if len(group) < COPIES_TO_UPGRADE:
                    break
                self.combine(group[:COPIES_TO_UPGRADE])
        size = self.p.config.bench_size
        overflow = [u for u in self.bench[size:] if u is not None]
        del self.bench[size:]
        for u in overflow:
            free = self.free_bench()
            if free is None:
                raise _illegal("combine left an unowned bench overflow")
            self.bench[free] = u

    def acquire(self, champion_id, star_level=1, temporary_lease=None):
        from engine.player import COPIES_TO_UPGRADE
        from engine.set18_avatar import (
            TRAIT,
            army_admission,
            chosen_origin,
            program_for,
        )

        if TRAIT in self.p.data.champions[champion_id].traits:
            program = program_for(self.p.data)
            if program is not None and program.is_avatar(champion_id):
                origin = chosen_origin(program, self.units())
                rng = None
                if origin is None and champion_id == program.base:
                    import random

                    rng = random.Random(f"{self.p.avatar_seed}:{self.p.player_id}:{self.avatar_draws}")
                    self.avatar_draws += 1
                champion_id, offers = army_admission(program, champion_id, origin, self.offers, rng)
                self.offers = list(offers)
                self.slots = [offer.champion_id if offer is not None else None for offer in offers]

        pool_id = self.p.data.champions[champion_id].pool_id
        free = self.free_bench()
        merge_possible = free is None and sum(
            u.champion.pool_id == pool_id and u.star_level == star_level
            for u in self.grid_units()
        ) >= COPIES_TO_UPGRADE - 1
        offgrid = free is None and not merge_possible
        if offgrid and self.kind != "loot_champion_grant":
            raise _illegal(f"{self.p.name}'s bench is full")
        fresh = ProjectedUnit(
            None,
            self.p.data.champions[champion_id],
            star_level,
            (),
            (),
            None,
            False,
            temporary_unit_lease=temporary_lease,
            native_artifact_refs=() if self.native_inventory else None,
        )
        self.fresh = self.affected = fresh
        if offgrid:
            self.offgrid.append(fresh)
            self.result = fresh
            return
        if free is None:
            self.bench.append(fresh)
        else:
            self.bench[free] = fresh
        if temporary_lease is None:
            self.upgrades(champion_id)
        owned = self.units()
        # Preserve the historical public return; affected separately names the
        # actual keeper for projections, even if an older higher star exists.
        self.result = (
            fresh
            if any(u is fresh for u in owned)
            else max(
                (u for u in owned if u.champion.pool_id == pool_id),
                key=lambda u: u.star_level,
            )
        )

    def capacity(self):
        return capacity_for_board(
            self.p, self.board.values(), owned_units=self.units(), item_bag=self.bag
        )

    def finish(self):
        from engine.set18_elderwood import project_placements

        cap = self.capacity()
        weight = used_team_slots(self.board.values())
        if weight > cap and self.kind != "move_on_board":
            if cap < self.old_capacity:
                # Removal can itself lose another dynamic breakpoint. Recompute
                # the full final membership after every deterministic removal.
                for h in sorted(tuple(self.board)):
                    if used_team_slots(self.board.values()) <= self.capacity():
                        break
                    u = self.board[h]
                    if u.source in self.protected:
                        continue
                    free = self.free_bench()
                    if free is None:
                        raise _illegal(
                            "capacity loss has no bench home for every displaced body"
                        )
                    self.bench[free] = self.board.pop(h)
                    self.displacements.append((h, u.uid, free))
                if used_team_slots(self.board.values()) > self.capacity():
                    raise _illegal("capacity loss cannot preserve protected body")
            else:
                old_sources = set(self.p.board.values())
                # Preserve non-worsening removal/bench-only operations on an
                # already invalid imported board; insertion is never repaired.
                nonadding = all(u.source in old_sources for u in self.board.values())
                if not nonadding or weight > self.old_weight:
                    raise _illegal(
                        f"{self.p.name} can field {cap} units worth of team slots at level {self.p.level}; this move needs {weight}"
                    )
        if self.kind != "expire_temporary":
            from types import SimpleNamespace

            from engine.wisp_ownership import validate_counterfactual_temporary_expiry

            view = SimpleNamespace(
                data=self.p.data,
                config=self.p.config,
                level=self.p.level,
                augments=self.p.augments,
                board=self.board,
                bench=self.bench,
                item_bag=self.bag,
                all_units=self.units(),
            )
            try:
                validate_counterfactual_temporary_expiry(view)
            except ValueError as exc:
                raise _illegal(str(exc)) from exc
        receipt = CapacityReceipt(
            self.kind,
            self.old_capacity,
            self.capacity(),
            self.old_weight,
            used_team_slots(self.board.values()),
            tuple(self.displacements),
        )
        ledger, bag_refs, operation_uid = None, None, None
        if self.native_inventory:
            index = len(self.p.native_artifact_ledger.operations)
            operation_uid = f"owned-transition:{index}"
            while operation_uid in self.p.native_artifact_ledger.operations:
                index += 1
                operation_uid = f"owned-transition:{index}"
            try:
                ledger, bag_refs, _ = _project_transition_inventory(
                    self.p, self.bag, self.bag_refs, tuple(self.units()), self.board,
                    operation_uid, self.artifact_reforges, self.artifact_bag_grants,
                )
            except ValueError as error:
                raise _illegal(str(error)) from error
        try:
            elderwood = project_placements(self.p, self.board, remembered=self.elderwood_placements)
        except ValueError as error:
            raise _illegal(str(error)) from error
        return OwnedTransitionPlan(
            MappingProxyType(dict(self.board)),
            tuple(self.bench),
            tuple(self.bag),
            tuple(self.updates.values()),
            self.affected,
            self.result,
            self.gold,
            tuple(self.slots),
            self.fresh,
            self.expected,
            self.expected_pool,
            tuple(sorted(self.final_pool.items()))
            if self.final_pool is not None
            else None,
            receipt,
            self.offering,
            self.offering_converted,
            tuple(self.offers),
            self.guarantee,
            ledger,
            bag_refs,
            self.avatar_draws,
            tuple(self.artifact_reforges),
            operation_uid,
            self.lucky_chest_offer,
            tuple(self.artifact_bag_grants),
            elderwood.remembered if elderwood is not None and any(elderwood.remembered)
            else self.p.elderwood_placements,
            tuple(self.offgrid),
        )


def _plan_item_remover(player, candidate, owned, incoming):
    blocked = player.registry.native_item_policies[incoming.id].blocked_item_ids
    if any(item.id in blocked for item in owned.owned_items):
        raise _illegal("Item Remover cannot target this loadout")
    excluded = set(incoming.params["IgnoreTags"])
    from engine.set18_consumables import item_tags_by_id

    tags = item_tags_by_id(player.data)
    removed = {index for index in owned.owned_item_indices
               if not any(tag == prefix or tag.startswith(f"{prefix}.")
                          for tag in tags.get(owned.items[index].id, ()) for prefix in excluded)
               and not owned.items[index].params.get("InstantUse")}
    if not removed:
        raise _illegal("Item Remover requires an eligible item")
    _detach_items(candidate, owned, {index: owned.items[index] for index in removed})


def _detach_items(candidate, owned, replacements, *, discarded=()):
    removed = replacements.keys() | set(discarded)
    generated = {index for grant in owned.item_grants if grant.provider_index in removed
                 for index in grant.child_indices}
    kept = [index for index in range(len(owned.items)) if index not in removed and index not in generated]
    remap = {index: new for new, index in enumerate(kept)}
    first_slot = len(candidate.bag)
    stored = sorted(replacements)
    candidate.bag.extend(replacements[index] for index in stored)
    refs = None
    if candidate.native_inventory:
        for slot, index in enumerate(stored, start=first_slot):
            donor = owned.native_artifact_refs[index]
            if donor is not None and replacements[index] != owned.items[index]:
                candidate.artifact_reforges.append((slot, donor))
        candidate.bag_refs.extend(owned.native_artifact_refs[index] if replacements[index] == owned.items[index] else None
                                  for index in stored)
        refs = tuple(owned.native_artifact_refs[index] for index in kept)
    candidate.update(owned, replace(
        owned, items=tuple(owned.items[index] for index in kept), native_artifact_refs=refs,
        item_grants=tuple(replace(grant, provider_index=remap[grant.provider_index],
                                  child_indices=tuple(remap[index] for index in grant.child_indices))
                          for grant in owned.item_grants if grant.provider_index in remap),
        temporary_item_grants=tuple(replace(grant, child_indices=tuple(remap[index] for index in grant.child_indices))
                                    for grant in owned.temporary_item_grants),
    ))


def _plan_ordinary_equip(player, candidate, owned, incoming, incoming_ref):
    items = list(owned.items)
    physical_refs = list(owned.native_artifact_refs) if candidate.native_inventory else None
    grants = owned.item_grants
    temporary = owned.temporary_item_grants
    equipped = incoming
    if incoming.is_component:
        for i, held in enumerate(items):
            if i not in owned.owned_item_indices or not held.is_component:
                continue
            combined = player.registry.combine(held.id, incoming.id)
            if combined is not None:
                equipped = player.registry.get(combined)
                items.pop(i)
                if candidate.native_inventory:
                    physical_refs.pop(i)
                grants = tuple(
                    GeneratedItemGrant(
                        g.provider_index - (g.provider_index > i),
                        tuple(j - (j > i) for j in g.child_indices),
                        g.kind,
                    )
                    for g in grants
                )
                temporary = tuple(
                    replace(g, child_indices=tuple(j - (j > i) for j in g.child_indices))
                    for g in temporary
                )
                break
    items.append(equipped)
    if candidate.native_inventory:
        physical_refs.append(incoming_ref)
    from engine.items import canonicalize_temporary_items

    if candidate.native_inventory:
        children = {i for grant in temporary for i in grant.child_indices}
        order = [i for i in range(len(items)) if i not in children] + sorted(children)
        physical_refs = [physical_refs[i] for i in order]
    items, grants, temporary = canonicalize_temporary_items(items, grants, temporary)
    try:
        player.registry.validate_loadout([i.id for i in items], item_grants=grants,
                                         temporary_item_grants=temporary)
    except ItemError as exc:
        raise _illegal(str(exc)) from exc
    candidate.update(owned, replace(owned, items=tuple(items), item_grants=grants,
                                   temporary_item_grants=temporary,
                                   native_artifact_refs=tuple(physical_refs) if candidate.native_inventory else None))
    return equipped


def plan_owned_transition(
    player,
    kind,
    *,
    bench_index=None,
    hex_=None,
    destination=None,
    unit=None,
    item_id=None,
    bag_index=None,
    slot=None,
    champion_id=None,
    pool=None,
    group=None,
    emblem_ids=(),
    star_level=1,
    temporary_lease=None,
    purchase=None,
    sale_credit=False,
):
    """Build the one authoritative complete final owned-state projection."""
    from engine.wisp_ownership import (
        compile_wisp_ownership_capabilities,
        validate_owned_wisp_ownership_facts,
    )

    if compile_wisp_ownership_capabilities(player.data).enabled:
        try:
            validate_owned_wisp_ownership_facts(
                player, round_id=getattr(player.wisp_state, "round_id", None)
            )
            if not player.wisp_ownership_state.history_known:
                raise _illegal("unknown owned ownership state")
        except ValueError as exc:
            raise _illegal(str(exc)) from exc
    c = _Candidate(player, kind, pool)
    if kind == "move_to_board":
        if (
            not isinstance(bench_index, int)
            or not 0 <= bench_index < len(c.bench)
            or c.bench[bench_index] is None
        ):
            raise _illegal("bench slot is empty or out of range")
        player._check_own_hex(hex_)
        incoming = c.bench[bench_index]
        occupant = c.board.get(hex_)
        c.board[hex_], c.bench[bench_index] = incoming, occupant
        c.protected.add(incoming.source)
    elif kind == "move_to_bench":
        if hex_ not in c.board:
            raise _illegal(f"no unit on {hex_}")
        if bench_index is None:
            bench_index = c.free_bench()
            if bench_index is None:
                raise _illegal(f"{player.name}'s bench is full")
        if (
            not isinstance(bench_index, int)
            or not 0 <= bench_index < len(c.bench)
            or c.bench[bench_index] is not None
            or bench_index in c.key_slots
        ):
            raise _illegal("bench destination is unavailable")
        c.bench[bench_index] = c.board.pop(hex_)
    elif kind == "move_on_board":
        if hex_ not in c.board:
            raise _illegal(f"no unit on {hex_}")
        player._check_own_hex(destination)
        if hex_ != destination:
            incoming, occupant = c.board[hex_], c.board.get(destination)
            from engine.set18_elderwood import placement_program, project_placements

            plant_view = project_placements(player) if placement_program(player.data) else None
            if plant_view is not None and destination in plant_view.active:
                plants = list(plant_view.remembered)
                plants[plant_view.active.index(destination)] = hex_
                c.elderwood_placements = tuple(plants)
            c.board[destination] = incoming
            if occupant is not None:
                c.board[hex_] = occupant
            else:
                del c.board[hex_]
    elif kind == "augment_clear":
        if pool is None or pool.data is not player.data:
            raise _illegal("clearing the army requires its shared pool")
        for owned in tuple(c.units()):
            source = owned.source
            if owned.temporary_unit_lease is not None or owned.temporary_item_grants:
                raise _illegal("temporary ownership holder cannot be removed")
            c.bag.extend(owned.owned_items)
            if c.native_inventory:
                c.bag_refs.extend(owned.native_artifact_refs[i] for i in owned.owned_item_indices)
            pool_id = source.champion.pool_id
            count = c.final_pool[pool_id] + source.pool_copies
            if count > player.config.pool_sizes[source.champion.cost]:
                raise _illegal("clearing the army would exceed pool capacity")
            c.final_pool[pool_id] = count
            if sale_credit:
                c.gold += source.sell_value()
            c.remove(owned)
    elif kind == "sell":
        owned = c.find(unit)
        if owned is None:
            raise _illegal(f"{player.name} does not own {unit.name}")
        if owned.temporary_unit_lease is not None or owned.temporary_item_grants:
            raise _illegal("temporary ownership holder cannot be sold")
        c.bag.extend(owned.owned_items)
        if c.native_inventory:
            c.bag_refs.extend(
                owned.native_artifact_refs[index] for index in owned.owned_item_indices
            )
        c.remove(owned)
        c.result = unit.sell_value()
        c.gold += c.result
        if pool is not None:
            count = c.final_pool[unit.champion.pool_id] + unit.pool_copies
            if count > player.config.pool_sizes[unit.champion.cost]:
                raise _illegal("sale would exceed pool capacity")
            c.final_pool[unit.champion.pool_id] = count
    elif kind == "consume_combat_potions":
        for owned in tuple(c.board.values()):
            indices = tuple(index for index in owned.owned_item_indices
                            if owned.items[index].params.get("SingleUseAfterActivation")
                            and f"single_use_item:{index}" in getattr(owned.source, "_effect_once", ()))
            if indices:
                _detach_items(c, owned, {}, discarded=indices)
    elif kind == "return_rival_emblems":
        from engine.native_inventory import validate_item_holder
        from engine.set18_rival_native import KHAZIX, program_for

        program = program_for(player.data)
        allowed = program.get("ReturnEmblems", {}) if program is not None else {}
        if (type(emblem_ids) is not tuple or not emblem_ids or len(set(emblem_ids)) != len(emblem_ids)
                or any(identity not in allowed.values() for identity in emblem_ids)):
            raise _illegal("Rival return requires source-declared evolution emblems")
        for identity in emblem_ids:
            for owned in tuple(c.units()):
                if owned.champion.id != KHAZIX:
                    continue
                index = next((index for index in owned.owned_item_indices
                              if owned.items[index].id == identity), None)
                if index is None:
                    continue
                item = owned.items[index]
                if c.native_inventory:
                    try:
                        validate_item_holder((*c.bag, item), player.registry.native_item_policies,
                                             capacity=player.data.native_armories.native_defaults["item_holder_capacity"])
                    except ValueError:
                        continue
                _detach_items(c, owned, {index: item})
    elif kind == "equip":
        owned = c.find(unit)
        if owned is None:
            raise _illegal(f"{player.name} does not own {unit.name}")
        if bag_index is None:
            index = next(
                (i for i, item in enumerate(c.bag) if item.id == item_id), None
            )
            if index is None:
                raise _illegal(f"{player.name} has no {item_id!r} in the item bag")
        else:
            if type(bag_index) is not int or not 0 <= bag_index < len(c.bag):
                raise _illegal("item bag occurrence index is out of range")
            index = bag_index
            if item_id is not None and c.bag[index].id != item_id:
                raise _illegal("item bag occurrence definition differs")
        if owned.temporary_unit_lease is not None:
            raise _illegal("temporary champion cannot be manually equipped")
        incoming = c.bag.pop(index)
        incoming_ref = c.bag_refs.pop(index) if c.native_inventory else None
        action = incoming.params.get("InstantUse")
        if action == "remove_items":
            _plan_item_remover(player, c, owned, incoming)
            if incoming.params.get("Reusable"):
                c.bag.insert(index, incoming)
                if c.native_inventory:
                    c.bag_refs.insert(index, incoming_ref)
            c.result = incoming
        elif action == "duplicate_champion":
            identity = owned.champion.pool_id
            if owned.champion.cost not in incoming.params["ChampionCosts"] or identity not in player.data.pool_champion_ids:
                raise _illegal("Champion Duplicator cannot target this champion tier")
            if pool is None or pool.data is not player.data or c.final_pool[identity] <= 0:
                raise _illegal("Champion Duplicator requires an available shared pool copy")
            c.final_pool[identity] -= 1
            c.acquire(owned.champion.id)
            c.result = incoming
        elif action == "reforge_items":
            from engine.set18_consumables import plan_reforge

            try:
                replacements = plan_reforge(player, owned, incoming)
            except ValueError as exc:
                raise _illegal(str(exc)) from exc
            _detach_items(c, owned, replacements)
            c.result = incoming
        elif action == "open_lucky_chest":
            from engine.set18_lucky_chests import plan_offer

            try:
                c.lucky_chest_offer = plan_offer(player, incoming, owned.champion.id)
            except ValueError as error:
                raise _illegal(str(error)) from error
            c.result = incoming
        elif action:
            raise _illegal("instant-use behavior is unavailable for this item")
        else:
            c.result = _plan_ordinary_equip(player, c, owned, incoming, incoming_ref)
        c.protected.add(unit)
    elif kind == "choose_lucky_chest":
        from engine.set18_lucky_chests import validate_offer

        offer = c.lucky_chest_offer
        try:
            validate_offer(player.data, offer)
        except ValueError as error:
            raise _illegal(str(error)) from error
        if offer is None or type(slot) is not int or not 0 <= slot < len(offer.options):
            raise _illegal("Lucky Item Chest choice is out of range")
        identity = offer.options[slot]
        if not player.can_add_item(identity):
            raise _illegal("Lucky Item Chest selection requires item bag space")
        c.result = player.registry.get(identity)
        c.bag.append(c.result)
        if c.native_inventory:
            c.bag_refs.append(None)
        c.lucky_chest_offer = None
    elif kind == "pick_offering":
        if not player.realm_offer:
            raise _illegal(f"{player.name} has no realm offering pending")
        if not isinstance(slot, int) or not 0 <= slot < len(player.realm_offer):
            raise _illegal(f"realm offering {slot} is out of range")
        chosen = player.realm_offer[slot]
        if chosen.champion_id not in player.data.champions:
            raise _illegal("unknown offering champion")
        try:
            component = (
                player.registry.get(chosen.component_id)
                if chosen.component_id is not None
                else None
            )
        except ItemError as exc:
            raise _illegal(str(exc)) from exc
        if c.free_bench() is not None:
            c.acquire(chosen.champion_id)
        else:
            champion = player.data.champions[chosen.champion_id]
            c.fresh = ProjectedUnit(None, champion, 1, (), (), None, False)
            c.gold += economy.sell_value(champion.cost, 1)
            c.offering_converted = True
        if component is not None:
            c.bag.append(component)
            if c.native_inventory:
                c.bag_refs.append(None)
                if component.native_artifact is not None:
                    c.artifact_bag_grants.append(len(c.bag) - 1)
        c.offering, c.result = chosen, chosen
    elif kind == "acquire":
        if (
            champion_id not in player.data.champions
            or type(star_level) is not int
            or not 1
            <= star_level
            <= __import__("engine.player", fromlist=["MAX_STAR_LEVEL"]).MAX_STAR_LEVEL
        ):
            raise _illegal("invalid starred ownership grant")
        c.acquire(champion_id, star_level, temporary_lease)
    elif kind == "temporary_items":
        from engine.wisp_ownership import (
            TemporaryItemGrant,
            compile_wisp_ownership_capabilities,
        )

        cap = compile_wisp_ownership_capabilities(player.data).definitions[
            purchase.definition_id
        ]
        item = player.data.items[cap.params["ItemId"]]
        count = cap.params["NumBeltsToGrant"]
        ordinal = 0
        for h in sorted(c.board):
            owned = c.board[h]
            if (
                getattr(owned.source, "is_summon", False)
                or owned.temporary_unit_lease is not None
            ):
                continue
            additions = []
            for _ in range(count - ordinal):
                try:
                    player.registry.validate_loadout(
                        [i.id for i in (*owned.items, *additions, item)],
                        item_grants=owned.item_grants,
                    )
                except ItemError:
                    break
                additions.append(item)
            if additions:
                grant = TemporaryItemGrant(
                    purchase,
                    tuple(range(len(owned.items), len(owned.items) + len(additions))),
                    tuple(range(ordinal, ordinal + len(additions))),
                )
                c.update(
                    owned,
                    replace(
                        owned,
                        items=(*owned.items, *additions),
                        temporary_item_grants=(*owned.temporary_item_grants, grant),
                        native_artifact_refs=(
                            *owned.native_artifact_refs,
                            *((None,) * len(additions)),
                        )
                        if c.native_inventory
                        else None,
                    ),
                )
                ordinal += len(additions)
            if ordinal == count:
                break
        if ordinal != count:
            raise _illegal("all temporary components require real free slots")
    elif kind == "expire_temporary":
        from engine.items import GeneratedItemGrant

        for owned in tuple(c.units()):
            lease = owned.temporary_unit_lease
            if lease is not None and (purchase is None or lease.purchase == purchase):
                if c.final_pool is None:
                    raise _illegal("temporary expiry requires physical pool")
                from engine.player import COPIES_TO_UPGRADE

                copies = COPIES_TO_UPGRADE ** (owned.star_level - 1)
                c.final_pool[owned.champion.pool_id] += copies
                if (
                    c.final_pool[owned.champion.pool_id]
                    > player.config.pool_sizes[owned.champion.cost]
                ):
                    raise _illegal("temporary expiry exceeds pool mass")
                c.remove(owned)
                continue
            removed = {
                i
                for g in owned.temporary_item_grants
                if purchase is None or g.purchase == purchase
                for i in g.child_indices
            }
            if not removed:
                continue
            kept = [i for i in range(len(owned.items)) if i not in removed]
            remap = {old: new for new, old in enumerate(kept)}
            grants = tuple(
                GeneratedItemGrant(
                    remap[g.provider_index],
                    tuple(remap[i] for i in g.child_indices),
                    g.kind,
                )
                for g in owned.item_grants
            )
            temporary = tuple(
                replace(g, child_indices=tuple(remap[i] for i in g.child_indices))
                for g in owned.temporary_item_grants
                if purchase is not None and g.purchase != purchase
            )
            c.update(
                owned,
                replace(
                    owned,
                    items=tuple(owned.items[i] for i in kept),
                    native_artifact_refs=tuple(
                        owned.native_artifact_refs[i] for i in kept
                    )
                    if c.native_inventory
                    else None,
                    item_grants=grants,
                    temporary_item_grants=temporary,
                ),
            )
    elif kind in ("buy", "grant", "offering", "loot_champion_grant"):
        if kind == "buy":
            try:
                player.shop.assert_champion_slot(slot)
            except ValueError as exc:
                raise _illegal(str(exc)) from exc
            try:
                offer = player.shop.offer_at(slot)
                cost = player.shop.offer_price(slot)
            except ValueError as exc:
                raise _illegal(str(exc)) from exc
            champion_id = offer.champion_id
            if c.gold < cost:
                raise _illegal(
                    f"{player.name} has {c.gold} gold, needs {cost} for {player.data.champions[champion_id].display_name}"
                )
            c.gold -= cost
            c.slots[slot] = None
            c.offers[slot] = None
            if c.guarantee.pending is not None:
                from engine.shop_offers import (
                    ShopGuaranteeState,
                    compile_shop_offer_capabilities,
                )

                target = (
                    compile_shop_offer_capabilities(player.data)
                    .guarantees[c.guarantee.pending.definition_id]
                    .target_cost_tier
                )
                if player.data.champions[champion_id].cost == target:
                    c.guarantee = ShopGuaranteeState(c.guarantee.history_known, None)
        elif champion_id not in player.data.champions:
            raise _illegal("unknown grant champion")
        if kind == "loot_champion_grant" and (
            (player.data.native_schedule or {}).get("ChampionPickupOverflowOffGrid") is not True
            or player.data.champions[champion_id].pool_id not in player.data.pool_champion_ids
            or pool is None or pool.data is not player.data
        ):
            raise _illegal("native loot champion grant requires the pinned pickup handler and its pool")
        if kind in ("grant", "loot_champion_grant"):
            from engine.player import COPIES_TO_UPGRADE, MAX_STAR_LEVEL

            if type(star_level) is not int or not 1 <= star_level <= MAX_STAR_LEVEL:
                raise _illegal("invalid champion grant star level")
            pool_id = player.data.champions[champion_id].pool_id
            copies = COPIES_TO_UPGRADE ** (star_level - 1)
            if not player.alive or pool is None or c.final_pool.get(pool_id, 0) < copies:
                raise _illegal("grant unavailable")
            c.final_pool[pool_id] -= copies
        c.acquire(champion_id, offer.star_level if kind == "buy" else star_level)
    elif kind in ("combine", "upgrades"):
        if kind == "combine":
            c.combine([c.find(u) for u in group])
        else:
            c.upgrades(champion_id)
    else:
        raise _illegal(f"unknown owned transition {kind!r}")
    return c.finish()


def _projected_rider_state(player, plan):
    """Validate/prune before any constructor, inventory, pool or callback mutation."""
    from types import SimpleNamespace

    from engine import sprykin_ownership

    if not sprykin_ownership.native_enabled(player.data):
        return None
    sprykin_ownership.validate_player(player)
    # Fresh bodies have no runtime UID until commit. An unselected local ID is
    # sufficient for pure membership validation and consumes no global UID.
    fresh_uid = max((unit.uid for unit in player.all_units), default=-1) + 1
    projected = {
        slot: SimpleNamespace(
            uid=view.uid if view.source is not None else fresh_uid,
            champion=view.champion,
            items=view.items,
        )
        for slot, view in plan.board.items()
    }
    return sprykin_ownership.prune_state(
        player.data, player.sprykin_rider_state, projected, augments=player.augments
    )


def prepare_owned_transition_install(player, plan, pool=None):
    if _fingerprint(player) != plan.expected:
        raise _illegal("stale owned transition")
    if plan.expected_pool is not None and (
        pool is None or tuple(sorted(pool.snapshot().items())) != plan.expected_pool
    ):
        raise _illegal("stale owned transition pool")
    _projected_rider_state(player, plan)
    if plan.fresh is None:
        return None
    from engine import player as player_module

    return player_module.UnitInstance(
        plan.fresh.champion,
        plan.fresh.star_level,
        registry=player.registry,
        temporary_ownership_known=plan.fresh.temporary_ownership_known,
        temporary_unit_lease=plan.fresh.temporary_unit_lease,
        temporary_item_grants=plan.fresh.temporary_item_grants,
    )


def install_owned_transition(
    player: PlayerState,
    plan: OwnedTransitionPlan,
    pool: SharedPool | None = None,
    *,
    prepared_fresh=None,
    committed_gold=None,
):
    """Commit a validated plan once, preserving all original survivor identities."""
    if _fingerprint(player) != plan.expected:
        raise _illegal("stale owned transition")
    if plan.expected_pool is not None and (
        pool is None or tuple(sorted(pool.snapshot().items())) != plan.expected_pool
    ):
        raise _illegal("stale owned transition pool")
    if committed_gold is not None and (
        type(committed_gold) is not int or committed_gold < 0
    ):
        raise _illegal("invalid committed ownership gold")
    owned_views = (*plan.board.values(), *plan.bench, *plan.offgrid_champions)
    ledger, bag_refs, new_artifact_uids = plan.native_artifact_ledger, plan.native_artifact_bag_refs, ()
    if plan.artifact_reforges or plan.artifact_bag_grants:
        units = tuple(view for view in owned_views if view is not None)
        try:
            ledger, bag_refs, new_artifact_uids = _project_transition_inventory(
                player, plan.item_bag, bag_refs, units, plan.board,
                plan.inventory_operation_uid, plan.artifact_reforges, plan.artifact_bag_grants,
            )
        except ValueError as error:
            raise _illegal(str(error)) from error
    rider_state = _projected_rider_state(player, plan)
    actual = {u.source: u.source for u in plan.unit_updates}
    fresh = prepared_fresh
    if plan.fresh is not None and fresh is None:
        # Retain the established constructor patch surface for delivery faults.
        from engine import player as player_module

        fresh = player_module.UnitInstance(
            plan.fresh.champion, plan.fresh.star_level, registry=player.registry
        )

    def resolve(view):
        return fresh if view.source is None else actual[view.source]

    updates = list(plan.unit_updates)
    if fresh is not None:
        updates.extend(
            u
            for u in owned_views
            if u is not None and u.source is None
        )
    fresh_states = player.native_ornn_states
    if fresh is not None and any(
        view is not None and view.source is None
        for view in owned_views
    ):
        from engine.native_context import project_fresh_actor_history

        fresh_states = project_fresh_actor_history(player, fresh)
    if committed_gold is not None:
        player.gold = committed_gold
    for view in updates:
        target = resolve(view)
        if ProjectedUnit.of(
            target, native_inventory=player.data.native_artifacts is not None
        ) != replace(view, source=target):
            target._star_level = view.star_level
            target.replace_item_loadout(
                view.items,
                item_grants=view.item_grants,
                temporary_item_grants=view.temporary_item_grants,
                native_artifact_refs=view.native_artifact_refs,
            )
            target.temporary_ownership_known = view.temporary_ownership_known
            target.temporary_unit_lease = view.temporary_unit_lease
            target._permanent_bonuses = view.permanent_bonuses
            target.alpha_choice, target.emerald_choice = (
                view.alpha_choice,
                view.emerald_choice,
            )
            target._invalidate()
    player.board.clear()
    player.board.update({h: resolve(u) for h, u in plan.board.items()})
    player.bench[:] = [resolve(u) if u is not None else None for u in plan.bench]
    player.offgrid_champions = tuple(resolve(u) for u in plan.offgrid_champions)
    player.sprykin_rider_state = rider_state
    player.item_bag[:] = plan.item_bag
    player.lucky_chest_offer = plan.lucky_chest_offer
    player.elderwood_placements = plan.elderwood_placements
    if player.data.native_artifacts is not None:
        if new_artifact_uids:
            from engine.native_item_grants import reserve_physical_item_ids

            reserve_physical_item_ids(new_artifact_uids)
        player.native_artifact_ledger = ledger
        player.native_artifact_bag_refs = bag_refs
    from engine.native_context import bind_owned_unit
    from engine.set18_akali_ap import refresh_owned_form
    from engine.set18_rival_native import project_unit

    for unit in player.all_units:
        bind_owned_unit(player, unit)
        project_unit(player, unit)
        if player.match_adaptor_enabled:
            refresh_owned_form(player, unit)
    player.native_ornn_states = fresh_states
    player.gold = plan.gold if committed_gold is None else committed_gold
    player.avatar_draws = plan.avatar_draws
    player.shop._offers = plan.shop_offers
    player.shop.guarantee_state = plan.shop_guarantee
    if plan.offering is not None:
        player.realm_offer = ()
        player.taken_offering = plan.offering
        player.realm_pick_was_sold = plan.offering_converted
    if pool is not None and plan.final_pool is not None:
        pool._remaining = dict(plan.final_pool)
    result = (
        resolve(plan.result) if isinstance(plan.result, ProjectedUnit) else plan.result
    )
    return result, (plan.receipt,)


def drain_owned_transition_outbox(outbox):
    for receipt in outbox:
        publish_receipt(receipt)


def commit_owned_transition(player, plan, pool=None):
    result, outbox = install_owned_transition(player, plan, pool)
    drain_owned_transition_outbox(outbox)
    return result

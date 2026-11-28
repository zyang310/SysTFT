"""Pure physical-inventory preflight and projection (doc99 entry161.70).

Definition identities select source policies. Only explicit physical UIDs select
owned histories. This layer allocates neither UIDs nor rewards, and never reads
source files or mutable planning/combat clocks.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from types import MappingProxyType, SimpleNamespace

from engine import native_armory as armory
from engine import native_artifact_ownership as ownership
from engine.native_artifacts import (
    NativeArtifactCatalog,
    NativeArtifactProfile,
    NativeArtifactSourceContext,
)
from engine.schema import ItemDef


class UnknownInventoryContext(ValueError):
    """An imported or unbound inventory cannot authorize an owned transition."""


_next_owned_actor_id = 1


def reserve_owned_actor_ids(identities):
    """Reserve imported/historical identities after complete caller preflight.

    Validate the entire input before changing the monotonic allocator. None is
    explicitly unobserved and never receives an identity from this operation.
    """
    global _next_owned_actor_id
    values = _sequence(identities, "owned actor reservation identities")
    for value in values:
        if value is not None:
            _integer(value, "reserved owned actor ID")
    known = tuple(value for value in values if value is not None)
    if known:
        _next_owned_actor_id = max(_next_owned_actor_id, max(known) + 1)


def allocate_owned_actor_id():
    """Fresh actual construction only; validation/capture never calls this."""
    global _next_owned_actor_id
    identity = _next_owned_actor_id
    _next_owned_actor_id += 1
    return identity


def _integer(value, label):
    if type(value) is not int or value < 0:
        raise ValueError("native inventory invalid " + label)
    return value


def _text(value, label):
    if type(value) is not str or not value:
        raise ValueError("native inventory invalid " + label)
    return value


def _sequence(value, label):
    if type(value) not in (list, tuple):
        raise ValueError("native inventory requires ordered " + label)
    return tuple(value)


@dataclass(frozen=True)
class OwnedInventoryView:
    known: bool
    ledger: ownership.NativeArtifactLedger | None
    bag_refs: tuple[int | None, ...] | None
    equipped_refs_by_owned_uid: Mapping
    item_def_ids_at_occurrences: Mapping

    def __post_init__(self):
        object.__setattr__(
            self,
            "equipped_refs_by_owned_uid",
            MappingProxyType(dict(self.equipped_refs_by_owned_uid)),
        )
        object.__setattr__(
            self,
            "item_def_ids_at_occurrences",
            MappingProxyType(dict(self.item_def_ids_at_occurrences)),
        )


def _catalog(player):
    value = getattr(player.data, "native_artifacts", None)
    if value is not None and type(value) is not NativeArtifactCatalog:
        raise ValueError("native inventory catalog must be typed")
    return value


def _units(player):
    if not isinstance(player.board, Mapping):
        raise ValueError("native inventory board must be a mapping")
    return (
        *player.board.values(),
        *(v for v in _sequence(player.bench, "bench") if v is not None),
        *_sequence(getattr(player, "offgrid_champions", ()), "off-grid champions"),
    )


def _scan(catalog, bag, bag_refs, units):
    """Validate parallel occurrence facts independently of ledger claims."""
    units = _sequence(units, "owned units")
    if len({id(v) for v in units}) != len(units):
        raise ValueError("native inventory duplicate actual owned unit")
    seen, definitions, locations, equipped, logical_ids = set(), {}, {}, {}, set()
    known = True

    def refs(items, raw_refs, location, holder):
        nonlocal known
        items = _sequence(items, "items")
        if raw_refs is None:
            known = False
            parsed = (None,) * len(items)
        else:
            parsed = _sequence(raw_refs, "parallel references")
            if len(parsed) != len(items):
                raise ValueError("native inventory parallel reference length differs")
        actual = []
        for item, uid in zip(items, parsed, strict=True):
            if type(item) is not ItemDef:
                raise ValueError("native inventory requires typed ItemDefs")
            profile = item.native_artifact
            if uid is not None:
                _integer(uid, "physical UID")
            if profile is None:
                if uid is not None:
                    raise ValueError(
                        "native inventory ordinary item carries artifact UID"
                    )
                continue
            if (
                catalog is None
                or type(profile) is not NativeArtifactProfile
                or item.id != profile.id
                or item.id not in catalog.profiles
                or profile.source_contract_fingerprint
                != catalog.source_contract_fingerprint
            ):
                raise ValueError("native inventory source profile binding differs")
            if uid is None:
                known = False
                continue
            if uid in seen:
                raise ValueError("native inventory duplicate physical occurrence")
            seen.add(uid)
            definitions[uid] = item.id
            locations[uid] = (location, holder)
            actual.append(uid)
            if location == "equipped" and holder is None:
                known = False
        return parsed, tuple(actual)

    parsed_bag, bag_uids = refs(bag, bag_refs, "bag", None)
    for unit in units:
        holder = getattr(unit, "native_owned_actor_id", None)
        if holder is not None:
            _integer(holder, "logical holder UID")
            if holder in logical_ids:
                raise ValueError("native inventory duplicate logical holder")
            logical_ids.add(holder)
        _, actual = refs(
            unit.items, getattr(unit, "native_artifact_refs", None), "equipped", holder
        )
        if holder is not None:
            equipped[holder] = actual
    if catalog is None:
        known = True  # Missing legacy parallel fields carry no native history.
    return (
        known,
        None if bag_refs is None else parsed_bag,
        bag_uids,
        equipped,
        definitions,
        locations,
    )


def validate_owned_inventory(player):
    """Readonly current topology; explicit unknown never becomes a fresh ledger."""
    owner = _integer(player.player_id, "owner UID")
    catalog = _catalog(player)
    ledger = getattr(player, "native_artifact_ledger", None)
    if ledger is not None:
        if catalog is None or type(ledger) is not ownership.NativeArtifactLedger:
            raise ValueError("native inventory ledger/source binding differs")
        ownership.parse_artifact_ledger(
            ownership.dump_artifact_ledger(ledger), catalog, owner
        )
    known, raw_bag, bag, equipped, definitions, locations = _scan(
        catalog,
        player.item_bag,
        getattr(player, "native_artifact_bag_refs", None),
        _units(player),
    )
    if catalog is None:
        return OwnedInventoryView(True, None, raw_bag, equipped, definitions)
    known = known and ledger is not None and ledger.known
    if ledger is not None:
        for uid, identity in definitions.items():
            item = ledger.instances.get(uid)
            if item is None or item.location == "retired" or item.item_id != identity:
                raise ValueError(
                    "native inventory occurrence contradicts ledger identity"
                )
            location, holder = locations[uid]
            if item.location != location or (
                holder is not None and holder != item.holder_uid
            ):
                raise ValueError(
                    "native inventory occurrence contradicts ledger location"
                )
        known = known and all(
            v.known for v in ledger.instances.values() if v.location != "retired"
        )
    if known:
        ownership.validate_occurrences(
            ledger,
            bag_refs=bag,
            equipped_refs_by_owned_uid=equipped,
            item_def_ids_at_occurrences=definitions,
        )
    return OwnedInventoryView(bool(known), ledger, raw_bag, equipped, definitions)


def project_owned_inventory(
    player,
    final_bag,
    bag_refs,
    final_units,
    *,
    operation_uid,
    allowed_retire_uids=frozenset(),
    final_board=None,
    replacement_grants=(),
    new_bag_grants=(),
):
    """Prepare immutable ownership transitions and newly granted occurrences."""
    current = validate_owned_inventory(player)
    if not current.known or current.ledger is None:
        raise UnknownInventoryContext("native inventory owned history unavailable")
    ledger = current.ledger
    operation_uid = _text(operation_uid, "operation UID")
    if operation_uid in ledger.operations:
        raise ValueError("native inventory repeated operation receipt")
    if type(allowed_retire_uids) is not frozenset:
        raise ValueError("native inventory retirement permission must be frozenset")
    for uid in allowed_retire_uids:
        _integer(uid, "retirement UID")
    if replacement_grants:
        donors = {old_uid for old_uid, _, _ in replacement_grants}
        if len(donors) != len(replacement_grants) or donors != allowed_retire_uids:
            raise ValueError("native inventory replacement donors differ from retirements")
        for old_uid, new_uid, item_id in replacement_grants:
            donor = ledger.instances.get(old_uid)
            if donor is None or donor.location != "equipped" or item_id == donor.item_id:
                raise ValueError("native inventory replacement requires an equipped donor and a different item")
            ledger = ownership.mint_instance(
                ledger, _catalog(player), item_id=item_id, instance_uid=new_uid,
                grant_receipt_uid=f"reforge:{operation_uid}:{old_uid}", location="bag",
            )
    for uid, item_id, receipt in new_bag_grants:
        ledger = ownership.mint_instance(
            ledger, _catalog(player), item_id=item_id, instance_uid=uid,
            grant_receipt_uid=receipt, location="bag",
        )
    known, _, _, _, definitions, locations = _scan(
        _catalog(player), final_bag, bag_refs, final_units
    )
    if not known:
        raise UnknownInventoryContext(
            "native inventory projected references unavailable"
        )
    if any(locations.get(new_uid) != ("bag", None) for _, new_uid, _ in replacement_grants):
        raise ValueError("native inventory replacement must enter the bag")
    if any(locations.get(uid) != ("bag", None) for uid, _, _ in new_bag_grants):
        raise ValueError("native inventory new grant must enter the bag")
    live = {
        uid: item
        for uid, item in ledger.instances.items()
        if item.location != "retired"
    }
    if (
        set(definitions) - set(live)
        or set(live) - set(definitions) != allowed_retire_uids
    ):
        raise ValueError("native inventory final live UID set differs")
    if any(live[uid].item_id != identity for uid, identity in definitions.items()):
        raise ValueError("native inventory projected ItemDef substitution")
    # Every complete graph/permission check precedes local history replacements.
    instances = dict(ledger.instances)
    for uid, item in live.items():
        location, holder = locations.get(uid, ("retired", None))
        if (location, holder) != (item.location, item.holder_uid):
            instances[uid] = replace(
                item,
                location=location,
                holder_uid=holder,
                generation=item.generation + 1,
            )
    result = replace(
        ledger, instances=instances, operations=ledger.operations | {operation_uid}
    )
    ownership.validate_occurrences(
        result,
        bag_refs=tuple(uid for uid, where in locations.items() if where[0] == "bag"),
        equipped_refs_by_owned_uid={
            holder: tuple(
                uid for uid, where in locations.items() if where == ("equipped", holder)
            )
            for location, holder in locations.values()
            if location == "equipped"
        },
        item_def_ids_at_occurrences=definitions,
    )
    from engine.native_hull import project_ledger

    return project_ledger(player, result, board=final_board, units=final_units)


def key_bench_claims(player):
    """Return real key claims, empty source-absent claims, or explicit unknown."""
    state = getattr(player, "native_armory_state", None)
    rules = getattr(player.data, "native_armories", None)
    if rules is None:
        if state is not None:
            raise ValueError("native inventory source-absent armory history")
        return MappingProxyType({})
    if type(rules) is not armory.NativeArmoryRules:
        raise ValueError("native inventory armory rules must be typed")
    if state is None:
        return None
    if type(state) is not armory.NativeArmoryState:
        raise ValueError("native inventory armory history must be typed")
    armory.parse_armory_state(
        armory.dump_armory_state(state), rules, owner_army_uid=player.player_id
    )
    bench = _sequence(player.bench, "bench")
    claims = {}
    for key in state.keys.values():
        if key.location == "bench":
            if (
                key.slot >= len(bench)
                or bench[key.slot] is not None
                or key.slot in claims
            ):
                raise ValueError(
                    "native inventory key bench claim collides/outside actual bench"
                )
            claims[key.slot] = key
    return MappingProxyType(claims) if state.known else None


@dataclass(frozen=True)
class ItemHolderPolicy:
    native_item_data: str
    item_slots_taken: int
    stack_limit: int
    blocked_item_ids: tuple[str, ...] = ()

    def __post_init__(self):
        _text(self.native_item_data, "native ItemData")
        slots = _integer(self.item_slots_taken, "item slots")
        instant = (self.native_item_data.startswith(("/Item_Shared/Item/Consumable_", "/Item_Shared/Item/LuckyItemChest/"))
                   or self.native_item_data.endswith("/DA_Reforger"))
        if (slots == 0 and not instant) or _integer(self.stack_limit, "stack limit") == 0:
            raise ValueError("native inventory slot/stack policy must be positive")
        if (
            type(self.blocked_item_ids) is not tuple
            or any(type(x) is not str or not x for x in self.blocked_item_ids)
            or len(set(self.blocked_item_ids)) != len(self.blocked_item_ids)
        ):
            raise ValueError(
                "native inventory blocked item policy must be unique tuple"
            )
        for identity in self.blocked_item_ids:
            _text(identity, "blocked ItemDef")


def _policies(items, policies):
    if not isinstance(policies, Mapping):
        raise UnknownInventoryContext(
            "native inventory explicit source policies unavailable"
        )
    result = []
    groups = {}
    for item in _sequence(items, "holder items"):
        if type(item) is not ItemDef:
            raise ValueError("native inventory holder requires typed ItemDefs")
        policy = policies.get(item.id)
        if type(policy) is not ItemHolderPolicy:
            raise UnknownInventoryContext(
                "native inventory source policy missing: " + item.id
            )
        prior = groups.setdefault(policy.native_item_data, policy)
        if prior != policy:
            raise ValueError(
                "native inventory contradictory policies for same native ItemData"
            )
        result.append((item.id, policy))
    return result


def item_holder_usage(items, policies):
    rows = _policies(items, policies)
    counts = Counter(policy.native_item_data for _, policy in rows)
    groups = {p.native_item_data: p for _, p in rows}
    return sum(
        ((count + p.stack_limit - 1) // p.stack_limit) * p.item_slots_taken
        for identity, count in counts.items()
        for p in (groups[identity],)
    )


def validate_item_holder(items, policies, *, capacity, enforce_blocked=False):
    _integer(capacity, "holder capacity")
    if type(enforce_blocked) is not bool:
        raise ValueError("native inventory blocked-policy mode must be boolean")
    rows = _policies(items, policies)
    used = item_holder_usage(items, policies)
    if used > capacity:
        raise ValueError("native inventory holder capacity exceeded")
    if enforce_blocked:
        counts = Counter(identity for identity, _ in rows)
        for identity, policy in rows:
            if any(
                counts[blocked] > (blocked == identity)
                for blocked in policy.blocked_item_ids
            ):
                raise ValueError("native inventory authored blocked item relation")
    return used


def parse_item_holder_policies(rows):
    """Parse explicit source policies; omitted ordinary fields have no defaults."""
    if not isinstance(rows, Mapping):
        raise ValueError("native inventory policy table must be a mapping")
    result = {}
    fields = {
        "native_package",
        "item_slots_taken",
        "stack_limit",
        "blocked_item_ids",
        "serialized_presence",
    }
    presence_fields = {"ItemSlotsTaken", "StackLimit", "BlockedItems"}
    for identity, row in rows.items():
        _text(identity, "policy item ID")
        if not isinstance(row, Mapping) or set(row) != fields:
            raise ValueError("native inventory explicit policy fields differ")
        presence = row["serialized_presence"]
        if (
            not isinstance(presence, Mapping)
            or set(presence) != presence_fields
            or any(type(value) is not bool for value in presence.values())
        ):
            raise ValueError("native inventory source presence fields differ")
        blocked = _sequence(row["blocked_item_ids"], "blocked item IDs")
        result[identity] = ItemHolderPolicy(
            row["native_package"], row["item_slots_taken"], row["stack_limit"], blocked
        )
    if any(
        blocked not in result
        for policy in result.values()
        for blocked in policy.blocked_item_ids
    ):
        raise ValueError("native inventory blocked policy target missing")
    return MappingProxyType(result)


@dataclass(frozen=True)
class NativeInventoryHistory:
    ledger: ownership.NativeArtifactLedger | None
    bag_refs: tuple | None
    armory_state: armory.NativeArmoryState | None
    ornn_states: tuple | None
    planning_context: NativeArtifactSourceContext | None

    def player_fields(self):
        return dict(
            native_artifact_ledger=self.ledger,
            native_artifact_bag_refs=self.bag_refs,
            native_armory_state=self.armory_state,
            native_ornn_states=None
            if self.ornn_states is None
            else dict(self.ornn_states),
            native_artifact_planning_context=self.planning_context,
        )

    def primitive_fields(self):
        from engine.set18_ornn import dump_ornn_state

        return dict(
            native_artifact_ledger=None
            if self.ledger is None
            else ownership.dump_artifact_ledger(self.ledger),
            native_artifact_bag_refs=self.bag_refs,
            native_armory_state=None
            if self.armory_state is None
            else armory.dump_armory_state(self.armory_state),
            native_ornn_states=None
            if self.ornn_states is None
            else tuple(dump_ornn_state(state) for _, state in self.ornn_states),
            native_artifact_planning_context=None
            if self.planning_context is None
            else asdict(self.planning_context),
        )


def validate_armory_outcome_bindings(ledger, state):
    """Known outcome physical IDs retain exact item/owner/delivery-receipt identity."""
    if state is None or ledger is None:
        return
    for record in state.selection_outcomes:
        for ordinal, uid in enumerate(record.instance_uids):
            instance = ledger.instances.get(uid)
            if instance is None and not ledger.known:
                continue
            if (
                instance is None
                or instance.item_id != record.item_id
                or instance.owner_army_uid != record.owner_army_uid
                or instance.grant_receipt_uid
                != armory.selection_delivery_receipt(record.operation_uid, ordinal)
            ):
                raise ValueError(
                    "native armory outcome contradicts physical delivery ledger"
                )


def preflight_inventory_history(player, *, primitive=False):
    """Normalize and validate a complete readonly value view before allocation.

    ``player`` may be a SimpleNamespace made from observed/snapshot definitions.
    No live Unit/Player construction or fresh-state initialization occurs here.
    """
    from engine.set18_ornn import OwnedOrnnState, dump_ornn_state, parse_ornn_state

    if type(primitive) is not bool:
        raise ValueError("native inventory primitive mode must be boolean")
    owner = _integer(player.player_id, "owner UID")
    catalog = _catalog(player)
    names = (
        "native_artifact_ledger",
        "native_artifact_bag_refs",
        "native_armory_state",
        "native_ornn_states",
        "native_artifact_planning_context",
    )
    fields = {name: getattr(player, name, None) for name in names}
    if catalog is None and any(value is not None for value in fields.values()):
        raise ValueError("native inventory source-absent transport history")
    ledger = fields["native_artifact_ledger"]
    if ledger is not None:
        if not primitive:
            if type(ledger) is not ownership.NativeArtifactLedger:
                raise ValueError("native inventory transported ledger must be typed")
            ledger = ownership.dump_artifact_ledger(ledger)
        ledger = ownership.parse_artifact_ledger(ledger, catalog, owner)
        from engine.native_hull import validate_ledger_facts

        validate_ledger_facts(catalog, ledger)
    keys = fields["native_armory_state"]
    if keys is not None:
        if not primitive:
            if type(keys) is not armory.NativeArmoryState:
                raise ValueError("native inventory transported armory must be typed")
            keys = armory.dump_armory_state(keys)
        rules = getattr(player.data, "native_armories", None)
        if rules is None:
            raise ValueError("native inventory armory source unavailable")
        keys = armory.parse_armory_state(keys, rules, owner_army_uid=owner)
    raw_states = fields["native_ornn_states"]
    states = None
    if raw_states is not None:
        if getattr(player.data, "native_ornn", None) is None:
            raise ValueError("native inventory Ornn source unavailable")
        if primitive:
            entries = _sequence(raw_states, "serialized Ornn states")
        else:
            if not isinstance(raw_states, Mapping):
                raise ValueError("native inventory typed Ornn states must be a mapping")
            entries = []
            for identity, state in raw_states.items():
                _integer(identity, "Ornn owned actor ID")
                if type(state) is not OwnedOrnnState:
                    raise ValueError("native inventory Ornn history must be typed")
                if state.original_owned_uid != identity:
                    raise ValueError("native inventory Ornn logical identity differs")
                entries.append(dump_ornn_state(state))
        parsed = {}
        for raw in entries:
            state = parse_ornn_state(raw, owner_army_uid=owner)
            if state.original_owned_uid in parsed:
                raise ValueError("native inventory duplicate Ornn logical identity")
            parsed[state.original_owned_uid] = state
        states = tuple(sorted(parsed.items()))
    context = fields["native_artifact_planning_context"]
    if context is not None:
        if not primitive:
            if type(context) is not NativeArtifactSourceContext:
                raise ValueError("native inventory planning context must be typed")
            context = asdict(context)
        if not isinstance(context, Mapping) or set(context) != set(
            NativeArtifactSourceContext.__dataclass_fields__
        ):
            raise ValueError("native inventory exact planning context fields required")
        try:
            context = NativeArtifactSourceContext(**context)
        except OverflowError as error:
            raise ValueError(
                "native inventory numeric context unrepresentable"
            ) from error
        if context.army_uid not in (None, owner):
            raise ValueError("native inventory context foreign owner")
        if context.army_gold is not None and context.army_gold != player.gold:
            raise ValueError("native inventory context contradicts owned gold")
        if (
            keys is not None
            and keys.known
            and context.world_time is not None
            and context.world_time != keys.planning_clock
        ):
            raise ValueError(
                "native inventory context contradicts owned planning clock"
            )
    validate_armory_outcome_bindings(ledger, keys)
    refs = fields["native_artifact_bag_refs"]
    if refs is not None:
        refs = _sequence(refs, "bag physical references")
    view_player = SimpleNamespace(
        data=player.data,
        player_id=owner,
        item_bag=player.item_bag,
        native_artifact_ledger=ledger,
        native_artifact_bag_refs=refs,
        native_armory_state=keys,
        board=player.board,
        bench=player.bench,
        offgrid_champions=getattr(player, "offgrid_champions", ()),
    )
    validate_owned_inventory(view_player)
    key_bench_claims(view_player)
    if catalog is not None:
        from engine.items import validate_item_loadout

        rules = getattr(player.data, "native_armories", None)
        if rules is None:
            raise ValueError("native inventory complete source policies unavailable")
        policies = parse_item_holder_policies(rules.raw.get("inventory_item_policies"))
        validate_item_holder(
            player.item_bag,
            policies,
            capacity=rules.native_defaults["item_holder_capacity"],
        )
        for unit in _units(view_player):
            validate_item_loadout(
                unit.items,
                player.data.config.max_items_per_unit,
                item_grants=getattr(unit, "item_grants", ()),
                temporary_item_grants=getattr(unit, "temporary_item_grants", ()),
                native_item_policies=policies,
            )
    return NativeInventoryHistory(ledger, refs, keys, states, context)


def capture_inventory_history(player):
    """Capture only at stable simulator-owned transaction boundaries."""
    from engine.native_context import current_owner_context

    for name in (
        "_native_inventory_inflight",
        "_native_artifact_inflight",
        "_native_armory_inflight",
    ):
        if getattr(player, name, None) is not None:
            raise ValueError("native inventory transport operation in flight")
    fields = {
        name: getattr(player, name, None)
        for name in (
            "native_artifact_ledger",
            "native_artifact_bag_refs",
            "native_armory_state",
            "native_ornn_states",
        )
    }
    context = (
        current_owner_context(player)
        if _catalog(player) is not None
        else getattr(player, "native_artifact_planning_context", None)
    )
    view = SimpleNamespace(
        data=player.data,
        player_id=player.player_id,
        gold=player.gold,
        item_bag=player.item_bag,
        board=player.board,
        bench=player.bench,
        offgrid_champions=getattr(player, "offgrid_champions", ()),
        native_artifact_planning_context=context,
        **fields,
    )
    return preflight_inventory_history(view)


def inventory_owned_actor_ids(player, history, teemo_state=None):
    """Collect already validated current/historical logical IDs, never combat IDs."""
    if type(history) is not NativeInventoryHistory:
        raise ValueError("native inventory reservation requires preflighted history")
    values = [getattr(unit, "native_owned_actor_id", None) for unit in _units(player)]
    if history.ledger is not None:
        values.extend(item.holder_uid for item in history.ledger.instances.values())
    if history.ornn_states is not None:
        values.extend(identity for identity, _ in history.ornn_states)
    if history.armory_state is not None:
        values.extend(history.armory_state.used_key_uids)
        values.extend(
            key.source_uid
            for key in (
                *history.armory_state.keys.values(),
                *history.armory_state.orbs.values(),
            )
        )
    if teemo_state is not None:
        from engine.teemo_forage import NativeTeemoForageState

        if type(teemo_state) is not NativeTeemoForageState:
            raise ValueError(
                "native inventory reservation requires typed forage history"
            )
        values.extend(row[0] for row in teemo_state.parent_color_counts)
        values.extend(actor.owned_source_id for actor in teemo_state.collectibles)
    for value in values:
        if value is not None:
            _integer(value, "imported historical owned actor ID")
    return tuple(sorted({value for value in values if value is not None}))


def inventory_physical_item_ids(history):
    if type(history) is not NativeInventoryHistory:
        raise ValueError(
            "native inventory physical reservation requires preflighted history"
        )
    values = set() if history.ledger is None else set(history.ledger.instances)
    if history.armory_state is not None:
        values.update(
            uid
            for record in history.armory_state.selection_outcomes
            for uid in record.instance_uids
        )
    for uid in values:
        _integer(uid, "historical physical item ID")
    return tuple(sorted(values))


def validate_inventory_history_cohort(entries):
    """Known identity domains are process-wide across participating armies."""
    actors, physical = {}, {}
    for entry in _sequence(entries, "transport history cohort"):
        if type(entry) is not tuple or len(entry) != 3:
            raise ValueError("native inventory cohort entry differs")
        player, history, teemo = entry
        actor_ids = inventory_owned_actor_ids(player, history, teemo)
        physical_ids = inventory_physical_item_ids(history)
        owner = _integer(player.player_id, "cohort owner UID")
        for identity in actor_ids:
            if identity in actors:
                raise ValueError(
                    "native inventory ambiguous cross-seat logical actor ID"
                )
            actors[identity] = owner
        for identity in physical_ids:
            if identity in physical:
                raise ValueError(
                    "native inventory ambiguous cross-seat physical item UID"
                )
            physical[identity] = owner
    return True

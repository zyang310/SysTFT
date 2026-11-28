"""Physical artifact ownership and authenticated, immutable combat settlement.

Data identities never substitute for physical item identities. This module has
no Player, pool, inventory mutation or RNG access. Doc99 entry161.70.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType

from engine.native_artifacts import (
    NativeArtifactCatalog,
    NativeArtifactSourceContext,
    _integer,
    _keys,
    _text,
    freeze_json,
    thaw_json,
)

LOCATIONS = frozenset(("bag", "equipped", "retired"))


def _uid(value, name):
    return _integer(value, name, minimum=0)


def _bool(value, name):
    if type(value) is not bool:
        raise ValueError(f"native artifact {name} must be bool")
    return value


@dataclass(frozen=True)
class ArtifactInstance:
    instance_uid: int
    item_id: str
    owner_army_uid: int
    location: str
    holder_uid: int | None
    generation: int
    known: bool
    history: Mapping
    grant_receipt_uid: str

    def __post_init__(self):
        for name in ("instance_uid", "owner_army_uid", "generation"):
            _uid(getattr(self, name), name)
        _text(self.item_id, "item_id")
        _text(self.grant_receipt_uid, "grant_receipt_uid")
        _bool(self.known, "known")
        if self.location not in LOCATIONS:
            raise ValueError("native artifact location differs")
        if self.location == "equipped":
            _uid(self.holder_uid, "holder_uid")
        elif self.holder_uid is not None:
            raise ValueError("native artifact non-equipped holder differs")
        if not isinstance(self.history, Mapping):
            raise ValueError("native artifact history differs")
        object.__setattr__(self, "history", freeze_json(self.history))


@dataclass(frozen=True)
class NativeArtifactLedger:
    owner_army_uid: int
    known: bool
    instances: Mapping[int, ArtifactInstance]
    operations: frozenset[str] = frozenset()
    settlements: frozenset[str] = frozenset()

    def __post_init__(self):
        _uid(self.owner_army_uid, "owner_army_uid")
        _bool(self.known, "known")
        if not isinstance(self.instances, Mapping) or any(
            type(k) is not int
            or not isinstance(v, ArtifactInstance)
            or k != v.instance_uid
            or v.owner_army_uid != self.owner_army_uid
            for k, v in self.instances.items()
        ):
            raise ValueError("native artifact instance ownership differs")
        for name in ("operations", "settlements"):
            value = getattr(self, name)
            if not isinstance(value, frozenset) or any(
                type(x) is not str or not x for x in value
            ):
                raise ValueError("native artifact receipt set differs")
        grants = [x.grant_receipt_uid for x in self.instances.values()]
        if len(grants) != len(set(grants)):
            raise ValueError("native artifact repeated grant receipt")
        object.__setattr__(self, "instances", MappingProxyType(dict(self.instances)))


def empty_ledger(owner_army_uid, known=True):
    return NativeArtifactLedger(owner_army_uid, known, {})


def _owned(ledger, instance_uid, owner_army_uid, expected_generation):
    if not isinstance(ledger, NativeArtifactLedger) or not ledger.known:
        raise ValueError("native artifact ownership is unknown")
    if type(owner_army_uid) is not int or owner_army_uid != ledger.owner_army_uid:
        raise ValueError("native artifact foreign army")
    _uid(instance_uid, "instance_uid")
    _uid(expected_generation, "expected_generation")
    item = ledger.instances.get(instance_uid)
    if item is None or not item.known or item.location == "retired":
        raise ValueError("native artifact live original instance missing")
    if item.generation != expected_generation:
        raise ValueError("native artifact stale generation")
    return item


def mint_instance(
    ledger,
    catalog,
    *,
    item_id,
    instance_uid,
    grant_receipt_uid,
    location,
    holder_uid=None,
):
    if not isinstance(ledger, NativeArtifactLedger) or not ledger.known:
        raise ValueError("native artifact ownership is unknown")
    if (
        not isinstance(catalog, NativeArtifactCatalog)
        or item_id not in catalog.profiles
    ):
        raise ValueError("native artifact data profile missing")
    if instance_uid in ledger.instances or any(
        x.grant_receipt_uid == grant_receipt_uid for x in ledger.instances.values()
    ):
        raise ValueError("native artifact repeated physical grant")
    if location == "retired":
        raise ValueError("native artifact fresh grant is retired")
    from engine.native_artifacts import fresh_program_state, thaw_json

    history = dict(catalog.constructor_defaults["item_attributes"])
    programs = fresh_program_state(catalog.profiles[item_id])
    if programs:
        history["program_state"] = thaw_json(programs)
    item = ArtifactInstance(
        instance_uid,
        item_id,
        ledger.owner_army_uid,
        location,
        holder_uid,
        0,
        True,
        history,
        grant_receipt_uid,
    )
    return replace(ledger, instances={**ledger.instances, instance_uid: item})


def move_instance(
    ledger,
    *,
    instance_uid,
    owner_army_uid,
    expected_generation,
    location,
    holder_uid,
    operation_uid,
):
    item = _owned(ledger, instance_uid, owner_army_uid, expected_generation)
    _text(operation_uid, "operation_uid")
    if operation_uid in ledger.operations:
        raise ValueError("native artifact repeated movement receipt")
    if location == "retired":
        raise ValueError("native artifact movement cannot retire")
    moved = replace(
        item, location=location, holder_uid=holder_uid, generation=item.generation + 1
    )
    return replace(
        ledger,
        instances={**ledger.instances, instance_uid: moved},
        operations=ledger.operations | {operation_uid},
    )


def retire_instance(
    ledger, *, instance_uid, owner_army_uid, expected_generation, reason, operation_uid
):
    item = _owned(ledger, instance_uid, owner_army_uid, expected_generation)
    _text(reason, "retirement reason")
    _text(operation_uid, "operation_uid")
    if operation_uid in ledger.operations:
        raise ValueError("native artifact repeated retirement receipt")
    # Retain the donor tombstone/history; no implicit merge into a survivor.
    retired = replace(
        item, location="retired", holder_uid=None, generation=item.generation + 1
    )
    return replace(
        ledger,
        instances={**ledger.instances, instance_uid: retired},
        operations=ledger.operations | {operation_uid},
    )


def validate_occurrences(
    ledger, *, bag_refs, equipped_refs_by_owned_uid, item_def_ids_at_occurrences
):
    """Validate a bijection of live original UIDs and real inventory occurrences.

    item_def_ids_at_occurrences is a mapping of physical UID to the actual
    ItemDef.id found at its one inventory occurrence, independent of the ledger.
    """
    if not isinstance(ledger, NativeArtifactLedger) or not ledger.known:
        raise ValueError("native artifact occurrence ownership unknown")
    if not isinstance(bag_refs, (list, tuple)) or not isinstance(
        equipped_refs_by_owned_uid, Mapping
    ):
        raise ValueError("native artifact occurrence shape differs")
    seen = {}
    for uid in bag_refs:
        _uid(uid, "bag instance_uid")
        if uid in seen:
            raise ValueError("native artifact duplicate occurrence")
        seen[uid] = ("bag", None)
    for holder, refs in equipped_refs_by_owned_uid.items():
        _uid(holder, "holder_uid")
        if not isinstance(refs, (list, tuple)):
            raise ValueError("native artifact equipped references differ")
        for uid in refs:
            _uid(uid, "equipped instance_uid")
            if uid in seen:
                raise ValueError("native artifact duplicate occurrence")
            seen[uid] = ("equipped", holder)
    live = {k: v for k, v in ledger.instances.items() if v.location != "retired"}
    if (
        set(seen) != set(live)
        or not isinstance(item_def_ids_at_occurrences, Mapping)
        or set(item_def_ids_at_occurrences) != set(live)
    ):
        raise ValueError("native artifact occurrence inventory is not a bijection")
    for uid, item in live.items():
        if (
            seen[uid] != (item.location, item.holder_uid)
            or item_def_ids_at_occurrences[uid] != item.item_id
        ):
            raise ValueError("native artifact occurrence identity/location differs")
    return True


@dataclass(frozen=True)
class ArtifactCombatView:
    instance: ArtifactInstance
    combat_epoch: int
    source_context: NativeArtifactSourceContext
    economic_authority: bool

    def __post_init__(self):
        if (
            not isinstance(self.instance, ArtifactInstance)
            or self.instance.location != "equipped"
        ):
            raise ValueError("native artifact combat instance differs")
        _uid(self.combat_epoch, "combat_epoch")
        if not isinstance(self.source_context, NativeArtifactSourceContext):
            raise ValueError("native artifact combat source context differs")
        if (
            self.source_context.combat_epoch != self.combat_epoch
            or self.source_context.army_uid != self.instance.owner_army_uid
        ):
            raise ValueError("native artifact combat context authority differs")
        _bool(self.economic_authority, "economic_authority")


def combat_views(
    ledger,
    *,
    equipment_refs_by_owned_uid,
    combat_epoch,
    source_context,
    economic_authority,
):
    if not isinstance(ledger, NativeArtifactLedger) or not ledger.known:
        raise ValueError("native artifact combat ownership unknown")
    refs = [uid for values in equipment_refs_by_owned_uid.values() for uid in values]
    if len(refs) != len(set(refs)):
        raise ValueError("native artifact duplicate combat occurrence")
    expected = {uid for uid, x in ledger.instances.items() if x.location == "equipped"}
    if set(refs) != expected:
        raise ValueError("native artifact combat occurrence set differs")
    result = []
    for holder, values in equipment_refs_by_owned_uid.items():
        for uid in values:
            item = ledger.instances[uid]
            if item.holder_uid != holder:
                raise ValueError("native artifact combat holder differs")
            result.append(
                ArtifactCombatView(
                    item, combat_epoch, source_context, economic_authority
                )
            )
    return tuple(result)


@dataclass(frozen=True)
class ArtifactReceipt:
    receipt_uid: str
    instance_uid: int
    owner_army_uid: int
    holder_uid: int
    generation: int
    combat_epoch: int
    economic_authority: bool
    gold_delta: int = 0
    history_updates: Mapping | None = None

    def __post_init__(self):
        _text(self.receipt_uid, "receipt_uid")
        for name in (
            "instance_uid",
            "owner_army_uid",
            "holder_uid",
            "generation",
            "combat_epoch",
        ):
            _uid(getattr(self, name), name)
        _bool(self.economic_authority, "economic_authority")
        _integer(self.gold_delta, "gold_delta", minimum=0)
        if self.history_updates is not None and not isinstance(
            self.history_updates, Mapping
        ):
            raise ValueError("native artifact receipt history differs")
        object.__setattr__(
            self, "history_updates", freeze_json(self.history_updates or {})
        )


@dataclass(frozen=True)
class ArtifactSettlement:
    ledger: NativeArtifactLedger
    gold_delta: int
    applied_receipt_uids: tuple[str, ...]


def apply_item_settlement(
    ledger,
    *,
    original_instance_uid,
    combat_epoch,
    expected_generation,
    authorized_receipts,
):
    item = _owned(
        ledger, original_instance_uid, ledger.owner_army_uid, expected_generation
    )
    _uid(combat_epoch, "combat_epoch")
    receipts = tuple(authorized_receipts)
    history = thaw_json(item.history)
    gold = 0
    seen = set()
    # Validate the complete batch before returning any change or economic delta.
    for receipt in receipts:
        if not isinstance(receipt, ArtifactReceipt) or not receipt.economic_authority:
            raise ValueError("native artifact settlement lacks economic authority")
        if (
            receipt.instance_uid,
            receipt.owner_army_uid,
            receipt.holder_uid,
            receipt.generation,
            receipt.combat_epoch,
        ) != (
            item.instance_uid,
            item.owner_army_uid,
            item.holder_uid,
            item.generation,
            combat_epoch,
        ):
            raise ValueError("native artifact foreign/stale settlement")
        if receipt.receipt_uid in ledger.settlements or receipt.receipt_uid in seen:
            raise ValueError("native artifact repeated settlement receipt")
        seen.add(receipt.receipt_uid)
        gold += receipt.gold_delta
        history.update(thaw_json(receipt.history_updates))
    updated = replace(item, history=history)
    return ArtifactSettlement(
        replace(
            ledger,
            instances={**ledger.instances, item.instance_uid: updated},
            settlements=ledger.settlements | seen,
        ),
        gold,
        tuple(x.receipt_uid for x in receipts),
    )


def dump_artifact_ledger(ledger):
    if not isinstance(ledger, NativeArtifactLedger):
        raise ValueError("native artifact ledger type differs")
    return {
        "schema_version": 1,
        "owner_army_uid": ledger.owner_army_uid,
        "known": ledger.known,
        "instances": [
            {
                name: thaw_json(getattr(item, name))
                for name in ArtifactInstance.__dataclass_fields__
            }
            for _, item in sorted(ledger.instances.items())
        ],
        "operations": sorted(ledger.operations),
        "settlements": sorted(ledger.settlements),
    }


def parse_artifact_ledger(raw, catalog=None, owner_army_uid=None):
    _keys(
        raw,
        (
            "schema_version",
            "owner_army_uid",
            "known",
            "instances",
            "operations",
            "settlements",
        ),
        "ledger",
    )
    if type(raw["schema_version"]) is not int or raw["schema_version"] != 1:
        raise ValueError("native artifact ledger schema differs")
    if owner_army_uid is not None and (
        type(owner_army_uid) is not int or raw["owner_army_uid"] != owner_army_uid
    ):
        raise ValueError("native artifact ledger foreign owner")
    if type(raw["instances"]) is not list:
        raise ValueError("native artifact ledger instances differ")
    instances = {}
    for value in raw["instances"]:
        _keys(value, ArtifactInstance.__dataclass_fields__, "instance")
        item = ArtifactInstance(**value)
        if item.instance_uid in instances:
            raise ValueError("native artifact duplicate ledger instance")
        if catalog is not None and (
            not isinstance(catalog, NativeArtifactCatalog)
            or item.item_id not in catalog.profiles
        ):
            raise ValueError("native artifact ledger unknown item profile")
        instances[item.instance_uid] = item
    for name in ("operations", "settlements"):
        value = raw[name]
        if (
            type(value) is not list
            or any(type(x) is not str or not x for x in value)
            or len(value) != len(set(value))
        ):
            raise ValueError("native artifact duplicate/malformed ledger receipt")
    return NativeArtifactLedger(
        raw["owner_army_uid"],
        raw["known"],
        instances,
        frozenset(raw["operations"]),
        frozenset(raw["settlements"]),
    )

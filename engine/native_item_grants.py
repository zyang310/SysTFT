"""Explicit physical ArmyItemHolder grants; no NativeDefault routing inference."""

from dataclasses import dataclass

from engine.native_artifact_ownership import mint_instance, retire_instance
from engine.native_inventory import (
    UnknownInventoryContext,
    validate_item_holder,
    validate_owned_inventory,
)

_next_physical_item_id = 1


def reserve_physical_item_ids(identities):
    global _next_physical_item_id
    if type(identities) not in (tuple, list) or any(
        type(uid) is not int or uid < 0 for uid in identities
    ):
        raise ValueError("physical item reservations require strict ordered identities")
    if identities:
        _next_physical_item_id = max(_next_physical_item_id, max(identities) + 1)


def propose_physical_item_ids(ledger, count):
    """Describe a possible fresh allocation without consuming physical IDs."""
    start = max(_next_physical_item_id, max(ledger.instances, default=0) + 1)
    return tuple(range(start, start + count))


def _preflight(player, item_id, receipt):
    if player.data.native_artifacts is None or player.data.native_armories is None:
        raise ValueError("physical artifact grant source catalog is absent")
    if type(receipt) is not str or not receipt:
        raise ValueError("physical artifact grant requires actual receipt identity")
    item = player.data.items.get(item_id)
    if item is None or item.native_artifact is None:
        raise ValueError("physical artifact grant requires actual artifact ItemDef")
    current = validate_owned_inventory(player)
    if not current.known:
        raise UnknownInventoryContext(
            "physical artifact grant requires observed inventory"
        )
    if any(
        instance.grant_receipt_uid == receipt
        for instance in current.ledger.instances.values()
    ):
        raise ValueError("physical artifact grant repeated receipt")
    if "failed-source-grant:" + receipt in current.ledger.operations:
        raise ValueError("physical artifact grant retirement receipt already exists")
    defaults = player.data.native_artifacts.constructor_defaults.get("item_attributes")
    if defaults is None or set(defaults) != {"Stack", "Stack2"}:
        raise UnknownInventoryContext(
            "physical artifact fresh constructor attributes unavailable"
        )
    return current, item, defaults


def can_grant_to_bag(player, item_id):
    """A capacity query consumes neither physical identity nor grant receipt."""
    if player.data.native_artifacts is None:
        raise ValueError("physical artifact grant source catalog is absent")
    item = player.data.items.get(item_id)
    if item is None or item.native_artifact is None:
        raise ValueError("physical artifact grant requires actual artifact ItemDef")
    current = validate_owned_inventory(player)
    if not current.known:
        raise UnknownInventoryContext(
            "physical artifact grant requires observed inventory"
        )
    capacity = player.data.native_armories.native_defaults["item_holder_capacity"]
    from engine.native_inventory import item_holder_usage

    # All missing/contradictory source policies still raise; only capacity is False.
    return (
        item_holder_usage(
            (*player.item_bag, item), player.registry.native_item_policies
        )
        <= capacity
    )


def preflight_grant_to_bag(player, item_id, *, grant_receipt_uid, destroy_on_failure):
    """Validate a complete actual delivery attempt without mint or publication."""
    if type(destroy_on_failure) is not bool:
        raise ValueError("physical artifact grant failure policy must be explicit bool")
    _preflight(player, item_id, grant_receipt_uid)
    return can_grant_to_bag(player, item_id)


@dataclass(frozen=True)
class PhysicalArtifactGrantOutcome:
    success: bool
    instance_uid: int | None
    destroyed: bool


def grant_to_bag(player, item_id, *, grant_receipt_uid, destroy_on_failure):
    """Actual source caller delivery; an accepted choice may consume on False."""
    global _next_physical_item_id
    if type(destroy_on_failure) is not bool:
        raise ValueError("physical artifact grant failure policy must be explicit bool")
    current, item, _defaults = _preflight(player, item_id, grant_receipt_uid)
    accepts = can_grant_to_bag(player, item_id)
    if not accepts and not destroy_on_failure:
        return PhysicalArtifactGrantOutcome(False, None, False)
    reserve_physical_item_ids(tuple(current.ledger.instances))
    uid = _next_physical_item_id
    _next_physical_item_id += 1
    ledger = mint_instance(
        current.ledger,
        player.data.native_artifacts,
        item_id=item.id,
        instance_uid=uid,
        grant_receipt_uid=grant_receipt_uid,
        location="bag",
    )
    if not accepts:
        ledger = retire_instance(
            ledger,
            instance_uid=uid,
            owner_army_uid=player.player_id,
            expected_generation=0,
            reason="failed_source_grant_destroy",
            operation_uid="failed-source-grant:" + grant_receipt_uid,
        )
        player.native_artifact_ledger = ledger
        return PhysicalArtifactGrantOutcome(False, uid, True)
    # A parallel graph and immutable ledger were fully validated before publication.
    validate_item_holder(
        (*player.item_bag, item),
        player.registry.native_item_policies,
        capacity=player.data.native_armories.native_defaults["item_holder_capacity"],
    )
    player.native_artifact_ledger = ledger
    player.item_bag.append(item)
    player.native_artifact_bag_refs = (*current.bag_refs, uid)
    return PhysicalArtifactGrantOutcome(True, uid, False)

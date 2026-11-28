"""Source-tagged Reforger choices for owned item transactions."""

import random


def item_tags_by_id(data):
    if data.loot_rules is None:
        return {}
    return {key.rsplit(".", 1)[-1]: tags for key, tags in data.loot_rules.native_item_tags.items()}


def _has_tag(tags, required):
    return any(tag == required or tag.startswith(f"{required}.") for tag in tags)


def _category(tags, supported):
    categories = {tag for tag in supported if _has_tag(tags, tag)}
    if "Item.Equippable.Item.Emblem" in categories:
        categories.discard("Item.Equippable.Item.Craftable")
    spat_or_pan = "Item.Equippable.Item.Component.SpatOrPan"
    if spat_or_pan in tags:
        categories.add(spat_or_pan)
    return frozenset(categories)


def plan_reforge(player, unit, consumable):
    """Return a detached replacement per eligible occurrence without mutating the owner."""
    tags_by_id = item_tags_by_id(player.data)
    if player.native_artifact_ledger is None or not tags_by_id:
        raise ValueError("Reforger requires known item ownership and the native item table")
    excluded_tags = consumable.params["IgnoreTags"]
    categories = consumable.params["CategoryTags"]
    catalog = {}
    for identity, tags in tags_by_id.items():
        if identity in player.data.items and not any(_has_tag(tags, excluded) for excluded in excluded_tags):
            group = _category(tags, categories)
            if group:
                catalog[identity] = group

    excluded_items = {item.id for item in unit.owned_items}
    seed = f"set18-reforge:{player.avatar_seed}:{player.player_id}:{len(player.native_artifact_ledger.operations)}"
    rng = random.Random(seed)
    replacements = {}
    for index in unit.owned_item_indices:
        item = unit.items[index]
        group = catalog.get(item.id)
        if group is None:
            continue
        choices = sorted(identity for identity, item_group in catalog.items()
                         if item_group == group and identity not in excluded_items
                         and (player.data.items[identity].native_artifact is None) == (item.native_artifact is None))
        if not choices:
            raise ValueError(f"Reforger has no eligible alternative for {item.id}")
        replacements[index] = player.registry.get(rng.choice(choices))
    if not replacements:
        raise ValueError("Reforger requires an eligible item")
    return replacements

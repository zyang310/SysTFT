"""Item combination and item stat application (doc 03 sec 2.6).

The combination table is derived from the ``recipe`` field on each item, so
adding or re-balancing items is a data change only. Two components combine
into one completed item and order does not matter (doc 01 sec 5).

Emblems grant their wearer a trait. Which trait comes from the item's
``effect_id`` following the reserved ``emblem_<TraitId>`` convention -- a
naming rule rather than a per-set table in code, so the fetch script can
normalise real emblems into it and the loader validates the trait exists.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

from engine.schema import ItemDef
from engine.stats import StatBonuses

EMBLEM_EFFECT_PREFIX = "emblem_"


class ItemError(ValueError):
    """Raised on an illegal item operation (bad equip, unknown item, ...)."""


GENERATED_ITEM_EFFECT = "item_TFT_Item_ThiefsGloves"


@dataclass(frozen=True)
class GeneratedItemGrant:
    """A temporary bundle anchored to one actual permanent item ordinal."""

    provider_index: int
    child_indices: tuple[int, ...]
    kind: str = "round_random_items"

    def __post_init__(self):
        if not isinstance(self.child_indices, (tuple, list)):
            raise ItemError("generated child indices must be a sequence")
        object.__setattr__(self, "child_indices", tuple(self.child_indices))


def generated_item_policy(item: ItemDef) -> tuple[int, int] | None:
    """Only authored complete parameters activate strict generated ownership."""
    keys = ("ReservedItemSlots", "RandomItemCount")
    present = [key in item.params for key in keys]
    if not any(present):
        return None
    if not all(present) or item.effect_id != GENERATED_ITEM_EFFECT:
        raise ItemError(
            "generated item policy requires both authored fields and a registered provider"
        )
    values = []
    for key in keys:
        value = item.params[key]
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value <= 0
            or int(value) != value
        ):
            raise ItemError(f"{key} must be a positive authored integer")
        values.append(int(value))
    reserved, count = values
    if count + 1 > reserved:
        raise ItemError("generated pair exceeds provider reservation")
    return reserved, count


def generated_item_eligible(item: ItemDef) -> bool:
    """Retained round cohort; generated capacity items are never admitted."""
    return (
        not item.is_component
        and item.category == "advanced"
        and not item.params.get("MaxArmySizeIncrease")
    )


def validate_item_loadout(
    items: Sequence[ItemDef],
    max_items_per_unit: int,
    *,
    item_grants=(),
    temporary_item_grants=(),
    native_item_policies=None,
) -> None:
    """Validate the complete flat view and explicit permanent/temporary graph."""
    items, grants = tuple(items), tuple(item_grants)
    if any(item.params.get("InstantUse") for item in items):
        raise ItemError("instant-use consumables cannot remain equipped")
    if native_item_policies is None and len(items) > max_items_per_unit:
        raise ItemError(
            f"a unit may hold at most {max_items_per_unit} items, got {len(items)}"
        )
    temporary_children = set()
    for grant in temporary_item_grants:
        from engine.wisp_ownership import TemporaryItemGrant

        if (
            type(grant) is not TemporaryItemGrant
            or type(grant.child_indices) is not tuple
            or type(grant.copy_ordinals) is not tuple
            or len(grant.child_indices) != len(grant.copy_ordinals)
            or not grant.child_indices
        ):
            raise ItemError("invalid temporary item ownership graph")
        for index, ordinal in zip(
            grant.child_indices, grant.copy_ordinals, strict=True
        ):
            if (
                type(index) is not int
                or type(ordinal) is not int
                or ordinal < 0
                or not 0 <= index < len(items)
                or index in temporary_children
                or not items[index].is_component
            ):
                raise ItemError("invalid temporary item child")
            temporary_children.add(index)
    policies = tuple(generated_item_policy(item) for item in items)
    providers, children = set(), set()
    for grant in grants:
        if (
            not isinstance(grant, GeneratedItemGrant)
            or grant.kind != "round_random_items"
        ):
            raise ItemError("unknown generated item grant")
        p = grant.provider_index
        if (
            isinstance(p, bool)
            or not isinstance(p, int)
            or not 0 <= p < len(items)
            or p in providers
        ):
            raise ItemError("invalid or duplicate generated provider index")
        policy = policies[p]
        if policy is None or len(grant.child_indices) != policy[1]:
            raise ItemError("generated provider lacks an authored child count")
        providers.add(p)
        pairs = items[p].params.get("NativeRoundItemPairs")
        for child in grant.child_indices:
            if (
                isinstance(child, bool)
                or not isinstance(child, int)
                or not 0 <= child < len(items)
                or child in children
                or child == p
            ):
                raise ItemError("invalid or overlapping generated child index")
            if pairs is None and not generated_item_eligible(items[child]):
                raise ItemError("generated child is outside the round item cohort")
            children.add(child)
        if pairs is not None:
            ids = tuple(items[child].id for child in grant.child_indices)
            if not any(ids == tuple(row["Items"]) for row in pairs):
                raise ItemError("generated children do not match an authored item pair")
    if temporary_children & (providers | children):
        raise ItemError("temporary child overlaps generated provider graph")
    if providers & children:
        raise ItemError("a generated child cannot also be a provider")
    slots = sum(
        (policies[i][0] if policies[i] else 1)
        for i in range(len(items))
        if i not in children
    )
    if native_item_policies is None:
        if slots > max_items_per_unit:
            raise ItemError("manual items exceed the provider's reserved item slots")
    else:
        from engine.native_inventory import validate_item_holder

        try:
            validate_item_holder(
                tuple(
                    item for index, item in enumerate(items) if index not in children
                ),
                native_item_policies,
                capacity=max_items_per_unit,
                enforce_blocked=True,
            )
        except ValueError as error:
            raise ItemError(str(error)) from error
    seen = set()
    for i, item in enumerate(items):
        if i in children:
            continue  # Retained with-replacement generation can repeat a unique child.
        if item.unique and item.id in seen:
            raise ItemError(f"{item.display_name} is unique and cannot be stacked")
        seen.add(item.id)


def validate_generated_item_projection(units) -> None:
    """Fixed policies admit only a uniquely canonical generated ownership view."""
    for unit in units:
        grants = unit.item_grants
        if not grants:
            continue
        first = grants[0]
        policy = generated_item_policy(unit.items[0]) if unit.items else None
        if (
            len(grants) != 1
            or policy is None
            or first.provider_index != 0
            or first.child_indices != tuple(range(1, policy[1] + 1))
            or len(unit.items) != policy[1] + 1
        ):
            raise ValueError(
                "noncanonical generated item graph is outside fixed-policy projection"
            )


def emblem_trait_id(item: ItemDef) -> str | None:
    """The trait an emblem grants, or ``None`` if the item is not an emblem."""
    if item.category != "emblem" or item.effect_id is None:
        return None
    if not item.effect_id.startswith(EMBLEM_EFFECT_PREFIX):
        return None
    return item.effect_id[len(EMBLEM_EFFECT_PREFIX) :] or None


def recipe_key(component_a: str, component_b: str) -> tuple[str, str]:
    """Order-independent key for a component pair."""
    return tuple(sorted((component_a, component_b)))  # type: ignore[return-value]


class ItemRegistry:
    """Combination table and equip rules, built from loaded item data."""

    def __init__(self, items: Mapping[str, ItemDef], max_items_per_unit: int) -> None:
        self.items = items
        self.max_items_per_unit = max_items_per_unit
        self.native_item_policies = None
        # Radiant items reuse their base item's recipe, so they are excluded
        # here -- otherwise a pair would map to two different results.
        self._by_recipe: dict[tuple[str, str], str] = {
            recipe_key(*item.recipe): item.id
            for item in items.values()
            if len(item.recipe) == 2 and item.category != "radiant"
        }
        self._radiant_by_base: dict[str, str] = {
            item.radiant_version_of: item.id
            for item in items.values()
            if item.radiant_version_of is not None
        }

    def bind_native_policies(self, rows):
        """Bind one complete immutable source table without modifying item rows."""
        from engine.native_inventory import parse_item_holder_policies

        policies = parse_item_holder_policies(rows)
        if set(policies) != set(self.items):
            raise ItemError("native item policy table must exactly cover registry")
        if (
            self.native_item_policies is not None
            and self.native_item_policies != policies
        ):
            raise ItemError("native item policy table cannot change within a registry")
        self.native_item_policies = policies

    def get(self, item_id: str) -> ItemDef:
        try:
            return self.items[item_id]
        except KeyError:
            raise ItemError(f"unknown item id {item_id!r}") from None

    def combine(self, component_a: str, component_b: str) -> str | None:
        """The item made by combining two components, or ``None`` if no recipe.

        Order-independent. Returns ``None`` rather than raising for an unused
        pair, since "these two do not combine" is a normal answer.
        """
        for component_id in (component_a, component_b):
            component = self.get(component_id)
            if not component.is_component:
                raise ItemError(
                    f"{component_id!r} is not a component and cannot be combined"
                )
        return self._by_recipe.get(recipe_key(component_a, component_b))

    def radiant_version(self, item_id: str) -> str | None:
        """The radiant upgrade of ``item_id``, if the dataset defines one."""
        self.get(item_id)
        return self._radiant_by_base.get(item_id)

    @property
    def components(self) -> tuple[ItemDef, ...]:
        return tuple(i for i in self.items.values() if i.is_component)

    @property
    def combinable_pairs(self) -> int:
        return len(self._by_recipe)

    def validate_loadout(
        self, item_ids: Iterable[str], *, item_grants=(), temporary_item_grants=()
    ) -> None:
        """Share complete final-loadout rules with Unit and owned previews."""
        validate_item_loadout(
            tuple(self.get(item_id) for item_id in item_ids),
            self.max_items_per_unit,
            item_grants=item_grants,
            temporary_item_grants=temporary_item_grants,
            native_item_policies=self.native_item_policies,
        )


def item_bonuses(items: Iterable[ItemDef]) -> StatBonuses:
    """Sum the flat stat grants of a unit's equipped items."""
    bonuses = StatBonuses()
    for item in items:
        bonuses.add_all(item.stats)
    return bonuses


def canonicalize_temporary_items(items, item_grants=(), temporary_item_grants=()):
    """Stable permanent order, canonical temporary suffix, both graphs remapped."""
    from dataclasses import replace

    children = {i for g in temporary_item_grants for i in g.child_indices}
    order = [i for i in range(len(items)) if i not in children] + sorted(children)
    remap = {old: new for new, old in enumerate(order)}
    ordinary = tuple(
        replace(
            g,
            provider_index=remap[g.provider_index],
            child_indices=tuple(remap[i] for i in g.child_indices),
        )
        for g in item_grants
    )
    temporary = tuple(
        replace(g, child_indices=tuple(remap[i] for i in g.child_indices))
        for g in temporary_item_grants
    )
    return tuple(items[i] for i in order), ordinary, temporary

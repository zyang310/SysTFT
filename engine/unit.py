"""``UnitInstance``: a placed or benched champion plus its live combat state.

Derived stats are ``base at star level + item bonuses + trait bonuses +
status-effect modifiers`` (doc 03 sec 2.3). The result is cached and
invalidated by a version counter that every mutation bumps, so the combat loop
can read stats freely each tick without recomputing them per access.

Trait bonuses are passed *in* rather than computed here: they depend on the
whole board, and taking them as an argument keeps ``unit`` free of an import
cycle with ``traits``.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field, replace
from typing import Iterable, Sequence

from engine import economy
from engine.hexgrid import Hex
from engine.items import (
    GeneratedItemGrant,
    ItemError,
    ItemRegistry,
    generated_item_policy,
    item_bonuses,
    validate_item_loadout,
)
from engine.schema import STAR_LEVELS, ChampionDef, ItemDef
from engine.stats import BASE_ABILITY_POWER, DerivedStats, StatBonuses, derive_stats

_unit_ids = itertools.count(1)
_NATIVE_OWNED_ACTOR_UNSET = object()


def _native_artifact_refs(items, refs):
    values = (None,) * len(items) if refs is None else tuple(refs)
    if (
        len(values) != len(items)
        or any(
            value is not None and (type(value) is not int or value < 0)
            for value in values
        )
        or any(
            value is not None and item.native_artifact is None
            for item, value in zip(items, values, strict=True)
        )
    ):
        raise ItemError("invalid parallel physical artifact references")
    known = [value for value in values if value is not None]
    if len(set(known)) != len(known):
        raise ItemError("duplicate physical artifact reference")
    return values


@dataclass
class StatusEffect:
    """A temporary modifier on a unit.

    ``bonuses`` are folded into derived stats while active. ``stun``, ``root``
    and ``disarm`` gate action selection in the combat loop (doc 01 sec 3.1).
    ``remaining`` counts down in seconds; ``None`` means "until combat ends".

    ``cc_immune`` and ``healing_reduction`` are the two non-stat modifiers that
    more than one effect needs, so they live here rather than being re-derived
    by string-matching ``source`` at each site (doc 99 entry 34.1).
    """

    source: str
    remaining: float | None = None
    bonuses: StatBonuses = field(default_factory=StatBonuses)
    stun: bool = False
    root: bool = False
    disarm: bool = False
    cc_immune: bool = False
    healing_reduction: float = 0.0
    mana_gain_bonus: float = 0.0
    # An untargetable unit is skipped by target selection but still occupies
    # its hex and still takes area damage, matching TFT's behaviour for
    # Edge of Night, Rogue's stealth and Party Animal's repair.
    untargetable: bool = False
    # "Precision": ability damage from this unit can critically strike.
    precision: bool = False
    # Fractional Slow; strongest active value multiplies final attack speed.
    # Overlap/cap/immunity policy is a convention (doc 99 entry 161.29).
    attack_speed_slow: float = 0.0
    # Actual equipped copy ordinal, assigned by item dispatch (161.44).
    item_index: int | None = None
    precision_extra: float = 0.0
    sunder_pct: float = 0.0
    shred_pct: float = 0.0
    provider_uid: int | None = None
    bonus_adap_share: float = 0.0
    attack_dodge: float = 0.0
    shield_reduction_pct: float = 0.0
    precision_crit_damage: float = 0.0
    max_mana_reduction: float = 0.0
    # Fraction of baseline hex movement speed; summed across active statuses.
    # This is separate from item stat keys, like attack_speed_slow (161.66).
    movement_speed_pct: float = 0.0
    # An owned resource lock disappears with its exact status contribution.
    mana_lock: bool = False
    # Positive self-owned casting/movement state; incoming CC cleanse cannot remove it.
    action_lock: bool = False
    # Evaluated native attributes retain their operation/channel and exact
    # source-owned status lifetime, separately from legacy flat bonuses.
    native_modifiers: tuple = ()
    # Explicit native effect metadata; None retains unknown legacy provenance.
    native_granted_tags: frozenset[str] | None = None
    native_blocked_ability_tags: frozenset[str] | None = None
    native_item_instance_uid: int | None = None
    character_scale_bonus: float = 0.0
    character_scale_multiplier: float = 1.0

    @property
    def expired(self) -> bool:
        return self.remaining is not None and self.remaining <= 0.0

    def tick(self, dt: float) -> None:
        if self.remaining is not None:
            self.remaining -= dt


@dataclass
class Shield:
    """An absorbing shield. ``damage_type`` ``None`` absorbs everything."""

    amount: float
    remaining: float | None = None
    damage_type: str | None = None
    source: str = ""
    # Optional linear loss of the initial shield, independent of absorption.
    decay_per_second: float = 0.0

    @property
    def expired(self) -> bool:
        return self.amount <= 0.0 or (
            self.remaining is not None and self.remaining <= 0.0
        )


class UnitInstance:
    """One owned champion: its identity, items, and (in combat) its live state."""

    def __init__(
        self,
        champion: ChampionDef,
        star_level: int = 1,
        items: Sequence[ItemDef] = (),
        *,
        team: int = 0,
        position: Hex | None = None,
        registry: ItemRegistry | None = None,
        item_grants: Sequence[GeneratedItemGrant] = (),
        temporary_ownership_known=True,
        temporary_unit_lease=None,
        temporary_item_grants=(),
        native_artifact_refs=None,
        native_owned_actor_id=_NATIVE_OWNED_ACTOR_UNSET,
        owned_fourth_star=False,
    ) -> None:
        if not 1 <= star_level <= STAR_LEVELS:
            raise ValueError(f"star_level must be 1..{STAR_LEVELS}, got {star_level}")
        # An owned four-star is an owned 3-star whose fight base level is 4;
        # how it is acquired is unmodelled (doc 99 entry 161.80, P-owned4).
        if type(owned_fourth_star) is not bool or (owned_fourth_star and star_level != 3):
            raise ValueError("owned_fourth_star must be a bool on an owned 3-star")
        self.owned_fourth_star = owned_fourth_star
        items, item_grants = tuple(items), tuple(item_grants)
        validate_item_loadout(
            items,
            registry.max_items_per_unit if registry else 3,
            item_grants=item_grants,
            temporary_item_grants=temporary_item_grants,
            native_item_policies=registry.native_item_policies if registry else None,
        )
        if registry is not None:
            registry.validate_loadout(
                [i.id for i in items],
                item_grants=item_grants,
                temporary_item_grants=temporary_item_grants,
            )
        physical_refs = _native_artifact_refs(items, native_artifact_refs)
        if (
            native_owned_actor_id is not _NATIVE_OWNED_ACTOR_UNSET
            and native_owned_actor_id is not None
            and (type(native_owned_actor_id) is not int or native_owned_actor_id < 0)
        ):
            raise ValueError(
                "native owned actor identity must be known nonnegative integer or unknown"
            )
        from engine.native_inventory import (
            allocate_owned_actor_id,
            reserve_owned_actor_ids,
        )

        if native_owned_actor_id is _NATIVE_OWNED_ACTOR_UNSET:
            native_owned_actor_id = allocate_owned_actor_id()
        elif native_owned_actor_id is not None:
            reserve_owned_actor_ids((native_owned_actor_id,))
        self.uid: int = next(_unit_ids)
        # Fresh engine actor identity; rich imports may explicitly leave it unknown.
        # Counterfactual reconstruction keeps this key while allocating a new uid.
        self.native_owned_actor_id: int | None = native_owned_actor_id
        self._native_level_state = None
        self.champion = champion
        self.granted_traits: frozenset[str] = frozenset()
        self._star_level = star_level
        from engine.resources import policy_for

        self._resource_policy = policy_for(champion, star_level)
        self._resource_elapsed = 0.0
        self._pending_mana_reave_flat = 0.0
        self._combat_form_health = 0.0
        self._items: list[ItemDef] = list(items)
        self.native_artifact_refs = physical_refs
        self._native_artifact_items = any(
            item.native_artifact is not None for item in items
        )
        self._native_status_modifiers_seen = False
        self.native_artifact_defaults = None
        self.native_artifact_context = None
        self.native_artifact_context_provider = None
        self.native_artifact_item_attribute_provider = None
        self.native_artifact_combat_gold_provider = None
        self.native_artifact_planning_fact_provider = None
        self.native_status_change_observer = None
        self._native_artifact_combat_planning_facts = None
        self._native_artifact_combat = False
        self._native_artifact_combat_context = None
        self._item_grants = item_grants
        self.temporary_ownership_known = temporary_ownership_known
        self.temporary_unit_lease = temporary_unit_lease
        self.temporary_item_grants = tuple(temporary_item_grants)
        self._combat_generation = 0
        self._item_last_proc = {}
        self.team = team
        self.position = position
        self.registry = registry

        # Live combat state (meaningful only once combat starts).
        self.current_hp: float = 0.0
        self.current_mana: float = 0.0
        self.attack_timer: float = 0.0
        self.cast_timer: float = 0.0
        # Simulation time until which this unit cannot gain mana (set on cast).
        self.mana_locked_until: float = 0.0
        self.target_uid: int | None = None
        self.status_effects: list[StatusEffect] = []
        self.shields: list[Shield] = []
        self.alive: bool = True
        self.counters: dict[str, int] = {}
        self.marks: dict[str, dict[int, int]] = {}
        # Set on units created mid-combat (Zed's clone, Shepherd's summons) so
        # the match knows not to return them to the champion pool.
        self.is_summon: bool = False
        self.emerald_choice = False
        self.emerald_partner_uid: int | None = None
        self.alpha_choice: int | None = None
        self.alpha_capacity = 0
        self.alpha_active = False
        self._health_crit_bonus: tuple[float, float] | None = None

        self._version = 0
        self._cached_stats: DerivedStats | None = None
        self._cached_key: int | tuple[int, float] | None = None
        self._trait_bonuses = StatBonuses()
        self._owner_bonuses = StatBonuses()
        self._combat_owner_augment_ids: tuple[str, ...] = ()
        # Owned progress survives combat resets; clones copy values (161.34).
        self._permanent_bonuses = StatBonuses()

    # -- identity ---------------------------------------------------------

    @property
    def star_level(self) -> int:
        return self._star_level

    @property
    def combat_level(self) -> int:
        """Native Level for combat reads; owned star when no provider is attached.

        Temporary providers (Solar, Elder, owned four-star floor) change this,
        never ``star_level`` (doc 99 entry 161.80).
        """
        if self.champion.native_level_profile is None:
            return self._star_level
        from engine.native_levels import native_level

        return native_level(self)

    @star_level.setter
    def star_level(self, value: int) -> None:
        if not 1 <= value <= STAR_LEVELS:
            raise ValueError(f"star_level must be 1..{STAR_LEVELS}, got {value}")
        if getattr(self, "owned_fourth_star", False) and value != 3:
            raise ValueError("an owned four-star keeps owned star 3")
        if (
            getattr(self, "temporary_unit_lease", None) is not None
            and value != self._star_level
        ):
            raise ValueError("temporary champion cannot change star ownership")
        self._star_level = value
        self._invalidate()

    @property
    def items(self) -> tuple[ItemDef, ...]:
        return tuple(self._items)

    @property
    def item_grants(self) -> tuple[GeneratedItemGrant, ...]:
        return self._item_grants

    @property
    def owned_item_indices(self) -> tuple[int, ...]:
        children = {
            i
            for grant in (*self._item_grants, *self.temporary_item_grants)
            for i in grant.child_indices
        }
        return tuple(i for i in range(len(self._items)) if i not in children)

    @property
    def owned_items(self) -> tuple[ItemDef, ...]:
        return tuple(self._items[i] for i in self.owned_item_indices)

    def replace_item_loadout(
        self,
        items,
        *,
        item_grants=(),
        temporary_item_grants=None,
        native_artifact_refs=None,
    ) -> None:
        items, grants = tuple(items), tuple(item_grants)
        if native_artifact_refs is None and any(
            value is not None for value in self.native_artifact_refs
        ):
            if items != tuple(self._items):
                raise ItemError(
                    "physical artifact loadout changes require explicit references"
                )
            native_artifact_refs = self.native_artifact_refs
        physical_refs = _native_artifact_refs(items, native_artifact_refs)
        temporary = (
            self.temporary_item_grants
            if temporary_item_grants is None
            else tuple(temporary_item_grants)
        )
        validate_item_loadout(
            items,
            self.registry.max_items_per_unit if self.registry else 3,
            item_grants=grants,
            temporary_item_grants=temporary,
            native_item_policies=self.registry.native_item_policies
            if self.registry
            else None,
        )
        if self.registry is not None:
            self.registry.validate_loadout(
                [i.id for i in items],
                item_grants=grants,
                temporary_item_grants=temporary,
            )
        self._items = list(items)
        self.native_artifact_refs = physical_refs
        self._native_artifact_items = any(
            item.native_artifact is not None for item in items
        )
        self._item_grants = grants
        self.temporary_item_grants = temporary
        self._invalidate()

    def _without_item_indices(self, removed):
        kept = [i for i in range(len(self._items)) if i not in removed]
        indices = {old: new for new, old in enumerate(kept)}
        grants = tuple(
            GeneratedItemGrant(
                indices[g.provider_index],
                tuple(indices[i] for i in g.child_indices),
                g.kind,
            )
            for g in self._item_grants
            if g.provider_index not in removed
            and not any(i in removed for i in g.child_indices)
        )
        return tuple(self._items[i] for i in kept), grants, indices

    def replace_item_grants(
        self, provider_index, children, *, kind="round_random_items"
    ) -> None:
        if (
            type(provider_index) is not int
            or provider_index not in self.owned_item_indices
        ):
            raise ItemError("generated item provider must be an owned item index")
        policy = generated_item_policy(self._items[provider_index])
        children = tuple(children)
        if policy is None or len(children) != policy[1]:
            raise ItemError("generated child count does not match authored provider")
        removed = {
            i
            for g in self._item_grants
            if g.provider_index == provider_index
            for i in g.child_indices
        }
        items, grants, indices = self._without_item_indices(removed)
        grants = tuple(g for g in grants if g.provider_index != indices[provider_index])
        new = GeneratedItemGrant(
            indices[provider_index],
            tuple(range(len(items), len(items) + len(children))),
            kind,
        )
        self.replace_item_loadout((*items, *children), item_grants=(*grants, new))

    @property
    def name(self) -> str:
        return f"{self.champion.display_name}{'*' * self._star_level}"

    def __repr__(self) -> str:
        return f"<Unit {self.uid} {self.name} team={self.team} at={self.position}>"

    # -- items ------------------------------------------------------------

    def equip(self, item: ItemDef) -> None:
        """Add a manual item without consuming temporary ownership."""
        if self.temporary_unit_lease is not None:
            raise ItemError("temporary champion cannot be manually equipped")
        from engine.items import canonicalize_temporary_items

        items, grants, temporary = canonicalize_temporary_items(
            (*self.items, item), self.item_grants, self.temporary_item_grants
        )
        self.replace_item_loadout(
            items, item_grants=grants, temporary_item_grants=temporary
        )

    def equip_or_combine(self, item: ItemDef) -> ItemDef:
        """Combine only manual components; validate the complete final graph."""
        if self.temporary_unit_lease is not None:
            raise ItemError("temporary champion cannot be manually equipped")
        if item.is_component and self.registry is not None:
            for index in self.owned_item_indices:
                held = self._items[index]
                if not held.is_component:
                    continue
                combined_id = self.registry.combine(held.id, item.id)
                if combined_id is None:
                    continue
                combined = self.registry.get(combined_id)
                items, grants, remap = self._without_item_indices({index})
                from dataclasses import replace

                from engine.items import canonicalize_temporary_items

                temporary = tuple(
                    replace(g, child_indices=tuple(remap[i] for i in g.child_indices))
                    for g in self.temporary_item_grants
                )
                items, grants, temporary = canonicalize_temporary_items(
                    (*items, combined), grants, temporary
                )
                self.replace_item_loadout(
                    items, item_grants=grants, temporary_item_grants=temporary
                )
                return combined
        self.equip(item)
        return item

    def unequip(self, item_id: str) -> ItemDef:
        for index, item in enumerate(self._items):
            if item.id == item_id:
                if index not in self.owned_item_indices:
                    raise ItemError(
                        "generated children cannot be removed independently"
                    )
                removed = {index}
                removed.update(
                    i
                    for g in self._item_grants
                    if g.provider_index == index
                    for i in g.child_indices
                )
                items, grants, remap = self._without_item_indices(removed)
                from dataclasses import replace

                temporary = tuple(
                    replace(g, child_indices=tuple(remap[i] for i in g.child_indices))
                    for g in self.temporary_item_grants
                )
                self.replace_item_loadout(
                    items, item_grants=grants, temporary_item_grants=temporary
                )
                return item
        raise ItemError(f"{self.name} is not holding {item_id!r}")

    # -- derived stats ----------------------------------------------------

    def set_trait_bonuses(self, bonuses: StatBonuses) -> None:
        """Install the board-level trait bonuses this unit receives."""
        self._trait_bonuses = bonuses
        self._invalidate()

    def set_owner_bonuses(self, bonuses: StatBonuses) -> None:
        """Install bonuses that come from the *owning player*, not the board.

        Augments are the case this exists for: they are player-scoped and
        persist across fights, so they cannot ride on ``set_trait_bonuses``,
        which combat overwrites at the start of every fight from the board's
        own trait state.
        """
        self._owner_bonuses = bonuses
        self._invalidate()

    @property
    def permanent_bonuses(self) -> StatBonuses:
        """A defensive value copy of stats earned by this owned unit (161.34)."""
        return StatBonuses(dict(self._permanent_bonuses.values))

    def add_permanent_bonuses(self, bonuses: StatBonuses) -> None:
        """Validate and add earned stats atomically, without retaining aliases."""
        combined = self.permanent_bonuses
        combined.add_all(bonuses.values)
        if any(not math.isfinite(amount) for amount in combined.values.values()):
            raise ValueError("permanent bonuses must be finite")
        self._permanent_bonuses = combined
        self._invalidate()

    def _invalidate(self) -> None:
        """Mark cached stats stale. Every mutation that affects stats calls this."""
        self._version += 1

    def set_native_artifact_context(self, context, *, provider=None):
        """Bind supplied scalar facts; absent context remains explicitly unknown."""
        from engine.native_artifacts import NativeArtifactSourceContext

        if context is not None and type(context) is not NativeArtifactSourceContext:
            raise ValueError("native artifact context must be typed or unknown")
        if provider is not None and not callable(provider):
            raise ValueError("native artifact context provider must be callable")
        self.native_artifact_context = context
        self.native_artifact_context_provider = provider
        self._invalidate()

    def _planning_artifact_context(self):
        provider = self.native_artifact_context_provider
        return provider() if provider is not None else self.native_artifact_context

    def _combat_artifact_context(self):
        context = self._native_artifact_combat_context
        provider = self.native_artifact_combat_gold_provider
        if (
            provider is not None
            and context is not None
            and context.army_gold is not None
        ):
            from dataclasses import replace

            return replace(context, army_gold=provider())
        return context

    def derived_stats(self) -> DerivedStats:
        """Final stats, recomputed only when something relevant changed."""
        key = (
            (self._version, self.current_hp)
            if self._health_crit_bonus is not None
            else self._version
        )
        native_context = None
        native_key = None
        if self._native_artifact_items or self._native_status_modifiers_seen:
            from engine.native_artifact_stats import artifact_stats_cache_key

            native_context = (
                self._combat_artifact_context()
                if self._native_artifact_combat
                else self._planning_artifact_context()
            )
            native_key = artifact_stats_cache_key(
                self, native_context, combat_health_known=self._native_artifact_combat
            )
            if native_key is not None:
                key = (key, native_key)
        if self._cached_key != key or self._cached_stats is None:
            from engine.native_levels import native_level

            profile = self.champion.native_level_profile
            level = native_level(self) if profile is not None else None
            native_stats = dict(native_level_profile=profile, effective_level=level)
            bonuses = item_bonuses(self._items).merged_with(
                self._trait_bonuses,
                self._owner_bonuses,
                self._permanent_bonuses,
                self._status_bonuses(),
            )
            if self._combat_form_health:
                bonuses.add("health", self._combat_form_health)
            if self._health_crit_bonus is not None:
                maximum = derive_stats(
                    self.champion.stats, self._star_level, bonuses, **native_stats
                ).max_health
                fraction = (
                    min(1.0, max(0.0, self.current_hp / maximum))
                    if maximum > 0
                    else 0.0
                )
                low, high = self._health_crit_bonus
                bonuses.add("crit_chance", low + (high - low) * (1.0 - fraction))
            self._cached_stats = derive_stats(
                self.champion.stats,
                self._star_level,
                bonuses,
                **native_stats,
                attack_speed_slow=max(
                    (e.attack_speed_slow for e in self.status_effects), default=0.0
                ),
                movement_speed_bonus=sum(
                    e.movement_speed_pct for e in self.status_effects
                ),
            )
            stats = self._cached_stats
            item_stats = [item.params["NativeItemStats"] for item in self._items if "NativeItemStats" in item.params]
            share = sum(e.bonus_adap_share for e in self.status_effects)
            self._cached_stats = replace(
                stats,
                max_health=stats.max_health * math.prod(row.get("HealthMultiplier", 1) for row in item_stats),
                mana_per_attack=stats.mana_per_attack + sum(row.get("ManaPerAttack", 0) for row in item_stats),
                max_mana=max(
                    1.0,
                    stats.max_mana
                    * (
                        1
                        - max(
                            (e.max_mana_reduction for e in self.status_effects),
                            default=0,
                        )
                    ),
                )
                if any(e.max_mana_reduction for e in self.status_effects)
                else stats.max_mana,
                armor=stats.armor
                * (1 - max((e.sunder_pct for e in self.status_effects), default=0)),
                magic_resist=stats.magic_resist
                * (1 - max((e.shred_pct for e in self.status_effects), default=0)),
                attack_damage=stats.attack_damage
                + max(
                    0,
                    stats.attack_damage
                    - (
                        profile.attack_damage(level)
                        if profile is not None
                        else self.champion.stats.attack_damage_at(self.star_level)
                    ),
                )
                * share,
                ability_power=stats.ability_power
                + max(0, stats.ability_power - BASE_ABILITY_POWER) * share,
            )
            if native_key is not None:
                from engine.native_artifact_stats import apply_artifact_stats

                self._cached_stats = apply_artifact_stats(
                    self,
                    self._cached_stats,
                    native_context,
                    combat_health_known=self._native_artifact_combat,
                )
            if self._resource_policy is not None:
                self._cached_stats = replace(
                    self._cached_stats,
                    max_mana=self._resource_policy.capacity,
                    starting_mana=self._resource_policy.starting,
                    mana_per_attack=0.0,
                    mana_regen=0.0,
                )
            self._cached_key = key
        return self._cached_stats

    def add_combat_health(self, amount):
        """Add native form health once chosen by its ability, without heal hooks."""
        if type(amount) not in (int, float) or not math.isfinite(amount) or amount < 0:
            raise ValueError("invalid combat form health")
        if not self.alive or self.current_hp <= 0:
            return 0.0
        before = self.derived_stats().max_health
        self._combat_form_health += amount
        self._invalidate()
        after = self.derived_stats().max_health
        delta = after - before
        self.current_hp = min(after, max(0.0, self.current_hp + delta))
        return delta

    def set_health_crit_bonus(self, low: float, high: float) -> None:
        """Combat-only additive crit; HP is part of its cache key (161.35)."""
        if not (math.isfinite(low) and math.isfinite(high) and 0 <= low <= high <= 1):
            raise ValueError("invalid health-dependent critical chance")
        self._health_crit_bonus = (low, high)
        self._invalidate()

    def _status_bonuses(self) -> StatBonuses:
        bonuses = StatBonuses()
        for effect in self.status_effects:
            bonuses = bonuses.merged_with(effect.bonuses)
        # Item copies remain distinct; repeated setup cannot invent providers.
        # Native Precision is a baseline regardless of setup order. Otherwise
        # the largest authored extra is the baseline (unverified, 161.44).
        providers = {
            effect.item_index: effect.precision_extra
            for effect in self.status_effects
            if effect.precision and effect.item_index is not None
        }
        if providers:
            native = any(
                effect.precision and effect.item_index is None
                for effect in self.status_effects
            )
            extra = sum(providers.values())
            if not native:
                extra -= max(providers.values())
            if extra:
                bonuses.add("crit_damage", extra)
        if any(effect.precision for effect in self.status_effects):
            bonuses.add(
                "crit_damage",
                sum(effect.precision_crit_damage for effect in self.status_effects),
            )
        return bonuses

    # -- combat state -----------------------------------------------------

    def reset_for_combat(
        self, position: Hex | None = None, team: int | None = None
    ) -> None:
        """Restore full HP/starting mana and clear per-combat state."""
        if position is not None:
            self.position = position
        if team is not None:
            self.team = team
        from engine.resources import policy_for

        self._resource_policy = policy_for(self.champion, self.star_level)
        self._resource_elapsed = 0.0
        self._pending_mana_reave_flat = 0.0
        self._combat_form_health = 0.0
        self.alpha_active = False
        self.emerald_partner_uid = None
        self._health_crit_bonus = None
        self.native_artifact_combat_gold_provider = None
        from engine.native_hull import capture_unit_facts

        self._native_artifact_combat_planning_facts = capture_unit_facts(self)
        self._native_artifact_combat_context = self._planning_artifact_context()
        self._native_artifact_combat = False
        self.status_effects.clear()
        self._native_status_modifiers_seen = False
        self.shields.clear()
        # Per-combat firing guards (Sterak's threshold, the interval items'
        # time buckets). Units persist across rounds, so leaving this set
        # populated made every once-per-combat and every interval item work in
        # the first fight of a game and never again (doc 99 entry 34.8).
        self._effect_once = set()
        self._item_last_proc = {}
        self._native_level_state = None
        self._combat_generation += 1
        self._item_health_base = None
        self.counters = {}
        self.marks = {}
        self._invalidate()
        stats = self.derived_stats()
        self.current_hp = stats.max_health
        self._native_artifact_combat = True
        self.current_mana = stats.starting_mana
        self.attack_timer = 0.0
        self.cast_timer = 0.0
        self.mana_locked_until = 0.0
        self.target_uid = None
        self.alive = True

    @property
    def shield_amount(self) -> float:
        return sum(s.amount for s in self.shields)

    @property
    def health_fraction(self) -> float:
        max_health = self.derived_stats().max_health
        return self.current_hp / max_health if max_health > 0 else 0.0

    @property
    def is_stunned(self) -> bool:
        # `status_effects` is empty for almost every unit on almost every
        # tick, and these predicates are queried millions of times per game
        # from the combat hot loop. The guard skips building a generator
        # frame to iterate nothing (doc 99 entry 95).
        if not self.status_effects:
            return False
        return any(e.stun or e.action_lock for e in self.status_effects)

    @property
    def is_rooted(self) -> bool:
        if not self.status_effects:
            return False
        return any(e.root or e.stun or e.action_lock for e in self.status_effects)

    @property
    def is_disarmed(self) -> bool:
        if not self.status_effects:
            return False
        return any(e.disarm or e.stun or e.action_lock for e in self.status_effects)

    @property
    def is_cc_immune(self) -> bool:
        """True while any status grants crowd-control immunity (Quicksilver)."""
        if not self.status_effects:
            return False
        return any(e.cc_immune for e in self.status_effects)

    @property
    def is_untargetable(self) -> bool:
        if not self.status_effects:
            return False
        return any(e.untargetable for e in self.status_effects)

    @property
    def has_precision(self) -> bool:
        """Whether this unit's *abilities* can critically strike.

        Without it `crit_chance` and `crit_damage` are dead stats on every AP
        carry, and Infinity Edge and Jeweled Gauntlet are pure stat sticks
        (doc 99 entry 36.2).
        """
        if not self.status_effects:
            return False
        return any(e.precision for e in self.status_effects)

    # -- per-combat counters ----------------------------------------------
    #
    # "Every third cast", "every N attacks" and stacking marks are the three
    # bookkeeping shapes that recur across the champion abilities. Keeping them
    # on the unit means each ability reads a counter rather than inventing its
    # own storage, and `reset_for_combat` clears them all in one place.

    def bump_counter(self, key: str, amount: int = 1) -> int:
        """Increment a per-combat counter and return its new value."""
        self.counters[key] = self.counters.get(key, 0) + amount
        return self.counters[key]

    def counter(self, key: str) -> int:
        return self.counters.get(key, 0)

    def add_mark(self, key: str, source_uid: int, amount: int = 1) -> int:
        """Add stacks of a mark placed *by* ``source_uid``, returning the total.

        Marks are keyed by their placer so two Kindreds do not share a stack
        count on the same victim.
        """
        marks = self.marks.setdefault(key, {})
        marks[source_uid] = marks.get(source_uid, 0) + amount
        return marks[source_uid]

    def mark_count(self, key: str, source_uid: int) -> int:
        return self.marks.get(key, {}).get(source_uid, 0)

    def clear_marks(self, key: str, source_uid: int) -> None:
        self.marks.get(key, {}).pop(source_uid, None)

    @property
    def mana_gain_bonus(self) -> float:
        """Extra mana from all sources, as a fraction (Adaptive Helm)."""
        status_bonus = sum(e.mana_gain_bonus for e in self.status_effects)
        item_multiplier = math.prod(item.params.get("NativeItemStats", {}).get("ManaMultiplier", 1)
                                    for item in self._items)
        return status_bonus if item_multiplier == 1 else item_multiplier * (1 + status_bonus) - 1

    @property
    def character_scale(self) -> float:
        return (1.0 + sum(effect.character_scale_bonus for effect in self.status_effects)) * math.prod(
            effect.character_scale_multiplier for effect in self.status_effects
        )

    @property
    def healing_reduction(self) -> float:
        """Strongest active grievous-wounds effect, as a 0..1 fraction.

        TFT does not stack healing reduction additively -- two sources of
        Grievous Wounds do not add to 66%. The strongest applies.
        """
        return min(
            max((e.healing_reduction for e in self.status_effects), default=0.0), 1.0
        )

    def add_status(self, effect: StatusEffect) -> None:
        self.status_effects.append(effect)
        self._native_status_modifiers_seen |= bool(effect.native_modifiers)
        self._invalidate()
        if self.native_status_change_observer is not None:
            self.native_status_change_observer(self)

    def tick_statuses(self, dt: float) -> None:
        """Advance status/shield durations and drop the expired ones."""
        if not self.status_effects and not self.shields:
            return
        changed = False
        for effect in self.status_effects:
            effect.tick(dt)
        if any(e.expired for e in self.status_effects):
            self.status_effects = [e for e in self.status_effects if not e.expired]
            changed = True
        for shield in self.shields:
            if shield.decay_per_second > 0:
                elapsed = (
                    dt
                    if shield.remaining is None
                    else min(dt, max(0.0, shield.remaining))
                )
                shield.amount = max(
                    0.0, shield.amount - shield.decay_per_second * elapsed
                )
            if shield.remaining is not None:
                shield.remaining -= dt
        if any(s.expired for s in self.shields):
            self.shields = [s for s in self.shields if not s.expired]
        if changed:
            self._invalidate()
            if self.native_status_change_observer is not None:
                self.native_status_change_observer(self)

    # -- economy ----------------------------------------------------------

    def sell_value(self) -> int:
        """Gold refunded when sold (doc 01 sec 4)."""
        return economy.sell_value(self.champion.cost, self._star_level)

    @property
    def pool_copies(self) -> int:
        """How many 1-star copies this unit represents (1 / 3 / 9).

        This is what returns to the shared pool when the unit is sold or its
        owner is eliminated.
        """
        return 3 ** (self._star_level - 1)


def make_units(
    champions: Iterable[ChampionDef],
    star_level: int = 1,
    *,
    team: int = 0,
    registry: ItemRegistry | None = None,
) -> list[UnitInstance]:
    """Convenience builder for tests and scripted boards."""
    return [
        UnitInstance(champ, star_level, team=team, registry=registry)
        for champ in champions
    ]

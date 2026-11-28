"""Registry mapping data-file ``effect_id`` values to Python implementations.

The data files are declarative: they say *which* hook implements a behaviour,
never what the behaviour is (doc 02 sec 2). This module is where those hooks
live.

An ``effect_id`` with no registered implementation logs a warning **once** and
no-ops -- it must never crash, so partial ability coverage still runs full
matches (doc 02 sec 2, doc 03 sec 2.4). Note that a trait or item whose
``params``/``stats`` name modelled stats still delivers those stats even when
its ``effect_id`` is unimplemented, because stat application happens in
:mod:`engine.stats`, independently of this registry.

Milestone 2 ships the registry and the miss-tracking; the damage/shield/CC
primitives and the ability implementations arrive with ``combat.py``.
"""

from __future__ import annotations

import logging
from enum import Enum
from typing import Callable, TypeVar

log = logging.getLogger(__name__)


class EffectTrigger(str, Enum):
    """When an effect fires (doc 03 sec 2.6)."""

    ON_CAST = "on_cast"
    ON_ATTACK = "on_attack"
    # Before the ordinary attack's single crit roll. An ability may return
    # combat.AttackPayload to replace its launch damage/impact callback;
    # None keeps the ordinary attack (doc 99 entry 161.24).
    ON_ATTACK_PREPARE = "on_attack_prepare"
    ON_HIT = "on_hit"
    # One resolved critical damage packet, including committed dead sources.
    ON_CRITICAL_HIT = "on_critical_hit"
    ON_DAMAGED = "on_damaged"
    ON_DEATH = "on_death"
    ON_ALLY_DEATH = "on_ally_death"
    # Team-scoped enemy-death notification: traits and registered abilities.
    # Abilities receive the immutable event-entry current-target match (161.57).
    ON_ENEMY_DEATH = "on_enemy_death"
    # After native combat reset and both-board planning snapshots, before
    # ordinary item/trait/ability start grants (doc99 entry161.66).
    ON_PRECOMBAT = "on_precombat"
    ON_COMBAT_START = "on_combat_start"
    PERIODIC = "periodic"
    # Fires on every living enemy of a unit that just cast, with the mana it
    # spent in ``ctx.amount``. Ionic Spark is the case this exists for.
    ON_ENEMY_CAST = "on_enemy_cast"
    # The Set 18 emblem passives (doc 99 entry 161.14). ON_TAKEDOWN fires on
    # the killer, with the dead unit as ``ctx.target``. ON_ALLY_CAST fires on
    # every living ally of a caster, the caster as ``ctx.target``; an item's
    # ON_CAST fires on the caster itself. Both carry the mana spent in
    # ``ctx.amount``. ON_HEALED fires on the healed unit with the health
    # actually restored.
    ON_TAKEDOWN = "on_takedown"
    ON_ALLY_CAST = "on_ally_cast"
    ON_HEALED = "on_healed"
    # A DAMAGE_MODIFIER implementation *returns* a
    # multiplier applied to the damage being dealt (``None`` or 0 meaning "no
    # opinion"). It fires from the attacker's side inside ``deal_damage``, which
    # is the only point where the victim is known and the number is not yet
    # final -- conditional amps like Giant Slayer's "vs Tanks" cannot be
    # expressed as a stat, because the condition depends on who is being hit.
    DAMAGE_MODIFIER = "damage_modifier"
    INCOMING_DAMAGE_REDUCTION = "incoming_damage_reduction"
    PHYSICAL_ARMOR_IGNORE = "physical_armor_ignore"
    ON_HEALTH_CHANGED = "on_health_changed"
    PHYSICAL_POST_APPLY = "physical_post_apply"


# effect_id -> every (trigger, implementation) registered for it.
#
# One effect_id may have several hooks on different triggers, because real
# items routinely combine them: Sunfire Cape grants max health at combat start
# *and* burns on an interval, and an item carries exactly one effect_id to
# express both. Keying only by effect_id -- as this module originally did --
# forced such items into a single trigger and silently dropped the other half
# (doc 99 entry 34.7).
EFFECT_HOOKS: dict[str, list[tuple[EffectTrigger, Callable]]] = {}

# Memo for `hooks_for`, invalidated by `register`. Keyed by (effect_id,
# trigger); the value is the shared list callers iterate.
_HOOK_CACHE: dict[tuple[str, "EffectTrigger"], list[Callable]] = {}

# effect_id -> primary implementation / trigger. Ordinary ability casts read
# through these, so ON_CAST takes precedence over passives registered earlier.
# Non-cast-only effects retain their first hook for lookup/missing-id checks.
EFFECTS: dict[str, Callable] = {}
EFFECT_TRIGGERS: dict[str, EffectTrigger] = {}

# Optional parameter checks run before a cast commits resources. They are not
# behavior hooks and confer no implemented/dispatch coverage (161.66).
_PARAMETER_VALIDATORS: dict[str, Callable] = {}
_NATIVE_CAST_NAMESPACES: dict[str, str] = {}

# Optional source admission checks preserve legacy direct-cast/resource
# semantics unless a new effect explicitly opts in (161.66).
_CAST_ADMISSIONS: dict[str, Callable] = {}

# effect_ids already reported as missing, so the warning fires once per id
# rather than once per tick.
_reported_missing: set[str] = set()

F = TypeVar("F", bound=Callable)


def register_cast_admission(effect_id: str) -> Callable[[F], F]:
    """Attach a pure source predicate without registering behavior coverage."""
    if not isinstance(effect_id, str) or not effect_id:
        raise ValueError("cast admission requires a nonempty effect ID")

    def decorator(fn: F) -> F:
        if effect_id in _CAST_ADMISSIONS:
            raise ValueError(f"effect_id {effect_id!r} already has cast admission")
        _CAST_ADMISSIONS[effect_id] = fn
        return fn

    return decorator


def cast_source_admitted(effect_id: str | None, sim, source) -> bool:
    """Apply opted-in admission; legacy effects keep their direct-cast path."""
    predicate = _CAST_ADMISSIONS.get(effect_id)
    return predicate is None or predicate(sim, source)


def register_validator(effect_id: str) -> Callable[[F], F]:
    """Attach one pure precommit parameter check to an existing effect ID."""
    if not isinstance(effect_id, str) or not effect_id:
        raise ValueError("parameter validator requires a nonempty effect ID")

    def decorator(fn: F) -> F:
        if effect_id in _PARAMETER_VALIDATORS:
            raise ValueError(f"effect_id {effect_id!r} already has a parameter validator")
        _PARAMETER_VALIDATORS[effect_id] = fn
        return fn

    return decorator


def validate_parameters(effect_id: str | None, params, star_level: int) -> None:
    """Validate supported effect data without granting behavior registration."""
    validator = _PARAMETER_VALIDATORS.get(effect_id)
    if validator is not None:
        validator(params, star_level)


def consume_native_cast(ctx):
    """Effects may earn native-cast rewards only from a one-use fight witness."""
    return ctx.sim.take_native_cast(ctx.source, ctx.native_cast_token)


def register(
    effect_id: str, trigger: EffectTrigger = EffectTrigger.ON_CAST, *, secondary: bool = False
) -> Callable[[F], F]:
    """Register an implementation for ``effect_id`` on ``trigger``.

    Registering the same effect_id twice on *different* triggers is how a
    multi-part item is expressed. Registering it twice on the *same* trigger is
    a mistake -- almost certainly a copy-paste -- and raises.
    """

    if type(secondary) is not bool or (secondary and trigger is EffectTrigger.ON_CAST):
        raise ValueError("secondary registration requires a non-cast hook")

    def decorator(fn: F) -> F:
        hooks = EFFECT_HOOKS.setdefault(effect_id, [])
        if any(existing is trigger for existing, _ in hooks):
            raise ValueError(
                f"effect_id {effect_id!r} already has a {trigger.value} hook"
            )
        hooks.append((trigger, fn))
        # A multi-part ability may register its passive first. Ordinary casts
        # use resolve(), whereas triggered passives/items use hooks_for(); the
        # primary must therefore be the active (doc 99 entry 161.19).
        if not secondary and (effect_id not in EFFECTS or trigger is EffectTrigger.ON_CAST):
            EFFECTS[effect_id] = fn
            EFFECT_TRIGGERS[effect_id] = trigger
        _HOOK_CACHE.clear()
        return fn

    return decorator


def hooks_for(effect_id: str | None, trigger: EffectTrigger) -> list[Callable]:
    """Every implementation registered for ``effect_id`` on ``trigger``.

    Memoised. This is called ~1.5M times per benchmark game, almost always to
    discover that an item has no hook for the trigger being fired, and it used
    to rebuild a filtered list on every one of those calls (doc 99 entry 95).

    The returned list is **shared, not a copy** -- callers iterate it and must
    not mutate it. :func:`register` clears the cache, so a hook registered at
    runtime (which tests do) is still picked up.
    """
    if effect_id is None:
        return []
    key = (effect_id, trigger)
    cached = _HOOK_CACHE.get(key)
    if cached is None:
        cached = [fn for hook_trigger, fn in EFFECT_HOOKS.get(effect_id, ())
                  if hook_trigger is trigger]
        _HOOK_CACHE[key] = cached
    return cached


# Emblems are implemented, just not here: ``engine.items.emblem_trait_id``
# reads the trait out of the effect_id and ``engine.traits`` grants it, all
# before combat starts. Without this they would warn as unimplemented every
# session and pad the "missing effects" count with 16 false entries.
EMBLEM_EFFECT_PREFIX = "emblem_"


def is_emblem_effect(effect_id: str | None) -> bool:
    return effect_id is not None and effect_id.startswith(EMBLEM_EFFECT_PREFIX)


def resolve(effect_id: str | None) -> Callable | None:
    """Look up an effect, warning once if it is not implemented yet.

    Returns ``None`` for both "no effect declared" and "declared but not
    implemented"; callers simply skip.
    """
    if effect_id is None or is_emblem_effect(effect_id):
        return None
    fn = EFFECTS.get(effect_id)
    if fn is None and effect_id not in _reported_missing:
        _reported_missing.add(effect_id)
        log.warning(
            "effect_id %r has no implementation -- skipping it. Stats granted "
            "by the same entry still apply; only its special behaviour is "
            "missing.",
            effect_id,
        )
    return fn


def register_native_cast(effect_id: str, namespace: str) -> Callable[[F], F]:
    """Add an opted-in primary without promoting the legacy effect (161.69)."""
    if (not isinstance(effect_id, str) or not effect_id
            or not isinstance(namespace, str) or not namespace):
        raise ValueError("native primary requires an effect ID and namespace")

    def decorator(fn: F) -> F:
        if (effect_id in _NATIVE_CAST_NAMESPACES
                or hooks_for(effect_id, EffectTrigger.ON_CAST)):
            raise ValueError("native primary already has a cast registration")
        _NATIVE_CAST_NAMESPACES[effect_id] = namespace
        EFFECT_HOOKS.setdefault(effect_id, []).append((EffectTrigger.ON_CAST, fn))
        _HOOK_CACHE.clear()
        return fn

    return decorator


def resolve_cast(effect_id, params):
    namespace = _NATIVE_CAST_NAMESPACES.get(effect_id)
    if namespace is not None and namespace in params:
        hooks = hooks_for(effect_id, EffectTrigger.ON_CAST)
        if hooks:
            return hooks[0]
    return resolve(effect_id)


def is_implemented(effect_id: str | None, *, params=None) -> bool:
    namespace = _NATIVE_CAST_NAMESPACES.get(effect_id)
    if namespace is not None and params is not None and namespace in params:
        return bool(hooks_for(effect_id, EffectTrigger.ON_CAST))
    return effect_id is not None and (
        effect_id in EFFECTS or is_emblem_effect(effect_id)
    )


def missing_effect_ids(declared: set[str]) -> set[str]:
    """Which of ``declared`` have no implementation -- for coverage reporting."""
    return {e for e in declared if e and not is_implemented(e)}


def reset_missing_warnings() -> None:
    """Clear the warn-once memo. For tests."""
    _reported_missing.clear()


@register("no_effect")
def _no_effect(*_args, **_kwargs) -> None:
    """Explicit no-op, for data entries that intentionally do nothing.

    Lets a component like Spatula declare "no behaviour" without tripping the
    unimplemented-effect warning.
    """
    return None


# =========================================================================
# Ability effects
#
# Every implementation below is generic: all magnitudes come from the data
# file's ``params``, so these hooks are reusable across champions and no
# per-champion numbers live in code (doc 03 module responsibilities).
# Damage/shield/heal/CC all go through the simulator's primitives, which keeps
# mitigation logic in exactly one place (doc 01 sec 3.3, doc 03 sec 2.4).
# =========================================================================


def _ability_damage(ctx, key: str = "damage", ratio_key: str = "ap_ratio") -> float:
    """Flat ability damage scaled by the caster's AP, per the data's ratio."""
    base = ctx.number(key)
    ratio = ctx.number(ratio_key, 1.0)
    return base * (1.0 + (ctx.source.derived_stats().ability_power_multiplier - 1.0) * ratio)


@register("single_target_magic_damage")
def single_target_magic_damage(ctx) -> None:
    from engine.combat import DamageType

    if ctx.target is None:
        return
    ctx.sim.deal_damage(
        ctx.source,
        ctx.target,
        _ability_damage(ctx),
        DamageType.MAGIC,
        source_label="ability",
    )


@register("single_target_physical_damage")
def single_target_physical_damage(ctx) -> None:
    from engine.combat import DamageType

    if ctx.target is None:
        return
    damage = ctx.source.derived_stats().attack_damage * ctx.number("ad_ratio", 1.0)
    ctx.sim.deal_damage(
        ctx.source, ctx.target, damage, DamageType.PHYSICAL, source_label="ability"
    )


@register("single_target_physical_damage_heal")
def single_target_physical_damage_heal(ctx) -> None:
    from engine.combat import DamageType

    if ctx.target is None:
        return
    damage = ctx.source.derived_stats().attack_damage * ctx.number("ad_ratio", 1.0)
    dealt = ctx.sim.deal_damage(
        ctx.source, ctx.target, damage, DamageType.PHYSICAL, source_label="ability"
    )
    ctx.sim.heal(ctx.source, dealt * ctx.number("heal_ratio"), source_label="ability")


@register("single_target_magic_damage_stun")
def single_target_magic_damage_stun(ctx) -> None:
    from engine.combat import DamageType

    if ctx.target is None:
        return
    ctx.sim.deal_damage(
        ctx.source,
        ctx.target,
        _ability_damage(ctx),
        DamageType.MAGIC,
        source_label="ability",
    )
    duration = ctx.number("stun_duration")
    if duration > 0 and ctx.target.alive:
        ctx.sim.apply_stun(ctx.target, duration, source_label="ability")


@register("splash_magic_damage")
def splash_magic_damage(ctx) -> None:
    """Damage the target and every enemy within ``splash_radius`` hexes."""
    from engine.combat import DamageType

    if ctx.target is None:
        return
    damage = _ability_damage(ctx)
    radius = int(ctx.number("splash_radius", 1))
    hit = ctx.sim.units_within(ctx.target.position, radius, team=ctx.target.team)
    for enemy in hit:
        ctx.sim.deal_damage(
            ctx.source, enemy, damage, DamageType.MAGIC, source_label="ability_splash"
        )


@register("line_magic_damage")
def line_magic_damage(ctx) -> None:
    """Damage every enemy on the line from the caster through its target."""
    from engine.combat import DamageType
    from engine.hexgrid import line

    if ctx.target is None:
        return
    damage = _ability_damage(ctx)
    struck = set(line(ctx.source.position, ctx.target.position))
    for enemy in ctx.sim.enemies_of(ctx.source):
        if enemy.position in struck:
            ctx.sim.deal_damage(
                ctx.source, enemy, damage, DamageType.MAGIC, source_label="ability_line"
            )


def _spread_targets(ctx, count: int) -> list:
    """The primary target plus the nearest other enemies, up to ``count``.

    Ordered by distance from the primary target, with uid as a tie-break so
    the choice stays deterministic (doc 03 sec 2.4).
    """
    from engine.hexgrid import distance

    if ctx.target is None:
        return []
    if count <= 1:
        return [ctx.target]
    others = [
        e for e in ctx.sim.enemies_of(ctx.source) if e.uid != ctx.target.uid
    ]
    others.sort(key=lambda u: (distance(ctx.target.position, u.position), u.uid))
    return [ctx.target, *others[: count - 1]]


def _multi_hit(ctx, per_hit: float, damage_type, label: str) -> None:
    """Apply ``hits`` damage instances spread over ``targets`` enemies.

    Many real abilities fire a volley -- "@NumRockets@ rockets, each dealing
    X" -- and modelling that as a single hit understates a carry's output by
    the volley size. ``hits`` and ``targets`` both default to 1, so an ability
    that declares neither behaves exactly like the single-target effects.
    """
    hits = max(1, int(ctx.number("hits", 1)))
    target_count = max(1, int(ctx.number("targets", 1)))
    if per_hit <= 0:
        return
    victims = _spread_targets(ctx, target_count)
    if not victims:
        return
    for index in range(hits):
        victim = victims[index % len(victims)]
        if not victim.alive:
            # Re-pick among the living so a volley is not wasted on a corpse.
            remaining = [v for v in victims if v.alive]
            if not remaining:
                return
            victim = remaining[index % len(remaining)]
        ctx.sim.deal_damage(ctx.source, victim, per_hit, damage_type, source_label=label)


@register("flat_physical_damage")
def flat_physical_damage(ctx) -> None:
    """Physical damage given as a flat number rather than a share of AD.

    Riot uses both forms: ``ADDamage`` is a percentage of the caster's attack
    damage, while a plain ``Damage`` on a physical ability is an absolute
    value. Supports ``hits``/``targets`` like the volley effects.
    """
    from engine.combat import DamageType

    _multi_hit(ctx, _ability_damage(ctx), DamageType.PHYSICAL, "ability_volley")


@register("multi_hit_magic_damage")
def multi_hit_magic_damage(ctx) -> None:
    """Flat magic damage per hit, ``hits`` times over ``targets`` enemies."""
    from engine.combat import DamageType

    _multi_hit(ctx, _ability_damage(ctx), DamageType.MAGIC, "ability_volley")


@register("multi_hit_physical_damage")
def multi_hit_physical_damage(ctx) -> None:
    """AD-scaled damage per hit, ``hits`` times over ``targets`` enemies."""
    from engine.combat import DamageType

    per_hit = ctx.source.derived_stats().attack_damage * ctx.number("ad_ratio", 1.0)
    _multi_hit(ctx, per_hit, DamageType.PHYSICAL, "ability_volley")


@register("shield_self")
def shield_self(ctx) -> None:
    ctx.sim.apply_shield(
        ctx.source,
        ctx.number("shield"),
        ctx.number("duration") or None,
        source_label="ability",
    )


@register("shield_lowest_health_ally")
def shield_lowest_health_ally(ctx) -> None:
    allies = ctx.sim.allies_of(ctx.source)
    if not allies:
        return
    # uid tie-break keeps the choice deterministic.
    weakest = min(allies, key=lambda u: (u.health_fraction, u.uid))
    ctx.sim.apply_shield(
        weakest,
        ctx.number("shield"),
        ctx.number("duration") or None,
        source_label="ability",
    )


@register("jinx_get_excited")
def jinx_get_excited(ctx) -> None:
    """Damage plus a temporary attack-speed buff on the caster."""
    from engine.combat import DamageType
    from engine.unit import StatusEffect

    if ctx.target is not None:
        ctx.sim.deal_damage(
            ctx.source,
            ctx.target,
            _ability_damage(ctx),
            DamageType.MAGIC,
            source_label="ability",
        )
    bonus = ctx.number("attack_speed_bonus")
    if bonus > 0:
        from engine.stats import StatBonuses

        ctx.sim.apply_status(
            ctx.source,
            StatusEffect(
                "jinx_get_excited",
                remaining=ctx.number("duration") or None,
                bonuses=StatBonuses({"attack_speed_pct": bonus}),
            ),
        )


# =========================================================================
# Item effects
#
# An effect reads ``ctx.number(key)``, where ``ctx.params`` is the item's
# ``stats`` overlaid with its ``params`` (``ItemDef.effect_values``). Riot's
# raw variable names are used verbatim.
#
# **A key that the item does not carry silently reads as 0.0**, which is how
# Spear of Shojin shipped granting no mana at all: it read ``"mana"``, a key
# from the hand-authored starter fixture that the real dataset does not have
# (doc 99 entry 36.1). ``tests/test_item_effects.py`` now extracts every literal
# key each effect reads and asserts the item actually declares it.
#
# Direct item damage is not ability damage: Precision must not make its
# retaliation, zaps or emblem riders crit. Those calls explicitly opt out
# with ``can_crit=False``; ability damage above retains the default.
# =========================================================================


@register("spear_of_shojin_bonus_mana_on_attack", EffectTrigger.ON_ATTACK)
def spear_of_shojin_bonus_mana_on_attack(ctx) -> None:
    """Bonus mana per attack, on top of the role-based base (doc 01 sec 3.2).

    ``FlatManaRestore`` is Riot's name for it; ``mana`` is the starter
    fixture's. Both are read so the fixture-driven tests keep working against
    the same implementation as the real data.
    """
    mana = ctx.number("FlatManaRestore") or ctx.number("mana")
    ctx.sim.grant_mana(ctx.source, mana, reason="spear_of_shojin")


@register("bramble_vest_thorns", EffectTrigger.ON_DAMAGED)
def bramble_vest_thorns(ctx) -> None:
    """Reflect flat magic damage back at a melee attacker.

    The magnitude lives in the item's ``params`` rather than its ``stats``,
    since "damage reflected" is not a stat the wearer gains -- this is the
    class of effect that ``ItemDef.params`` exists to support.
    """
    from engine.combat import DamageType

    if not ctx.trigger_effects:
        return
    attacker = ctx.target
    reflect = ctx.number("reflect")
    if attacker is None or reflect <= 0 or not attacker.alive:
        return
    if attacker.derived_stats().attack_range > int(ctx.number("max_attacker_range", 1)):
        return
    ctx.sim.deal_damage(
        ctx.source,
        attacker,
        reflect,
        DamageType.MAGIC,
        source_label="bramble_vest",
        trigger_effects=False,
        can_crit=False,
    )


@register("guinsoos_stacking_attack_speed", EffectTrigger.PERIODIC)
def guinsoos_stacking_attack_speed(ctx) -> None:
    """Stacking attack speed, once per second.

    Two corrections (doc 99 entry 36.1): Riot's description is "every second",
    not per attack, and the per-stack value is ``AttackSpeedPerStack`` (7%).
    Reading the item's flat ``attack_speed_pct`` used its *total* bonus as the
    step, which on a fast carry compounded into the attack-speed cap.
    """
    step = ctx.number("AttackSpeedPerStack") / 100.0 or ctx.number("attack_speed_pct")
    if step <= 0:
        return
    _stack_per_interval_value(ctx, "guinsoos_stack", step, "attack_speed_pct", 1.0,
                             first_tick_after_interval=ctx.params.get("NativeFirstTickAfterInterval", False))


# =========================================================================
# Real Set 17 item effects (doc 99 entry 33)
#
# Every one of these already had its magnitudes in ``data/items.json`` --
# 36 items carried params and none had an implementation, so the whole set was
# stats-only. That is a large part of why the engine rewarded raw unit count
# over composition: two boards of equal cost fought almost identically.
#
# The ``effect_id``s are the fetch script's ``item_<RiotId>`` convention, not
# the hand-authored names used by the starter fixture above.
#
# Params are Riot's own variable names, verbatim. They are not renamed on the
# way in: a rename is a silent place for a transcription error to hide, and
# the loader has no way to catch one.
# =========================================================================


def _once(unit, key: str) -> bool:
    """True the first time it is called for ``key`` on ``unit`` this combat.

    Threshold items (Sterak's, Bloodthirster) fire once per fight, not once
    per damage instance. Recorded on the unit so it resets with the unit's
    per-combat state rather than persisting across rounds.
    """
    fired = getattr(unit, "_effect_once", None)
    if fired is None:
        fired = set()
        unit._effect_once = fired
    if key in fired:
        return False
    fired.add(key)
    return True


def _item_key(ctx, key):
    return f"{key}:{ctx.item_index}"


def _item_once(ctx, key):
    return _once(ctx.source, _item_key(ctx, key))


def _hp_fraction(unit) -> float:
    return unit.health_fraction


def _item_attack_packet(ctx) -> bool:
    from engine.native_damage import tag_matches

    return ctx.is_attack or tag_matches(ctx.damage_specifier_tags, "Damage.Specifiers.AppliesOnAttack")


def _admit_item_damage_packet(ctx) -> bool:
    from engine.native_damage import tag_matches

    source = ctx.params.get("NativeHitSource")
    if source is not None and not tag_matches((ctx.damage_source_tag,), source):
        return False
    specifiers = ctx.params.get("NativeHitSpecifiers")
    return not specifiers or _item_attack_packet(ctx) or any(
        tag_matches(ctx.damage_specifier_tags, tag) for tag in specifiers
    )


def _bind_item_attack_launch(ctx, handler):
    if not _item_once(ctx, "native_launch"):
        return
    holder = ctx.source
    generation = holder._combat_generation
    item = holder.items[ctx.item_index]

    def observe(event):
        if (event.source is holder and event.source_identity.generation == generation
                and ctx.item_index < len(holder.items) and holder.items[ctx.item_index] is item):
            handler(ctx)

    ctx.sim.native_attacks.subscribe(observe)


@register("item_TFT_Item_WarmogsArmor", EffectTrigger.ON_COMBAT_START)
def warmogs_armor(ctx) -> None:
    """Use the shared pre-item health basis, once per physical copy."""
    _grant_percent_max_health(ctx, "warmogs", "BonusPercentHP")


@register("item_TFT_Item_SteraksGage", EffectTrigger.ON_DAMAGED)
def steraks_gage(ctx) -> None:
    """Once per combat, below a health threshold, shield a share of max health."""
    threshold = ctx.number("HealthThreshold") / 100.0
    if threshold <= 0 or _hp_fraction(ctx.source) > threshold:
        return
    if not _item_once(ctx, "steraks"):
        return
    ctx.sim.apply_shield(
        ctx.source,
        ctx.source.derived_stats().max_health * ctx.number("PercentHealthShield"),
        duration=ctx.number("ShieldDuration") or None,
        source_label="steraks_gage",
        linear_decay=True,
    )


@register("item_TFT_Item_Bloodthirster", EffectTrigger.ON_DAMAGED)
def bloodthirster(ctx) -> None:
    """Once per combat, below a health threshold, shield a share of max health.

    The lifesteal half is the item's ``omnivamp`` stat and applies already.
    """
    threshold = ctx.number("HealthThreshold") / 100.0
    if threshold <= 0 or _hp_fraction(ctx.source) > threshold:
        return
    if not _item_once(ctx, "bloodthirster"):
        return
    ctx.sim.apply_shield(
        ctx.source,
        ctx.source.derived_stats().max_health * (ctx.number("ShieldHealthPercent") / 100.0),
        duration=ctx.number("ShieldDuration") or None,
        source_label="bloodthirster",
    )


@register("item_TFT_Item_TitansResolve", EffectTrigger.ON_ATTACK)
@register("item_TFT_Item_TitansResolve", EffectTrigger.ON_DAMAGED)
def titans_resolve(ctx) -> None:
    """Each actual item stacks on attacks/damage and grants its capstone."""
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect

    cap = int(ctx.number("StackCap"))
    stacks = sum(1 for s in ctx.source.status_effects
                 if s.source == "titans_stack" and s.item_index == ctx.item_index)
    if stacks >= cap:
        return
    ctx.source.add_status(
        StatusEffect(
            "titans_stack",
            remaining=None,
            item_index=ctx.item_index,
            bonuses=StatBonuses(
                {
                    "attack_damage_pct": ctx.number("StackingAD"),
                    "ability_power": ctx.number("StackingSP"),
                }
            ),
        )
    )
    if stacks + 1 == cap:
        ctx.source.add_status(
            StatusEffect("titans_capstone", remaining=None, item_index=ctx.item_index,
                         bonuses=StatBonuses({"damage_amp": ctx.number("StackedAmp")}),
                         cc_immune=True, character_scale_bonus=ctx.number("StackedScale"))
        )


@register("item_set18_native_radiant_titans", EffectTrigger.ON_COMBAT_START)
def radiant_titans_on_start(ctx) -> None:
    _bind_item_attack_launch(ctx, titans_resolve)


@register("item_set18_native_radiant_titans", EffectTrigger.ON_DAMAGED)
def radiant_titans_resolve_damaged(ctx) -> None:
    if _admit_item_damage_packet(ctx):
        titans_resolve(ctx)


@register("item_TFT_Item_RapidFireCannon", EffectTrigger.ON_HIT)
def red_buff(ctx) -> None:
    """Attacks and abilities burn and wound the target.

    Registered under ``RapidFireCannon`` because that is the internal id Set
    17's **Red Buff** ships under -- the second display-name/id mismatch in
    this dataset after Void Staff (doc 99 entries 33.5, 36.1).

    The previous implementation read ``ADOnAttack``, a key this item does not
    have, and fell back to its flat 45% attack speed *per attack*: a carrier
    reached 2.49 attack speed from 0.87 in six autos. None of the item's real
    variables were being read at all.
    """
    target = ctx.target
    if target is None or not target.alive or not _admit_item_damage_packet(ctx):
        return
    duration = ctx.number("Duration")
    ctx.sim.apply_burn(
        ctx.source,
        target,
        ctx.number("BurnPercent") / 100.0,
        duration,
        source_label="red_buff",
    )
    ctx.sim.apply_grievous_wounds(
        target,
        ctx.number("HealingReductionPct") / 100.0,
        duration,
        source_label="red_buff_wound",
    )


@register("item_TFT_Item_ArchangelsStaff", EffectTrigger.PERIODIC)
def archangels_staff(ctx) -> None:
    """Ability power on a fixed interval, for the whole fight."""
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect

    interval = ctx.number("IntervalSeconds")
    gain = ctx.number("APPerInterval")
    if interval <= 0 or gain <= 0:
        return
    if ctx.params.get("NativeFirstTickAfterInterval") and ctx.sim.t < interval:
        return
    due = int(ctx.sim.t / interval)
    if not _item_once(ctx, f"archangels_{due}"):
        return
    ctx.source.add_status(
        StatusEffect("archangels", remaining=None, item_index=ctx.item_index,
                     bonuses=StatBonuses({"ability_power": gain}))
    )


@register("item_TFT_Item_LastWhisper", EffectTrigger.ON_HIT)
def last_whisper(ctx) -> None:
    from engine.unit import StatusEffect
    target = ctx.target
    fraction = ctx.number("ArmorReductionPercent") / 100
    if target is None or not target.alive or fraction <= 0 or not _admit_item_damage_packet(ctx):
        return
    key = "armor_shred"
    target.status_effects = [s for s in target.status_effects if not (s.source == key and s.provider_uid == ctx.source.uid and s.item_index == ctx.item_index)]
    target.add_status(StatusEffect(key, remaining=ctx.number("ArmorBreakDuration") or None, sunder_pct=fraction,
                                   provider_uid=ctx.source.uid, item_index=ctx.item_index))


@register("item_TFT_Item_StatikkShiv", EffectTrigger.ON_HIT)
def void_staff(ctx) -> None:
    from engine.unit import StatusEffect
    target = ctx.target
    fraction = ctx.number("MRShred") / 100
    if target is None or not target.alive or fraction <= 0 or not _admit_item_damage_packet(ctx):
        return
    key = "mr_shred"
    target.status_effects = [s for s in target.status_effects if not (s.source == key and s.provider_uid == ctx.source.uid and s.item_index == ctx.item_index)]
    target.add_status(StatusEffect(key, remaining=ctx.number("MRShredDuration") or None, shred_pct=fraction,
                                   provider_uid=ctx.source.uid, item_index=ctx.item_index))


@register("item_TFT_Item_Crownguard", EffectTrigger.ON_COMBAT_START)
def crownguard(ctx) -> None:
    """The owned opening shield awards AP only at its accepted end."""
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect
    if not _item_once(ctx, "crownguard_setup"):
        return
    generation = ctx.source._combat_generation
    def ended(_shield, reason):
        if reason in ("expired", "depleted") and ctx.source.alive and ctx.source._combat_generation == generation and _item_once(ctx, "crownguard_award"):
            ctx.source.add_status(StatusEffect("crownguard_ap", item_index=ctx.item_index,
                                               bonuses=StatBonuses({"ability_power": ctx.number("ShieldBonusAP")})))
    ctx.sim.apply_shield(ctx.source, ctx.source.derived_stats().max_health * ctx.number("ShieldSize") / 100,
                         duration=ctx.number("ShieldDuration") or None, source_label="crownguard", on_end=ended)


@register("item_TFT_Item_Quicksilver", EffectTrigger.ON_COMBAT_START)
def quicksilver(ctx) -> None:
    """Crowd-control immunity for a duration (doc 99 entry 34.5).

    The stacking attack speed is a *separate* paragraph in Riot's description
    ("Gain X% stacking Attack Speed every second"), with no clause tying it to
    the immunity window, so it runs for the whole fight. Its cadence comes from
    that same sentence rather than from a constant here.
    """
    if not _item_once(ctx, "quicksilver_setup"):
        return
    from engine.unit import StatusEffect

    duration = ctx.number("SpellShieldDuration")
    if duration <= 0:
        return
    ctx.source.add_status(
        StatusEffect("cc_immune", remaining=duration, cc_immune=True)
    )


@register("item_TFT_Item_Quicksilver", EffectTrigger.PERIODIC)
def quicksilver_attack_speed(ctx) -> None:
    """Quicksilver's second half: stacking attack speed, once per second."""
    _stack_per_interval_value(
        ctx, "quicksilver_as", ctx.number("ProcAttackSpeed"), "attack_speed_pct",
        ctx.number("AttackSpeedInterval", 1.0),
    )


# --- helpers shared by the interval and aura items -----------------------


def _stack_per_interval_value(
    ctx, key: str, step: float, stat: str, interval: float, cap: int | None = None, *, first_tick_after_interval=False
) -> None:
    """Grant a already-computed ``step`` of ``stat`` once per ``interval``."""
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect

    if step <= 0 or interval <= 0:
        return
    if first_tick_after_interval and ctx.sim.t < interval:
        return
    due = int(ctx.sim.t / interval)
    if not _item_once(ctx, f"{key}_{due}"):
        return
    if cap is not None:
        held = sum(1 for s in ctx.source.status_effects if s.source == key and s.item_index == ctx.item_index)
        if held >= cap:
            return
    ctx.source.add_status(
        StatusEffect(key, remaining=None, item_index=ctx.item_index, bonuses=StatBonuses({stat: step}))
    )


def _stack_per_interval(
    ctx, key: str, param: str, stat: str, *, interval: float, cap: int | None = None
) -> None:
    """Grant ``stat`` once per ``interval`` seconds of combat, optionally capped."""
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect

    step = ctx.number(param)
    if step <= 0 or interval <= 0:
        return
    due = int(ctx.sim.t / interval)
    if not _item_once(ctx, f"{key}_{due}"):
        return
    if cap is not None:
        held = sum(1 for s in ctx.source.status_effects if s.source == key and s.item_index == ctx.item_index)
        if held >= cap:
            return
    ctx.source.add_status(
        StatusEffect(key, remaining=None, item_index=ctx.item_index, bonuses=StatBonuses({stat: step}))
    )


def _replace_status(unit, source: str, effect=None, *, item_index=None) -> None:
    unit.status_effects = [s for s in unit.status_effects if not (s.source == source and s.item_index == item_index)]
    if effect is not None:
        effect.item_index = item_index
        unit.status_effects.append(effect)
    unit._invalidate()


def _aura_shred(ctx, key: str, param: str, stat: str) -> None:
    ctx.sim.resistance_effects.refresh()


@register("item_TFT_Item_AdaptiveHelm", EffectTrigger.ON_COMBAT_START)
def adaptive_helm(ctx) -> None:
    """Extra mana from all sources, plus a role-dependent stat half."""
    if not _item_once(ctx, "adaptive_helm_setup"):
        return
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect

    frontline = ctx.source.champion.role in ("Tank", "Fighter")
    if frontline:
        resists = ctx.number("FrontlineResists")
        bonuses = StatBonuses({"armor": resists, "magic_resist": resists})
    else:
        adap = ctx.number("BacklineADAP")
        bonuses = StatBonuses(
            {"attack_damage_pct": adap / 100.0, "ability_power": adap}
        )
    ctx.source.add_status(
        StatusEffect(
            "adaptive_helm",
            remaining=None,
            bonuses=bonuses,
            mana_gain_bonus=ctx.number("ManaPercIncrease"),
        )
    )


@register("item_TFT_Item_BlueBuff", EffectTrigger.ON_COMBAT_START)
def blue_buff(ctx) -> None:
    """Live bonus-only AD/AP sharing; physical shares add without recursion."""
    from engine.unit import StatusEffect
    if not _item_once(ctx, "blue_setup"):
        return
    share = ctx.number("ModifiedADAP")
    if share > 0:
        ctx.source.add_status(StatusEffect("blue_buff", item_index=ctx.item_index, bonus_adap_share=share))


@register("item_TFT_Item_BrambleVest", EffectTrigger.ON_DAMAGED)
def bramble_vest(ctx) -> None:
    """Actual primary attacks retaliate on an elapsed per-copy cooldown."""
    from engine.combat import DamageType
    native_source = ctx.params.get("NativeRetaliationSource")
    attack = _item_attack_packet(ctx) if native_source else ctx.is_attack
    if not attack:
        return
    cooldown = ctx.number("ICD")
    damage = ctx.number("NativeAoEDamage") if native_source else ctx.number(f"{ctx.star_level}StarAoEDamage")
    if damage <= 0 or ctx.source.position is None:
        return
    key = _item_key(ctx, "bramble")
    last = ctx.source._item_last_proc.get(key)
    if last is not None and ctx.sim.t - last < cooldown:
        return
    ctx.source._item_last_proc[key] = ctx.sim.t
    radius = int(ctx.number("HexRange")) if native_source else 1
    for enemy in ctx.sim.units_within(ctx.source.position, radius, team=1 - ctx.source.team):
        ctx.sim.deal_damage(ctx.source, enemy, damage, DamageType.MAGIC, source_label="bramble_vest",
                            damage_source_tag=native_source, trigger_effects=False, can_crit=False)


@register("item_TFT_Item_BrambleVest", EffectTrigger.INCOMING_DAMAGE_REDUCTION)
def bramble_incoming_reduction(ctx):
    attack = _item_attack_packet(ctx) if ctx.params.get("NativeRetaliationSource") else ctx.is_attack
    return ctx.number("AutoDamageReduction") if attack else 0.0


@register("item_TFT_Item_BrambleVest", EffectTrigger.ON_COMBAT_START)
def bramble_vest_setup(ctx) -> None:
    """Bramble Vest's passive half: bonus max health and attack damage taken."""
    _grant_percent_max_health(ctx, "bramble_hp", "PercentMaxHP")


@register("item_TFT_Item_DragonsClaw", EffectTrigger.ON_COMBAT_START)
def dragons_claw_setup(ctx) -> None:
    _grant_percent_max_health(ctx, "dragons_claw_hp", "PercentMaxHP")


@register("item_TFT_Item_DragonsClaw", EffectTrigger.PERIODIC)
def dragons_claw(ctx) -> None:
    """Heal a share of maximum health on a fixed interval."""
    interval = ctx.number("HealthRegenInterval")
    pct = ctx.number("PercentHealthDamage") / 100.0
    if interval <= 0 or pct <= 0:
        return
    if ctx.params.get("NativeFirstTickAfterInterval") and ctx.sim.t < interval:
        return
    due = int(ctx.sim.t / interval)
    if not _item_once(ctx, f"dragons_claw_{due}"):
        return
    ctx.sim.heal(
        ctx.source,
        ctx.source.derived_stats().max_health * pct,
        source_label="dragons_claw",
    )


def _grant_percent_max_health(ctx, key: str, param: str) -> None:
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect
    pct = ctx.number(param)
    if pct <= 0 or not _item_once(ctx, key):
        return
    base = getattr(ctx.source, "_item_health_base", None)
    if base is None:
        base = ctx.source.derived_stats().max_health
        ctx.source._item_health_base = base
    bonus = base * pct
    ctx.source.add_status(StatusEffect(key, item_index=ctx.item_index, bonuses=StatBonuses({"health": bonus})))
    ctx.source.current_hp += bonus


@register("item_TFT_Item_FrozenHeart", EffectTrigger.ON_COMBAT_START)
def protectors_vow_start(ctx) -> None:
    """Mana at combat start; the threshold half is a separate hook."""
    if not _item_once(ctx, "protectors_vow_start_setup"):
        return
    ctx.sim.grant_mana(ctx.source, ctx.number("CombatStartMana"), reason="protectors_vow")


@register("item_TFT_Item_FrozenHeart", EffectTrigger.ON_DAMAGED)
def protectors_vow_trigger(ctx) -> None:
    """Below a health threshold, once: mana and a share-of-max-health shield."""
    threshold = ctx.number("HealthThreshold") / 100.0
    if threshold <= 0 or ctx.source.health_fraction > threshold:
        return
    if not _item_once(ctx, "protectors_vow"):
        return
    ctx.sim.grant_mana(ctx.source, ctx.number("TriggerMana"), reason="protectors_vow")
    ctx.sim.apply_shield(
        ctx.source,
        ctx.source.derived_stats().max_health * (ctx.number("ShieldHealthPercent") / 100.0),
        duration=ctx.number("ShieldDuration") or None,
        source_label="protectors_vow",
    )


def _grant_vow_mana(ctx, amount):
    holder = ctx.source
    if holder.mana_locked_until > ctx.sim.t or any(status.mana_lock for status in holder.status_effects):
        key = _item_key(ctx, "radiant_vow_banked_mana")
        holder._item_last_proc[key] = holder._item_last_proc.get(key, 0.0) + amount
    else:
        ctx.sim.grant_mana(holder, amount, reason="radiant_protectors_vow")


@register("item_set18_native_radiant_protectors_vow", EffectTrigger.ON_COMBAT_START)
def radiant_protectors_vow(ctx) -> None:
    from engine.native_shields import NativeShieldSpec

    if not _item_once(ctx, "radiant_vow_listener"):
        return
    holder = ctx.source
    bus = ctx.sim.native_damage
    _grant_vow_mana(ctx, ctx.number("CombatStartMana"))

    def on_damage(event):
        if event.target is not holder or not holder.alive or event.phase not in ("PreApply", "PostApply"):
            return
        maximum = holder.derived_stats().max_health
        boundary = 0.0 if event.phase == "PreApply" else maximum * ctx.number("HealthThreshold")
        effective_health = holder.current_hp + sum(shield.amount for shield in holder.shields)
        if effective_health - event.amount > boundary:
            return
        bus.unsubscribe(on_damage)
        ctx.sim.apply_shield(holder, maximum * ctx.number("ShieldHealthFraction"),
                             source_label="radiant_protectors_vow", source=holder,
                             native_spec=NativeShieldSpec(ctx.params["ShieldSource"]))
        _grant_vow_mana(ctx, ctx.number("TriggerMana"))

    bus.subscribe(on_damage)


@register("item_set18_native_radiant_protectors_vow", EffectTrigger.PERIODIC)
def radiant_protectors_vow_release(ctx) -> None:
    key = _item_key(ctx, "radiant_vow_banked_mana")
    amount = ctx.source._item_last_proc.pop(key, 0.0)
    if amount:
        _grant_vow_mana(ctx, amount)


@register("item_TFT_Item_GargoyleStoneplate", EffectTrigger.PERIODIC)
def gargoyle_stoneplate(ctx) -> None:
    """Armour and magic resist scaled by how many enemies are targeting you."""
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect

    attackers = sum(
        1 for e in ctx.sim.enemies_of(ctx.source) if e.target_uid == ctx.source.uid
    )
    armor = ctx.number("ArmorPerEnemy") * attackers
    magic_resist = ctx.number("MRPerEnemy") * attackers
    _replace_status(
        ctx.source,
        "gargoyle",
        StatusEffect(
            "gargoyle",
            remaining=None,
            bonuses=StatBonuses({"armor": armor, "magic_resist": magic_resist}),
        )
        if attackers
        else None,
        item_index=ctx.item_index,
    )


@register("item_TFT_Item_GuardianAngel", EffectTrigger.ON_DAMAGED)
def edge_of_night(ctx) -> None:
    """Once, cleanse negative components and enter the qualified brief window."""
    from engine.unit import StatusEffect

    threshold = ctx.number("HealthThreshold") / 100.0
    if threshold <= 0 or ctx.source.health_fraction > threshold:
        return
    if not _item_once(ctx, "edge_of_night"):
        return
    ctx.sim.cleanse_negative_effects(ctx.source)
    duration = ctx.number("StealthDuration")
    if duration > 0:
        ctx.source.add_status(StatusEffect("edge_of_night", remaining=duration,
                                           untargetable=True))
    stats = ctx.source.derived_stats()
    missing = max(stats.max_health - ctx.source.current_hp, 0.0)
    ctx.sim.heal(ctx.source, missing * ctx.number("MissingHealthRestore"),
                 source_label="edge_of_night")


@register("item_set18_native_radiant_edge_of_night", EffectTrigger.ON_COMBAT_START)
def radiant_edge_of_night(ctx) -> None:
    from engine.native_stats import NativeStatModifier
    from engine.unit import StatusEffect

    if not _item_once(ctx, "radiant_edge_listener"):
        return
    holder = ctx.source
    bus = ctx.sim.native_damage
    floor_key = "radiant_edge_health_floor"
    heal_key = _item_key(ctx, "radiant_edge_heal_tick")
    activation = None

    def on_damage(event):
        nonlocal activation
        if event.target is not holder:
            return
        if event.phase == "PreApply" and activation is None:
            minimum = holder.derived_stats().max_health * ctx.number("HealthThreshold")
            if holder.current_hp + sum(shield.amount for shield in holder.shields) - event.amount > minimum:
                return
            activation = event.application_id
            holder.add_status(StatusEffect(
                floor_key, remaining=ctx.number("HealthFloorDuration"), item_index=ctx.item_index,
                native_modifiers=(NativeStatModifier("HealthMin", "Override", 1, minimum,
                                                    attribute_owner="TFTDamageAttributes"),),
            ))
        elif event.phase == "PostApply" and activation == event.application_id:
            bus.unsubscribe(on_damage)
            _replace_status(holder, floor_key, item_index=ctx.item_index)
            tags = frozenset(ctx.params["ProtectionTags"])
            ctx.sim.apply_status(holder, StatusEffect(
                "radiant_edge_of_night", remaining=ctx.number("StealthDuration"), item_index=ctx.item_index,
                untargetable=True, native_granted_tags=tags,
            ), source=holder, granted_tags=tags)
            holder._item_last_proc[heal_key] = ctx.sim.tick_index

    bus.subscribe(on_damage)


@register("item_set18_native_radiant_edge_of_night", EffectTrigger.PERIODIC)
def radiant_edge_of_night_heal(ctx) -> None:
    holder = ctx.source
    key = _item_key(ctx, "radiant_edge_heal_tick")
    activation_tick = holder._item_last_proc.get(key)
    if activation_tick is None or activation_tick >= ctx.sim.tick_index:
        return
    del holder._item_last_proc[key]
    ctx.sim.cleanse_negative_effects(holder)
    maximum = holder.derived_stats().max_health
    ctx.sim.heal(holder, maximum, source_label="radiant_edge_of_night")
    ctx.sim.heal(holder, max(0.0, maximum - holder.current_hp) * ctx.number("MissingHealthRestore"),
                 source_label="edge_of_night")


@register("item_TFT_Item_HextechGunblade", EffectTrigger.ON_HIT)
def hextech_gunblade(ctx) -> None:
    """Heal the lowest-percent-health ally for a share of the damage dealt."""
    if not _admit_item_damage_packet(ctx):
        return
    allies = ctx.sim.allies_of(ctx.source)
    share = ctx.number("AllyHealing")
    if not allies or share <= 0 or ctx.amount <= 0:
        return
    weakest = min(allies, key=lambda u: (u.health_fraction, u.uid))
    ctx.sim.heal(weakest, ctx.amount * share, source_label="hextech_gunblade")


@register("item_TFT_Item_IonicSpark", EffectTrigger.PERIODIC)
def ionic_spark_aura(ctx) -> None:
    """Shred the magic resist of every enemy in range."""
    _aura_shred(ctx, "ionic_spark_shred", "MRShred", "magic_resist")


@register("item_TFT_Item_IonicSpark", EffectTrigger.ON_ENEMY_CAST)
def ionic_spark_zap(ctx) -> None:
    """Burn a caster for a share of the mana it just spent."""
    from engine.combat import DamageType
    from engine.hexgrid import distance

    caster = ctx.target
    ratio = ctx.number("ManaRatio") / 100.0
    radius = int(ctx.number("HexRange", 2))
    if caster is None or ratio <= 0 or ctx.source.position is None:
        return
    if caster.position is None or distance(ctx.source.position, caster.position) > radius:
        return
    mana = caster.derived_stats().max_mana if ctx.params.get("NativeManaMaxBasis") else ctx.amount
    ctx.sim.deal_damage(
        ctx.source,
        caster,
        mana * ratio,
        DamageType.MAGIC,
        source_label="ionic_spark",
        damage_source_tag="Damage.Source.Item.IonicSpark" if getattr(ctx.sim.data, "combat_rules", None) is not None else None,
        trigger_effects=False,
        can_crit=False,
    )


@register("item_TFT_Item_Leviathan", EffectTrigger.ON_ATTACK)
def nashors_tooth(ctx) -> None:
    """Bonus mana per attack, more on a critical strike."""
    mana = ctx.number("ManaOnCrit") if ctx.is_crit else ctx.number("BaseManaOnHit")
    ctx.sim.grant_mana(ctx.source, mana, reason="nashors_tooth")


@register("item_set18_native_radiant_nashor", EffectTrigger.ON_HIT)
def radiant_nashors_tooth(ctx) -> None:
    if ctx.is_crit and _item_attack_packet(ctx):
        ctx.sim.grant_mana(ctx.source, ctx.number("ManaOnCrit"), reason="nashors_tooth")


@register("item_TFT_Item_MadredsBloodrazor", EffectTrigger.DAMAGE_MODIFIER)
def giant_slayer(ctx) -> float | None:
    """Additional damage amp against Tanks.

    Returns a multiplier rather than mutating anything -- the condition is the
    victim's role, which is only known inside ``deal_damage``.
    """
    if ctx.target is None or ctx.target.champion.role != "Tank" or not _admit_item_damage_packet(ctx):
        return None
    native_bonus = ctx.number("NativeTankAmp")
    if native_bonus > 0:
        return 1.0 + native_bonus / (1.0 + ctx.source.derived_stats().damage_amp)
    bonus = ctx.number("{abb9f4ce}") / 100.0
    return 1.0 + bonus if bonus > 0 else None


@register("item_TFT_Item_Morellonomicon", EffectTrigger.ON_HIT)
def morellonomicon(ctx) -> None:
    """Attacks and abilities burn and wound the target."""
    target = ctx.target
    if target is None or not target.alive or not _admit_item_damage_packet(ctx):
        return
    ctx.sim.apply_burn(
        ctx.source,
        target,
        ctx.number("BurnPercent") / 100.0,
        ctx.number("BurnDuration"),
        ticks_per_second=ctx.number("TicksPerSecond", 1.0),
        source_label="morellonomicon",
    )
    ctx.sim.apply_grievous_wounds(
        target,
        ctx.number("GrievousWoundsPercent") / 100.0,
        ctx.number("BurnDuration"),
        source_label="morellonomicon_wound",
    )


@register("item_TFT_Item_NightHarvester", EffectTrigger.PERIODIC)
@register("item_set18_native_radiant_steadfast", EffectTrigger.ON_COMBAT_START)
@register("item_set18_native_radiant_steadfast", EffectTrigger.ON_HEALTH_CHANGED)
def steadfast_heart(ctx) -> None:
    """Durability that doubles while the holder is above a health threshold."""
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect

    above = ctx.source.health_fraction > ctx.number("ThresholdForEmpower")
    value = ctx.number("EmpoweredDurability" if above else "BaseDurability")
    if value <= 0:
        return
    if any(status.source == "steadfast_heart" and status.item_index == ctx.item_index
           and status.bonuses.values["durability"] == value for status in ctx.source.status_effects):
        return
    _replace_status(
        ctx.source,
        "steadfast_heart",
        StatusEffect(
            "steadfast_heart", remaining=None, bonuses=StatBonuses({"durability": value})
        ),
        item_index=ctx.item_index,
    )


@register("item_TFT_Item_PowerGauntlet", EffectTrigger.ON_CRITICAL_HIT)
def strikers_flail(ctx) -> None:
    """Critical strikes grant stacking, expiring damage amp."""
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect

    step = ctx.number("BuffDamageAmp")
    if not ctx.is_crit or step <= 0:
        return
    cap = int(ctx.number("MaxStacks"))
    held = sum(1 for s in ctx.source.status_effects
               if s.source == "strikers_flail" and s.item_index == ctx.item_index)
    if held >= cap:
        return
    ctx.source.add_status(
        StatusEffect(
            "strikers_flail",
            remaining=ctx.number("Duration") or None,
            item_index=ctx.item_index,
            bonuses=StatBonuses({"damage_amp": step}),
        )
    )


@register("item_TFT_Item_RedBuff", EffectTrigger.ON_COMBAT_START)
def sunfire_cape_setup(ctx) -> None:
    _grant_percent_max_health(ctx, "sunfire_hp", "BonusPercentHP")


@register("item_TFT_Item_RedBuff", EffectTrigger.PERIODIC)
def sunfire_cape(ctx) -> None:
    """Periodically burn and wound one nearby enemy."""
    interval = ctx.number("ICD", 2.0)
    radius = int(ctx.number("HexRange", 2))
    if interval <= 0 or ctx.source.position is None:
        return
    native = ctx.params.get("NativeUnburnedNearestTarget", False)
    if native and ctx.sim.t < interval:
        return
    due = int(ctx.sim.t / interval)
    if not _item_once(ctx, f"sunfire_{due}"):
        return
    nearby = ctx.sim.units_within(ctx.source.position, radius, team=1 - ctx.source.team)
    if native:
        from engine.hexgrid import distance

        nearby = sorted((unit for unit in nearby if unit.uid not in ctx.sim.burns),
                        key=lambda unit: (distance(ctx.source.position, unit.position), unit.uid))
    if not nearby:
        return
    victim = nearby[0]
    ctx.sim.apply_burn(
        ctx.source,
        victim,
        ctx.number("BurnPercent") / 100.0,
        ctx.number("BurnDuration"),
        source_label="sunfire_cape",
    )
    ctx.sim.apply_grievous_wounds(
        victim,
        ctx.number("GrievousWoundsPercent") / 100.0,
        ctx.number("BurnDuration"),
        source_label="sunfire_cape_wound",
    )


@register("item_TFT_Item_Redemption", EffectTrigger.PERIODIC)
def spirit_visage(ctx) -> None:
    """Regenerate a share of missing health each tick of its own rate."""
    rate = ctx.number("HealTickRate", 1.0)
    share = ctx.number("MissingHealthHeal")
    if rate <= 0 or share <= 0:
        return
    interval = 1.0 / rate
    if ctx.params.get("NativeFirstTickAfterInterval") and ctx.sim.t < interval:
        return
    due = int(ctx.sim.t / interval)
    if not _item_once(ctx, f"spirit_visage_{due}"):
        return
    stats = ctx.source.derived_stats()
    missing = max(stats.max_health - ctx.source.current_hp, 0.0)
    healed = missing * share
    cap = ctx.number("MaxHeal")
    if cap > 0:
        healed = min(healed, cap)
    ctx.sim.heal(ctx.source, healed, source_label="spirit_visage")


@register("item_TFT_Item_RunaansHurricane", EffectTrigger.ON_ATTACK)
def krakens_fury(ctx) -> None:
    """Stacking attack damage per attack; a one-off attack speed capstone."""
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect

    step = ctx.number("ADOnAttack")
    cap = int(ctx.number("MaxStacks"))
    if step <= 0 or cap <= 0:
        return
    held = sum(1 for s in ctx.source.status_effects
               if s.source == "krakens_stack" and s.item_index == ctx.item_index)
    if held < cap:
        ctx.source.add_status(
            StatusEffect(
                "krakens_stack",
                remaining=None,
                item_index=ctx.item_index,
                bonuses=StatBonuses({"attack_damage_pct": step}),
            )
        )
        held += 1
    capstone = ctx.number("ASCapstone")
    if held >= cap and capstone > 0 and _once(ctx.source, f"krakens_capstone:{ctx.item_index}"):
        ctx.source.add_status(
            StatusEffect(
                "krakens_capstone",
                remaining=None,
                item_index=ctx.item_index,
                bonuses=StatBonuses({"attack_speed_pct": capstone}),
            )
        )


@register("item_set18_native_radiant_kraken", EffectTrigger.ON_COMBAT_START)
def radiant_krakens_fury(ctx) -> None:
    _bind_item_attack_launch(ctx, krakens_fury)


@register("item_TFT_Item_SpectralGauntlet", EffectTrigger.ON_COMBAT_START)
def evenshroud_setup(ctx) -> None:
    """Armour and magic resist for the opening seconds of the fight."""
    if not _item_once(ctx, "evenshroud_setup_setup"):
        return
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect

    resists = ctx.number("BonusResists")
    duration = ctx.number("BonusResistDuration")
    if resists <= 0 or duration <= 0:
        return
    ctx.source.add_status(
        StatusEffect(
            "evenshroud_resists",
            remaining=duration,
            bonuses=StatBonuses({"armor": resists, "magic_resist": resists}),
        )
    )


@register("item_TFT_Item_SpectralGauntlet", EffectTrigger.PERIODIC)
def evenshroud_aura(ctx) -> None:
    """Sunder the armour of every enemy in range."""
    _aura_shred(ctx, "evenshroud_sunder", "ARReductionAmount", "armor")


@register("item_TFT_Item_UnstableConcoction", EffectTrigger.PERIODIC)
def hand_of_justice(ctx) -> None:
    """Two effects, each doubled on the correct side of a health threshold."""
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect

    fraction = ctx.source.health_fraction
    threshold = ctx.number("HealthThreshold")
    above = fraction > threshold
    scale = ctx.number("{f23e83fc}", 2.0)
    attack = ctx.number("AD_NotStatBar")
    ability = ctx.number("AP_NotStatBar")
    omnivamp = ctx.number("StatOmnivamp_NotStatBar")
    if above:
        attack *= scale
        ability *= scale
    elif fraction < threshold:
        omnivamp *= scale
    _replace_status(
        ctx.source,
        "hand_of_justice",
        StatusEffect(
            "hand_of_justice",
            remaining=None,
            bonuses=StatBonuses(
                {
                    "attack_damage_pct": attack,
                    "ability_power": ability,
                    "omnivamp": omnivamp,
                }
            ),
        ),
        item_index=ctx.item_index,
    )


@register("item_set18_native_radiant_hoj", EffectTrigger.ON_COMBAT_START)
@register("item_set18_native_radiant_hoj", EffectTrigger.ON_HEALTH_CHANGED)
def radiant_hand_of_justice(ctx) -> None:
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect

    above = ctx.source.health_fraction > ctx.number("HealthThreshold")
    values = ctx.params["AboveStats" if above else "BelowStats"]
    key = "radiant_hand_of_justice"
    if any(status.source == key and status.item_index == ctx.item_index and status.bonuses.values == values
           for status in ctx.source.status_effects):
        return
    _replace_status(ctx.source, key, StatusEffect(key, bonuses=StatBonuses(dict(values))), item_index=ctx.item_index)


@register("item_set18_blast_potion", EffectTrigger.ON_COMBAT_START)
def blast_potion(ctx) -> None:
    if not _item_once(ctx, "blast_potion"):
        return
    holder = ctx.source
    generation = holder._combat_generation
    radius = int(ctx.number("Radius"))
    duration = ctx.number("Knockup")

    def detonate():
        if not holder.alive or holder._combat_generation != generation or holder.position is None:
            return
        _item_once(ctx, "single_use_item")
        for target in ctx.sim.units_within(holder.position, radius, team=1 - holder.team):
            ctx.sim.apply_stun(target, duration, source_label="blast_potion", source=holder, accepted_knockup=True)

    ctx.sim.schedule_effect(ctx.number("Delay"), detonate)


def _potion_stream(ctx, recipient, total, apply):
    period = ctx.number("Period")
    ticks = round(ctx.number("Duration") / period)
    generation = recipient._combat_generation

    def pulse():
        if recipient.alive and recipient._combat_generation == generation:
            apply(recipient, total / ticks)

    for tick in range(1, ticks + 1):
        ctx.sim.schedule_effect(tick * period, pulse)


@register("item_set18_health_potion", EffectTrigger.ON_HEALTH_CHANGED)
def health_potion(ctx) -> None:
    holder = ctx.source
    if not 0 < holder.health_fraction < ctx.number("HealthThreshold") or not _item_once(ctx, "health_potion"):
        return

    _item_once(ctx, "single_use_item")

    def apply(unit, amount):
        ctx.sim.heal(unit, amount, source_label="health_potion")

    _potion_stream(ctx, holder, ctx.number("Amount"), apply)
    allies = ctx.number("AllyAmount")
    if allies > 0:
        for ally in ctx.sim.allies_of(holder, include_self=False):
            _potion_stream(ctx, ally, allies, apply)


@register("item_set18_mana_potion", EffectTrigger.ON_CAST)
def arm_mana_potion(ctx) -> None:
    if _item_once(ctx, "mana_potion"):
        ctx.source._item_last_proc[_item_key(ctx, "mana_potion_pending")] = ctx.sim.t


@register("item_set18_mana_potion", EffectTrigger.PERIODIC)
def mana_potion(ctx) -> None:
    holder = ctx.source
    key = _item_key(ctx, "mana_potion_pending")
    if (key not in holder._item_last_proc or holder.mana_locked_until > ctx.sim.t
            or any(status.mana_lock for status in holder.status_effects)):
        return
    del holder._item_last_proc[key]
    _item_once(ctx, "single_use_item")
    _potion_stream(ctx, holder, ctx.number("Amount"),
                   lambda unit, amount: ctx.sim.grant_mana(unit, amount, reason="mana_potion"))


# --- items whose whole behaviour is now stats ----------------------------
#
# Deathblade and Rabadon's Deathcap publish their entire effect as Damage Amp
# under a hashed variable name; once the fetch script maps it (doc 99 entry
# 34.4) there is no behaviour left for a hook to add. They are registered
# explicitly rather than left unimplemented so that the missing-effect count
# means "genuinely missing" (doc 02 sec 2).

#
# Spatula has no combat behavior. The Tactician registry no-ops remain for
# legacy compatibility; authored GoldPerProc separately enables qualified
# physical-copy eligibility and authenticated settlement in item_economy.
STAT_ONLY_ITEM_EFFECTS = (
    "item_TFT_Item_Deathblade",
    "item_TFT_Item_RabadonsDeathcap",
    "item_TFT_Item_Spatula",
    "item_TFT_Item_ForceOfNature",
    "item_TFT_Item_TacticiansRing",
    "item_TFT_Item_TacticiansScepter",
    "item_set18_native_radiant_stats",
)

for _effect_id in STAT_ONLY_ITEM_EFFECTS:
    register(_effect_id, EffectTrigger.ON_COMBAT_START)(_no_effect)


# =========================================================================
# Keyword items (doc 99 entry 36.2)
#
# Riot ships these with no numeric variables at all -- their whole behaviour
# is a named keyword -- so the fetch script's "does it have leftover params?"
# test classified them as no-ops and they shipped as pure stat sticks.
# =========================================================================


def _grant_precision(ctx) -> None:
    """Register this actual copy once; native/item order is resolved by Unit."""
    from engine.unit import StatusEffect

    index = ctx.item_index
    if index is None:
        # Older direct EffectContext callers lack an inventory ordinal. Bind
        # the first eligible actual copy instead of inventing another source.
        index = next((i for i, item in enumerate(ctx.source.items)
                      if item.effect_values == ctx.params), None)
    if index is None:
        return
    if any(s.source == "precision" and s.item_index == index
           for s in ctx.source.status_effects):
        return
    ctx.source.add_status(StatusEffect("precision", remaining=None, precision=True,
                                      item_index=index,
                                      precision_extra=ctx.number("ExtraPrecisionCritDamage")))


@register("item_TFT_Item_InfinityEdge", EffectTrigger.ON_COMBAT_START)
def infinity_edge(ctx) -> None:
    """Gain Precision. Its attack damage and crit chance are stats."""
    _grant_precision(ctx)


@register("item_TFT_Item_JeweledGauntlet", EffectTrigger.ON_COMBAT_START)
def jeweled_gauntlet(ctx) -> None:
    """Gain Precision. Its ability power and crit chance are stats."""
    _grant_precision(ctx)


@register("item_TFT_Item_ThiefsGloves", EffectTrigger.ON_COMBAT_START)
def thiefs_gloves(ctx) -> None:
    """Equip two random completed items each round.

    Resolved *outside* combat, in ``engine.player.PlayerState`` at round start,
    because the items must be on the unit before trait and item combat-start
    hooks run. This hook exists so the effect_id is not reported missing; the
    grant itself is not a combat behaviour.
    """
    return None


# =========================================================================
# Set 18 emblem passives (doc 99 entry 161.14)
#
# A Set 18 emblem grants its trait *and* a passive. The trait needs no hook
# (``is_emblem_effect``), which is exactly why an unmodelled passive was
# silent: nothing warned. Registered under the emblem's own ``emblem_<TraitId>``
# id, the same way item hooks use the item's behaviour id.
#
# CDragon stubs Set 18's variables, so the param names are ours, not Riot's;
# ``scripts/build_set18_overlay.py`` (``EMBLEM_PASSIVES``) is where each is
# sourced and cross-checked against the emblem's text.
#
# Brawler/Rapidfire riders are treated as item damage for Precision. This is
# inferred from the general item-damage rule; the classification of these
# two Set 18 emblems remains unverified in live combat.
# =========================================================================


@register("emblem_DA_18_Defender", EffectTrigger.ON_COMBAT_START)
def defender_emblem(ctx) -> None:
    """Gain the item curve's attack speed for allies in the first row."""
    from engine.hexgrid import axial_to_offset
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect

    team = ctx.source.team
    row = axial_to_offset(ctx.sim.board.to_combat(team, 0, 0))[0]
    front = sum(unit.position is not None and axial_to_offset(unit.position)[0] == row
                for unit in ctx.sim.teams[team])
    fraction = ctx.number("ASPerFrontlineAlly") * front
    if fraction:
        ctx.source.add_status(StatusEffect("defender_emblem", bonuses=StatBonuses({"attack_speed_pct": fraction})))


@register("emblem_DA_Juggernaut18", EffectTrigger.ON_ALLY_DEATH)
def juggernaut_emblem(ctx) -> None:
    """Pay the source mana curve when an allied Juggernaut dies."""
    from engine.traits import unit_traits

    if ctx.target is not None and "DA_Juggernaut18" in unit_traits(ctx.target):
        ctx.sim.grant_mana(ctx.source, ctx.number("ManaPerDeath"), reason="juggernaut_emblem")


@register("emblem_DA_18_Brawler", EffectTrigger.ON_ATTACK)
def brawler_emblem(ctx) -> None:
    """Attacks deal a share of the holder's max Health as magic damage."""
    from engine.combat import DamageType

    share = ctx.number("MaxHealthMagicDamage")
    if share <= 0 or ctx.target is None or not ctx.target.alive:
        return
    ctx.sim.deal_damage(
        ctx.source,
        ctx.target,
        share * ctx.source.derived_stats().max_health,
        DamageType.MAGIC,
        source_label="brawler_emblem",
        damage_source_tag="Damage.Source.Item" if getattr(ctx.sim.data, "combat_rules", None) is not None else None,
        trigger_effects=False,
        can_crit=False,
    )


@register("emblem_DA_18_Rapidfire", EffectTrigger.ON_ATTACK)
def rapidfire_emblem(ctx) -> None:
    """Attacks deal a share of the target's max Health as true damage."""
    from engine.combat import DamageType

    share = ctx.number("TargetMaxHealthTrueDamage")
    if share <= 0 or ctx.target is None or not ctx.target.alive:
        return
    ctx.sim.deal_damage(
        ctx.source,
        ctx.target,
        share * ctx.target.derived_stats().max_health,
        DamageType.TRUE,
        source_label="rapidfire_emblem",
        damage_source_tag="Damage.Source.Item" if getattr(ctx.sim.data, "combat_rules", None) is not None else None,
        trigger_effects=False,
        can_crit=False,
    )


@register("emblem_DA_18_Executioner", EffectTrigger.ON_HIT)
def executioner_emblem(ctx) -> None:
    """Damage executes an enemy left below a share of its max Health.

    ON_HIT runs before ``deal_damage`` resolves a lethal hit, so a target the
    hit itself killed (``current_hp <= 0``) is left to that path.
    """
    threshold = ctx.number("ExecuteThreshold")
    target = ctx.target
    if threshold <= 0 or target is None or not target.alive or target.current_hp <= 0:
        return
    if target.health_fraction < threshold:
        ctx.sim.execute(ctx.source, target, source_label="executioner_emblem")


@register("emblem_DA_18_Hunter", EffectTrigger.ON_TAKEDOWN)
def hunter_emblem(ctx) -> None:
    """Each takedown grants attack damage for the rest of combat, stacking."""
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect

    bonus = ctx.number("TakedownAD")
    if bonus <= 0:
        return
    ctx.source.add_status(
        StatusEffect(
            "hunter_emblem", remaining=None,
            bonuses=StatBonuses({"attack_damage_pct": bonus}),
        )
    )


@register("emblem_DA_18_Invoker", EffectTrigger.ON_CAST)
def invoker_emblem(ctx) -> None:
    """Each cast grants ability power equal to a share of the mana spent."""
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect

    gain = ctx.number("ManaSpentToAP") * ctx.amount
    if gain <= 0:
        return
    ctx.source.add_status(
        StatusEffect(
            "invoker_emblem", remaining=None,
            bonuses=StatBonuses({"ability_power": gain}),
        )
    )


@register("emblem_DA_18_Spellweaver", EffectTrigger.ON_ALLY_CAST)
def spellweaver_emblem(ctx) -> None:
    """Gain mana whenever an ally casts."""
    ctx.sim.grant_mana(ctx.source, ctx.number("ManaOnAllyCast"), reason="spellweaver_emblem")


@register("emblem_DA_18_Slayer", EffectTrigger.ON_HEALED)
def ravager_emblem(ctx) -> None:
    """Damage amp for every full step of health restored this combat.

    Stepwise, reading "3% Damage Amp per 300 Health restored" literally;
    whether Riot's is continuous is unverified.
    """
    from engine.stats import StatBonuses
    from engine.unit import StatusEffect

    per_step = ctx.number("HealingPerStep")
    amp = ctx.number("AmpPerStep")
    if per_step <= 0 or amp <= 0:
        return
    before = ctx.source.counters.get(_item_key(ctx, "ravager_healed"), 0.0)
    after = before + ctx.amount
    ctx.source.counters[_item_key(ctx, "ravager_healed")] = after
    steps = int(after // per_step)
    if steps == int(before // per_step):
        return
    _replace_status(
        ctx.source,
        "ravager_emblem",
        StatusEffect(
            "ravager_emblem", remaining=None,
            bonuses=StatBonuses({"damage_amp": steps * amp}),
        ),
        item_index=ctx.item_index,
    )


@register("emblem_DA_18_Vanguard", EffectTrigger.PERIODIC)
def vanguard_emblem(ctx) -> None:
    """Earn player health once the holder has survived long enough.

    Only the living are dispatched PERIODIC, so reaching the time alive is
    the survival. A fight that ends earlier earns nothing: the unverified,
    conservative reading of "survives 22 seconds".
    """
    seconds = ctx.number("SurviveSeconds")
    if seconds <= 0 or ctx.sim.t < seconds:
        return
    if _item_once(ctx, "vanguard_emblem"):
        ctx.sim.player_health_earned[ctx.source.team] += int(ctx.number("PlayerHealth"))

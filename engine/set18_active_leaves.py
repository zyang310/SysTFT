"""Selected native Ornn/Teemo/Krug active leaves (doc 99 entry 161.56).

Whole IDs remain partial. Geometry, snapshots and instantaneous packet ordering
are declared principal-model conventions; magnitudes are source parameters.
"""

import math

from engine.abilities import _damage
from engine.effects import register
from engine.hexgrid import cone, distance
from engine.schema import STAR_LEVELS
from engine.set18_gnar import _move

_TABLES = {
    "ability_DA_18_Ornn": ("Shield", "Damage"),
    "ability_DA_18_Teemo": ("Damage", "GiantDamage"),
    "ability_DA_Krug18": ("BonusHealth", "Damage"),
}
_SCALARS = {
    "ability_DA_18_Ornn": ("ShieldDuration",),
    "ability_DA_18_Teemo": ("Clusters", "NearestEnemies"),
    "ability_DA_Krug18": ("RollMaxHealthFraction",),
}


def _finite_nonnegative(value):
    try:
        return type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def _validate(ctx):
    effect = ctx.source.champion.ability.effect_id
    for key in _TABLES[effect] + _SCALARS[effect]:
        raw = ctx.params.get(key)
        table = key in _TABLES[effect]
        shape = isinstance(raw, (tuple, list)) and len(raw) == STAR_LEVELS
        values = raw if table and shape else (raw,)
        valid = shape if table else not isinstance(raw, (tuple, list))
        valid = valid and all(_finite_nonnegative(v) for v in values)
        if key in ("Clusters", "NearestEnemies"):
            valid = valid and raw > 0 and int(raw) == raw
        if not valid:
            raise ValueError(f"active leaf source contract invalid: {effect} {key}")
    return True


def _source(ctx):
    u = ctx.source
    return (
        u.alive
        and u.current_hp > 0
        and u.position in ctx.sim.board
        and ctx.sim.by_uid.get(u.uid) is u
    )


def _enemy(ctx, target, *, primary=False):
    return (
        target is not None
        and target.alive
        and target.current_hp > 0
        and target.team != ctx.source.team
        and target.position in ctx.sim.board
        and ctx.sim.by_uid.get(target.uid) is target
        and (not primary or not target.is_untargetable)
    )


@register("ability_DA_18_Ornn")
def ornn(ctx):
    if not _source(ctx) or not _enemy(ctx, ctx.target, primary=True):
        return
    if not _validate(ctx):
        return
    source, target = ctx.source, ctx.target
    stats = source.derived_stats()
    ap = stats.ability_power_multiplier
    damage, shield = ctx.number("Damage") * ap, ctx.number("Shield") * ap
    duration = ctx.number("ShieldDuration")
    origin = source.position
    extent = max(stats.attack_range, distance(origin, target.position))
    cells = set(cone(origin, target.position, extent))
    cohort = sorted(
        (
            u
            for u in ctx.sim.enemies_of(source)
            if _enemy(ctx, u) and u.position in cells
        ),
        key=lambda u: (distance(origin, u.position), u.uid),
    )
    ctx.sim.apply_shield(source, shield, duration=duration, source_label="ornn_shield")
    for recipient in cohort:
        _damage(ctx, recipient, damage, label="ornn_cone")


@register("ability_DA_18_Teemo")
def teemo(ctx):
    if not _source(ctx) or not _enemy(ctx, ctx.target, primary=True):
        return
    if not _validate(ctx):
        return
    source, primary = ctx.source, ctx.target
    ap = source.derived_stats().ability_power_multiplier
    small, giant = ctx.number("Damage") * ap, ctx.number("GiantDamage") * ap
    clusters, nearest = int(ctx.number("Clusters")), int(ctx.number("NearestEnemies"))
    origin = source.position
    cohort = sorted(
        (u for u in ctx.sim.enemies_of(source) if _enemy(ctx, u)),
        key=lambda u: (distance(origin, u.position), u.uid),
    )[:nearest]
    for _ in range(clusters):
        for recipient in cohort:
            _damage(ctx, recipient, small, label="teemo_cluster")
    _damage(ctx, primary, giant, label="teemo_giant")


@register("ability_DA_Krug18")
def krug(ctx):
    from engine.set18_rift_principals import krug_cast
    if 'KrugNative' in ctx.params:
        return krug_cast(ctx)
    if not _source(ctx) or not _enemy(ctx, ctx.target, primary=True):
        return
    if not _validate(ctx):
        return
    sim, source, target = ctx.sim, ctx.source, ctx.target
    stats = source.derived_stats()
    growth = ctx.number("BonusHealth") * stats.ability_power_multiplier
    ad_damage = ctx.number("Damage") / 100 * stats.attack_damage
    hp_fraction = ctx.number("RollMaxHealthFraction")
    origin = source.position
    source.add_combat_health(growth)
    damage = ad_damage + hp_fraction * source.derived_stats().max_health
    if not _enemy(ctx, target):
        return
    if source.alive and not source.is_rooted:
        occupied = sim.occupied
        choices = [
            h
            for h in sim.board.neighbors(target.position)
            if h not in occupied or h == origin
        ]
        if choices:
            destination = min(choices, key=lambda h: (distance(origin, h), h.q, h.r))
            _move(sim, source, destination, "krug_roll")
    _damage(ctx, target, damage, kind="physical", label="krug_roll")

"""Elder cleave + native whole-ability entry, and Bramble death-leap/AD-frenzy leaves."""

import math

from engine.abilities import _damage
from engine.effects import (
    EffectTrigger,
    register,
    register_cast_admission,
    register_native_cast,
)
from engine.hexgrid import distance
from engine.schema import STAR_LEVELS
from engine.set18_gnar import _move
from engine.stats import StatBonuses
from engine.unit import StatusEffect


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def _contract(ctx):
    elder = ctx.source.champion.ability.effect_id == "ability_DA_18_ElderDragon"
    tables = ("AttackAoERatio",) if elder else ("LeapDamage", "BonusAttackDamage")
    for key in tables:
        value = ctx.params.get(key)
        if (
            not isinstance(value, (tuple, list))
            or len(value) != STAR_LEVELS
            or not all(_finite(v) for v in value)
        ):
            raise ValueError(
                "Elder/Bramble complete finite source contract required: " + key
            )
    if not elder:
        value = ctx.params.get("Duration")
        if not _finite(value) or value <= 0:
            raise ValueError("Elder/Bramble positive source contract duration required")


def _source(ctx):
    source = ctx.source
    return (
        source.alive
        and source.current_hp > 0
        and source.position in ctx.sim.board
        and ctx.sim.by_uid.get(source.uid) is source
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


@register("ability_DA_18_ElderDragon", EffectTrigger.ON_ATTACK_PREPARE)
def elder_attack(ctx):
    from engine.combat import AttackPayload, DamageType

    if not _source(ctx) or not _enemy(ctx, ctx.target, primary=True):
        return None
    _contract(ctx)
    source, primary, sim = ctx.source, ctx.target, ctx.sim
    stats = source.derived_stats()
    raw, critical_multiplier = stats.attack_damage, stats.crit_damage
    fraction = ctx.number("AttackAoERatio")
    adjacent = set(sim.board.neighbors(primary.position))
    cohort = tuple(
        sorted(
            (
                u
                for u in sim.enemies_of(source)
                if u is not primary and _enemy(ctx, u) and u.position in adjacent
            ),
            key=lambda u: u.uid,
        )
    )

    def cleave(hit):
        amount = raw * fraction * (critical_multiplier if hit.is_crit else 1)
        for target in cohort:
            if target.alive and target.current_hp > 0:
                _damage(
                    ctx,
                    target,
                    amount,
                    kind="physical",
                    label="elder_cleave",
                    is_crit=hit.is_crit,
                    can_crit=False,
                )

    return AttackPayload(
        raw,
        DamageType.PHYSICAL,
        "auto",
        cleave,
        is_replacement=False,
        on_hit_requires_living_target=False,
    )


def _elder_native_admitted(sim, source):
    from engine.set18_elder_native import admitted

    return admitted(sim, source)


# The native active is an opted-in primary: only data carrying the compiled
# ElderNative contract casts it; other data keeps the legacy cleave primary and
# no-cast behaviour (doc 99 entry 161.80).
register_cast_admission("ability_DA_18_ElderDragon")(_elder_native_admitted)


@register_native_cast("ability_DA_18_ElderDragon", "ElderNative")
def elder_cast(ctx):
    from engine.set18_elder_native import cast

    cast(ctx)


@register("ability_DA_18_ElderDragon", EffectTrigger.ON_DEATH, secondary=True)
def elder_died(ctx):
    from engine.set18_elder_native import died

    died(ctx)


@register("ability_DA_Brambleback18", EffectTrigger.ON_ENEMY_DEATH)
def bramble_enemy_death(ctx):
    from engine.set18_bramble_native import bramble_enemy_death as native
    if native(ctx):
        return
    if ctx.enemy_death_target_match is not True or not _source(ctx):
        return
    _contract(ctx)
    sim, source = ctx.sim, ctx.source
    ad_damage = source.derived_stats().attack_damage * ctx.number("LeapDamage") / 100
    target = sim._select_target(source)
    if not _enemy(ctx, target, primary=True):
        return
    source.target_uid = target.uid
    origin = source.position
    if not source.is_rooted:
        occupied = sim.occupied
        choices = [
            cell
            for cell in sim.board.neighbors(target.position)
            if cell not in occupied or cell == origin
        ]
        if choices:
            landing = min(
                choices, key=lambda cell: (distance(origin, cell), cell.q, cell.r)
            )
            _move(sim, source, landing, "bramble_leap")
    if not _enemy(ctx, target, primary=True):
        return
    _damage(ctx, target, ad_damage, kind="physical", label="bramble_leap")


@register("ability_DA_Brambleback18")
def bramble_frenzy(ctx):
    from engine.set18_bramble_native import bramble_cast as native
    if native(ctx):
        return
    if not _source(ctx) or not _enemy(ctx, ctx.target, primary=True):
        return
    _contract(ctx)
    source = ctx.source
    source.status_effects = [
        status
        for status in source.status_effects
        if not (status.source == "bramble_frenzy" and status.provider_uid == source.uid)
    ]
    source._invalidate()
    source.add_status(
        StatusEffect(
            "bramble_frenzy",
            remaining=ctx.number("Duration"),
            bonuses=StatBonuses({"attack_damage_pct": ctx.number("BonusAttackDamage")}),
            provider_uid=source.uid,
        )
    )

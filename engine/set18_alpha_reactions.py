"""Owned Alpha packet-only principal leaves, with missing payloads retained (161.58)."""

import math

from engine.effects import EffectTrigger, register
from engine.stats import StatBonuses
from engine.unit import StatusEffect


def _source(ctx):
    source = ctx.source
    return (
        source.alive
        and source.current_hp > 0
        and not source.is_summon
        and source.alpha_active
        and source.position in ctx.sim.board
        and ctx.sim.by_uid.get(source.uid) is source
    )


def _enemy(ctx, *, surviving):
    target = ctx.target
    return (
        target is not None
        and target.team != ctx.source.team
        and target.position in ctx.sim.board
        and ctx.sim.by_uid.get(target.uid) is target
        and (not surviving or (target.alive and target.current_hp > 0))
    )


def _scalar(ctx, key, *, fraction=False):
    value = ctx.params.get(key)
    try:
        valid = (
            type(value) in (int, float)
            and math.isfinite(value)
            and value > 0
            and (not fraction or value <= 1)
        )
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError("complete finite Alpha source contract required: " + key)
    return float(value)


@register("ability_DA_18_ElderDragon", EffectTrigger.ON_HIT, secondary=True)
def elder_execute(ctx):
    if not _source(ctx) or not ctx.trigger_effects or not _enemy(ctx, surviving=True):
        return
    fraction = _scalar(ctx, "TraitExecuteThreshold", fraction=True)
    if (
        ctx.amount > 0
        and ctx.target.current_hp < fraction * ctx.target.derived_stats().max_health
    ):
        ctx.sim.execute(ctx.source, ctx.target, source_label="elder_alpha_execute")


@register("ability_DA_CrimsonRaptor18", EffectTrigger.ON_HIT, secondary=True)
def mama_orange(ctx):
    if 'MamaNative' in ctx.params:
        return
    from engine.combat import DamageType

    if not _source(ctx) or not ctx.trigger_effects or not _enemy(ctx, surviving=True):
        return
    reduction = _scalar(ctx, "ArmorReduc")
    if ctx.amount > 0 and ctx.damage_type is DamageType.PHYSICAL:
        ctx.target.add_status(
            StatusEffect(
                "mama_orange",
                remaining=None,
                provider_uid=ctx.source.uid,
                bonuses=StatBonuses({"armor": -reduction}),
            )
        )


@register("ability_DA_Brambleback18", EffectTrigger.ON_HIT, secondary=True)
def bramble_red_heal(ctx):
    from engine.set18_bramble_native import red_buff
    if red_buff(ctx):
        return
    if (
        not _source(ctx)
        or not ctx.trigger_effects
        or ctx.is_attack is not True
        or not _enemy(ctx, surviving=False)
    ):
        return
    fraction = _scalar(ctx, "TraitMaxHealthHeal", fraction=True)
    ctx.sim.heal(
        ctx.source,
        ctx.source.derived_stats().max_health * fraction,
        source_label="bramble_red_heal",
    )

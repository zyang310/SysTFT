"""Aphelios's scheduled spell packets (doc 99 entry 161.30)."""

import math

from engine.abilities import _ad, _ap, _damage
from engine.effects import register


@register("ability_DA_18_Aphelios")
def aphelios(ctx) -> None:
    source, target = ctx.source, ctx.target
    if (not source.alive or source.position is None or target is None
            or not target.alive or target.is_untargetable or target.position is None
            or target.team == source.team or ctx.sim.by_uid.get(target.uid) is not target):
        return
    duration = ctx.number("Duration")
    base_swipes = max(0, int(ctx.number("Swipes")))
    if duration <= 0 or base_swipes <= 0:
        return
    # The source's AS formula is explicit; capped/slowed effective bonus AS
    # and rounding down completed increments are the named engine convention.
    base_as = source.champion.stats.attack_speed
    bonus_as = max(0.0, source.derived_stats().attack_speed / base_as - 1) if base_as > 0 else 0
    step = ctx.number("BonusAttackSpeedPerSwipe")
    extra = math.floor(round(bonus_as / step, 9)) if step > 0 else 0
    swipes = base_swipes + extra
    swipe = _ad(ctx, "SwipeDamage")
    blast = _ad(ctx, "BlastDamage") + _ap(ctx, "APBlastDamage")
    radius = max(0, int(ctx.number("AoEHexRange")))

    def hit() -> None:
        if source.alive:
            _damage(ctx, target, swipe, kind="physical", label="aphelios_swipe")

    def release() -> None:
        if not source.alive or target.position is None:
            return
        recipients = ctx.sim.units_within(target.position, radius, team=1 - source.team)
        if not recipients:
            return
        share = blast / len(recipients)
        for recipient in recipients:
            if not source.alive:
                break
            _damage(ctx, recipient, share, kind="physical", label="aphelios_blast")

    for index in range(1, swipes + 1):
        ctx.sim.schedule_effect(duration * index / swipes, hit)
    # At the shared final deadline the last swipe runs before the blast.
    ctx.sim.schedule_effect(duration, release)

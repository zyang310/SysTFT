"""Lillia's damage-sensitive Sleep and Sett's threshold (doc 99 entry 161.31)."""

from engine.abilities import _ad, _ap, _damage, _hp
from engine.effects import EffectTrigger, register
from engine.hexgrid import cone, distance


@register("ability_DA_18_Lillia")
def lillia(ctx) -> None:
    source = ctx.source
    if not source.alive or source.position is None:
        return
    heal, damage = _ap(ctx, "Heal"), _ap(ctx, "Damage")
    count = max(0, int(ctx.number("NumEnemiesToFireAt")))
    duration = ctx.number("SleepDuration")
    threshold, wake_share = ctx.number("DamageNeededToAwaken"), ctx.number("WakeupDamage")
    ctx.sim.heal(source, heal, source_label="lillia_heal")
    recipients = sorted(
        (enemy for enemy in ctx.sim.targetable_enemies_of(source)
         if enemy.position is not None and enemy.team == 1 - source.team
         and ctx.sim.by_uid.get(enemy.uid) is enemy),
        key=lambda enemy: (distance(source.position, enemy.position), enemy.uid),
    )[:count]
    for recipient in recipients:
        if not source.alive:
            break
        _damage(ctx, recipient, damage, label="lillia_lullaby")
        if source.alive and recipient.alive:
            def wake(target=recipient):
                _damage(ctx, target, target.derived_stats().max_health * wake_share,
                        label="lillia_wake")

            ctx.sim.apply_sleep(source, recipient, duration, threshold, wake,
                                source_label="lillia_sleep")


@register("ability_DA_18_Sett")
def sett(ctx) -> None:
    source, target = ctx.source, ctx.target
    if (not source.alive or source.position is None or target is None
            or not target.alive or target.is_untargetable or target.position is None
            or target.team != 1 - source.team or ctx.sim.by_uid.get(target.uid) is not target):
        return
    heal = _ap(ctx, "Heal") + _hp(ctx, "HealHPPercent")
    damage = _ad(ctx, "Damage") + _hp(ctx, "DamageHPPercent")
    length = max(source.derived_stats().attack_range, distance(source.position, target.position))
    hexes = set(cone(source.position, target.position, length))
    recipients = sorted((enemy for enemy in ctx.sim.enemies_of(source) if enemy.position in hexes),
                        key=lambda enemy: (distance(source.position, enemy.position), enemy.uid))
    ctx.sim.heal(source, heal, source_label="sett_heal")
    for recipient in recipients:
        if not source.alive:
            break
        _damage(ctx, recipient, damage, kind="physical", label="sett_haymaker")


@register("ability_DA_18_Sett", EffectTrigger.ON_DAMAGED)
def sett_threshold(ctx) -> None:
    from engine.combat import EventKind

    source = ctx.source
    # ON_DAMAGED runs before death settlement; alive alone admits lethal hits.
    if not source.alive or source.current_hp <= 0:
        return
    used = ctx.sim.__dict__.setdefault("_sett_thresholds", set())
    if source.uid in used or source.health_fraction >= ctx.number("ManaHPThreshold"):
        return
    used.add(source.uid)
    amount = max(0.0, ctx.number("ManaGrant"))
    if amount <= 0:
        return
    source.current_mana += amount
    ctx.sim.log.add(ctx.sim.t, ctx.sim.tick_index, EventKind.MANA, source,
                    amount=amount, total=source.current_mana, reason="sett_threshold")

"""Maokai's packet thresholds, death saplings and active (doc 99 entry 161.33)."""

from engine.abilities import _ap, _damage, _hp
from engine.effects import EffectTrigger, register
from engine.hexgrid import distance


def _present(ctx, *, dead=False):
    source = ctx.source
    return (ctx.sim.by_uid.get(source.uid) is source and source.position is not None
            and (not source.alive if dead else source.alive and source.current_hp > 0))


def _release(ctx, count, label):
    if count <= 0:
        return
    source = ctx.source
    recipients = sorted(
        (enemy for enemy in ctx.sim.targetable_enemies_of(source)
         if enemy.position is not None and enemy.team == 1 - source.team
         and ctx.sim.by_uid.get(enemy.uid) is enemy),
        key=lambda enemy: (distance(source.position, enemy.position), enemy.uid),
    )
    if not recipients:
        return
    amount = _hp(ctx, "SaplingDamage")
    # Snapshot the entire release before callbacks; dead recipients simply skip.
    packets = [recipients[i % len(recipients)] for i in range(count)]
    for enemy in packets:
        _damage(ctx, enemy, amount, label=label)


@register("ability_DA_18_Maokai", EffectTrigger.ON_DAMAGED)
def maokai_blocked(ctx) -> None:
    if not _present(ctx):
        return
    threshold = ctx.number("DamageMitigatedPerSapling")
    if threshold <= 0:
        return
    balances = ctx.sim.__dict__.setdefault("_maokai_blocked", {})
    uid = ctx.source.uid
    total = balances.get(uid, 0.0) + max(0.0, ctx.damage_blocked)
    count = int(total // threshold)
    balances[uid] = total - count * threshold
    _release(ctx, count, "maokai_sapling")


@register("ability_DA_18_Maokai", EffectTrigger.ON_DEATH)
def maokai_death(ctx) -> None:
    if not _present(ctx, dead=True):
        return
    released = ctx.sim.__dict__.setdefault("_maokai_deaths", set())
    if ctx.source.uid in released:
        return
    released.add(ctx.source.uid)
    _release(ctx, max(0, int(ctx.number("SaplingsonDeath"))), "maokai_death_sapling")


@register("ability_DA_18_Maokai")
def maokai(ctx) -> None:
    source, target = ctx.source, ctx.target
    if (not _present(ctx) or target is None or not target.alive or target.is_untargetable
            or target.position is None or target.team != 1 - source.team
            or ctx.sim.by_uid.get(target.uid) is not target):
        return
    damage, heal = _hp(ctx, "ActiveDamage"), _ap(ctx, "Heal")
    missing_share = ctx.number("ActiveMissingHealthHeal")
    _damage(ctx, target, damage, label="maokai_active")
    if source.alive and source.current_hp > 0:
        missing = max(0.0, source.derived_stats().max_health - source.current_hp)
        ctx.sim.heal(source, heal + missing * missing_share, source_label="maokai_heal")

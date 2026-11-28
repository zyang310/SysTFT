"""Morgana's caster-owned curses and fixed timed zone (doc 99 entry 161.31)."""

from engine.abilities import _ap, _damage
from engine.effects import EffectTrigger, register
from engine.hexgrid import distance
from engine.stats import StatBonuses
from engine.unit import StatusEffect


@register('ability_DA_18_Morgana', EffectTrigger.ON_COMBAT_START)
def morgana_start(ctx) -> None:
    source = ctx.source
    if not source.alive:
        return
    owned = ctx.sim.__dict__.setdefault('_morgana_omnivamp', {})
    if source.uid in owned:
        return
    status = StatusEffect('morgana_omnivamp', bonuses=StatBonuses({'omnivamp': ctx.number('Omnivamp')}))
    source.add_status(status)
    owned[source.uid] = status


def _curse_count(sim, source_uid, target_uid, when, *, pulse=False):
    # Retain expired records: coarse catch-up still queries logical deadlines.
    records = sim.__dict__.get('_morgana_curses', {}).get(source_uid, {}).get(target_uid, ())
    return sum(start <= when and (when <= end if pulse else when < end)
               for start, end in records)


@register('ability_DA_18_Morgana')
def morgana(ctx) -> None:
    source, primary = ctx.source, ctx.target
    if (not source.alive or source.position is None or primary is None
            or not primary.alive or primary.is_untargetable or primary.position is None
            or primary.team == source.team or ctx.sim.by_uid.get(primary.uid) is not primary):
        return
    duration, count = ctx.number('SpellDuration'), int(ctx.number('NumEnemiesCursed'))
    if duration <= 0 or count <= 0:
        return
    anchor = primary.position
    selected = sorted((enemy for enemy in ctx.sim.targetable_enemies_of(source)
                       if enemy.position is not None),
                      key=lambda enemy: (distance(source.position, enemy.position), enemy.uid))[:count]
    initial, zone, bonus = (_ap(ctx, key) for key in ('InitialDamage', 'ZoneDamage', 'CurseBonusDamage'))
    radius = max(0, int(ctx.number('HexRangeAOE')))
    start = ctx.sim.t
    curses = ctx.sim.__dict__.setdefault('_morgana_curses', {}).setdefault(source.uid, {})
    for enemy in selected:
        stacks = _curse_count(ctx.sim, source.uid, enemy.uid, start)
        _damage(ctx, enemy, initial + stacks * bonus, label='morgana_initial')
        if enemy.alive:
            curses.setdefault(enemy.uid, []).append((start, start + duration))

    def pulse(deadline, fraction):
        recipients = ctx.sim.units_within(anchor, radius, team=1 - source.team)
        for enemy in recipients:
            stacks = _curse_count(ctx.sim, source.uid, enemy.uid, deadline, pulse=True)
            _damage(ctx, enemy, (zone + stacks * bonus) * fraction, label='morgana_zone')

    elapsed = 0.0
    while elapsed < duration:
        fraction = min(1.0, duration - elapsed)
        elapsed += fraction
        deadline = start + elapsed
        ctx.sim.schedule_effect(elapsed, lambda when=deadline, share=fraction: pulse(when, share))

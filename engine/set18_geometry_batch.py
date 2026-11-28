"""Yunara, Ashe and current-trait Lux under explicit geometry conventions (161.32)."""

import math

from engine import set18_lux
from engine.abilities import _ad, _ap, _damage
from engine.effects import register
from engine.hexgrid import distance, line
from engine.traits import unit_traits
from engine.unit import StatusEffect


def _valid(ctx):
    source, target = ctx.source, ctx.target
    return (source.alive and source.position is not None
            and ctx.sim.by_uid.get(source.uid) is source
            and target is not None and target.alive and not target.is_untargetable
            and target.position is not None and target.team != source.team
            and ctx.sim.by_uid.get(target.uid) is target)


def _best_line(ctx):
    origin = ctx.source.position
    enemies = ctx.sim.targetable_enemies_of(ctx.source)
    candidates = []
    for endpoint in ctx.sim.board:
        if endpoint == origin:
            continue
        hexes = set(line(origin, endpoint))
        count = sum(enemy.position in hexes for enemy in enemies)
        candidates.append((-count, -distance(origin, endpoint), endpoint, hexes))
    return min(candidates, key=lambda row: row[:3])[3] if candidates else set()


def _line_targets(ctx, hexes):
    origin = ctx.source.position
    return sorted((enemy for enemy in ctx.sim.enemies_of(ctx.source) if enemy.position in hexes),
                  key=lambda enemy: (distance(origin, enemy.position), enemy.uid))


@register("ability_DA_18_Yunara")
def yunara(ctx):
    if not _valid(ctx):
        return
    source, primary = ctx.source, ctx.target
    ctx.sim.reposition(source, primary.position)
    count = max(0, int(ctx.number("NumSecondaryTargets")))
    others = sorted((enemy for enemy in ctx.sim.targetable_enemies_of(source)
                     if enemy is not primary and enemy.position is not None),
                    key=lambda enemy: (distance(primary.position, enemy.position), enemy.uid))[:count]
    amount = _ad(ctx, "Damage") + _ap(ctx, "APDamage")
    packets = [(primary, amount, "yunara_orb")]
    packets.extend((enemy, amount * ctx.number("SecondaryDamage"), "yunara_split") for enemy in others)
    for enemy, damage, label in packets:
        _damage(ctx, enemy, damage, kind="physical", label=label)


def _remove_slow(unit, status):
    unit.status_effects = [effect for effect in unit.status_effects if effect is not status]
    unit._invalidate()


def _ashe_trail(ctx, hexes, duration, base, hp_fraction, slow):
    sim, source = ctx.sim, ctx.source
    team, end = 1 - source.team, sim.t + duration
    owned = {}

    def sync_slow():
        members = {unit.uid: unit for unit in sim.living(team)
                   if unit.position in hexes} if sim.t < end else {}
        for uid, (unit, status) in list(owned.items()):
            if uid not in members or not any(effect is status for effect in unit.status_effects):
                _remove_slow(unit, status)
                del owned[uid]
        if slow <= 0:
            return
        for uid, unit in members.items():
            if uid not in owned:
                status = StatusEffect("ashe_trail_slow", end - sim.t, attack_speed_slow=slow)
                sim.apply_status(unit, status)
                owned[uid] = (unit, status)

    def pulse(fraction):
        sync_slow()
        targets = sorted((unit for unit in sim.living(team) if unit.position in hexes),
                         key=lambda unit: unit.uid)
        packets = [(unit, (base + unit.derived_stats().max_health * hp_fraction) * fraction)
                   for unit in targets]
        for unit, amount in packets:
            _damage(ctx, unit, amount, kind="physical", label="ashe_trail")

    sync_slow()
    tick = sim.config.tick_seconds
    for index in range(1, math.ceil(duration / tick) + 1):
        sim.schedule_effect(min(duration, index * tick), sync_slow)
    elapsed = 0.0
    while elapsed < duration:
        fraction = min(1.0, duration - elapsed)
        elapsed += fraction
        sim.schedule_effect(elapsed, lambda share=fraction: pulse(share))


@register("ability_DA_18_Ashe")
def ashe(ctx):
    if not _valid(ctx):
        return
    hexes = _best_line(ctx)
    targets = _line_targets(ctx, hexes)
    amount = _ad(ctx, "Damage")
    reduction, minimum = ctx.number("DamageFalloffPerEnemy"), ctx.number("MinDamagePercent")
    packets = [(enemy, amount * max(minimum, 1 - index * reduction))
               for index, enemy in enumerate(targets)]
    duration = ctx.number("TrailDuration")
    base = _ad(ctx, "RiftDamage") + _ap(ctx, "APRiftDamage")
    hp_fraction, slow = ctx.number("RiftMaxHealthDamage"), ctx.number("ChillPercent")
    for enemy, damage in packets:
        _damage(ctx, enemy, damage, kind="physical", label="ashe_arrow")
    if duration > 0:
        _ashe_trail(ctx, hexes, duration, base, hp_fraction, slow)


@register("ability_DA_Lux18_Base")
def lux(ctx):
    if not _valid(ctx):
        return
    targets = _line_targets(ctx, _best_line(ctx))
    amount, reduction = _ap(ctx, "Damage"), ctx.number("DamageReductionPerUnit")
    factors = set18_lux.damage_factors(ctx, len(targets), reduction)
    packets = [(enemy, amount * factor) for enemy, factor in zip(targets, factors, strict=True)]
    set18_lux.on_cast(ctx)
    traits = unit_traits(ctx.source)
    allies = sorted((unit for unit in ctx.sim.allies_of(ctx.source)
                     if traits.intersection(unit_traits(unit))), key=lambda unit: unit.uid)
    mana = _ap(ctx, "ManaGrant")
    for ally in allies:
        ctx.sim.grant_mana(ally, mana, reason="lux_shared_trait")
    for enemy, damage in packets:
        _damage(ctx, enemy, damage, label="lux_laser")

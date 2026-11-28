"""Immediate Set 18 physical and area casts (doc 99 entry 161.30).

Geometry, snapshots and packet ordering are explicit simulator conventions.
All ability magnitudes come from the shipped AD-form champion parameters.
"""

from engine.abilities import _ad, _ap, _damage, _hp
from engine.effects import register
from engine.hexgrid import _extend, cone, distance, line


def _valid_context(ctx) -> bool:
    source, target = ctx.source, ctx.target
    return (source.alive and source.position is not None
            and target is not None and target.alive and not target.is_untargetable
            and target.position is not None and target.team != source.team
            and ctx.sim.by_uid.get(target.uid) is target)


def _occupants(ctx, hexes):
    """Snapshot living area occupants, including hidden units, in impact order."""
    return sorted((unit for unit in ctx.sim.enemies_of(ctx.source)
                   if unit.position in hexes),
                  key=lambda unit: (distance(ctx.source.position, unit.position), unit.uid))


def _target_line(ctx, *, maximize=False):
    """Board-bounded ray, or best discrete line containing the passed target."""
    origin, toward = ctx.source.position, ctx.target.position
    if not maximize:
        length = max(distance(origin, hex_) for hex_ in ctx.sim.board)
        return {hex_ for hex_ in line(origin, _extend(origin, toward, length))
                if hex_ in ctx.sim.board}
    targetable = ctx.sim.targetable_enemies_of(ctx.source)
    candidates = []
    for endpoint in ctx.sim.board:
        hexes = set(line(origin, endpoint))
        if toward in hexes:
            count = sum(unit.position in hexes for unit in targetable)
            candidates.append((-count, -distance(origin, endpoint), endpoint, hexes))
    return min(candidates, key=lambda candidate: candidate[:3])[3] if candidates else set()


@register("ability_DA_18_Akali_AD")
def akali(ctx) -> None:
    """The AD-form volley includes its existing-Burning bonus in one packet."""
    if not _valid_context(ctx):
        return
    burns = [*ctx.sim.burns.values(), *ctx.sim.stacking_burns.values()]
    burning = any(burn.target_uid == ctx.target.uid and burn.remaining > 0
                  and burn.pct_max_hp_per_tick > 0 for burn in burns)
    amount = _ad(ctx, "Damage") + _ap(ctx, "APDamage")
    if burning:
        amount += _ad(ctx, "BonusDamage")
    _damage(ctx, ctx.target, amount, kind="physical", label="akali_kunai")


@register("ability_DA_KogMaw18_AD")
def kogmaw(ctx) -> None:
    """Snapshot the primary and one caster-nearest enemy for AD-form acid."""
    if not _valid_context(ctx):
        return
    targets = [ctx.target]
    others = [unit for unit in ctx.sim.targetable_enemies_of(ctx.source)
              if unit is not ctx.target and unit.position is not None]
    if others:
        targets.append(min(others, key=lambda unit: (
            distance(ctx.source.position, unit.position), unit.uid)))
    amount = _ad(ctx, "Damage") + _ap(ctx, "APDamage")
    packets = [(target, amount * (ctx.number("LowHealthDamage")
                if target.current_hp < target.derived_stats().max_health * ctx.number("ADBonusDamageThreshold")
                else 1)) for target in targets]
    for target, damage in packets:
        _damage(ctx, target, damage, kind="physical", label="kogmaw_acid")


@register("ability_DA_18_Varus")
def varus(ctx) -> None:
    """Best through-target discrete line with linear per-recipient falloff."""
    if not _valid_context(ctx):
        return
    targets = _occupants(ctx, _target_line(ctx, maximize=True))
    amount = _ad(ctx, "Damage") + _ap(ctx, "APDamage")
    reduction, minimum = ctx.number("DamageReductionPerHit"), ctx.number("MinDamagePercent")
    for index, target in enumerate(targets):
        _damage(ctx, target, amount * max(minimum, 1 - index * reduction),
                kind="physical", label="varus_arrow")


@register("ability_DA_18_Sejuani")
def sejuani(ctx) -> None:
    """Shield, then independently resolve a finite cone and a full target ray."""
    if not _valid_context(ctx):
        return
    source, target = ctx.source, ctx.target
    length = max(source.derived_stats().attack_range, distance(source.position, target.position))
    cone_targets = _occupants(ctx, set(cone(source.position, target.position, length)))
    line_targets = _occupants(ctx, _target_line(ctx))
    cone_damage, line_damage = _ap(ctx, "ConeDamage"), _ap(ctx, "LineDamage")
    shield = _ap(ctx, "Shield") + _hp(ctx, "ShieldHPPercent")
    ctx.sim.apply_shield(source, shield, duration=ctx.number("ShieldDuration"),
                         source_label="sejuani_shield")
    for recipient in cone_targets:
        _damage(ctx, recipient, cone_damage, label="sejuani_cone")
    for recipient in line_targets:
        _damage(ctx, recipient, line_damage, label="sejuani_line")

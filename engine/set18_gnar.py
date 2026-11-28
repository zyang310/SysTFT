"""Selected native Rage/Small/Mega Gnar model (doc 99 entry 161.53).

Form, retained base stats, instant geometry, native HP delta and throw/remove
semantics are explicit model conventions. Every magnitude comes from data.
"""

import math
from dataclasses import dataclass

from engine.abilities import _damage
from engine.effects import EffectTrigger, register
from engine.hexgrid import distance, line
from engine.stats import StatBonuses
from engine.unit import StatusEffect

_REQUIRED = (
    "LeapDamage",
    "ResistanceReduction",
    "TransformHealth",
    "Damage",
    "SecondaryDamage",
    "TransformSearchRadius",
    "TransformHexRadius",
    "StunDuration",
)


@dataclass
class GnarState:
    mega: bool = False


def _state(ctx):
    return ctx.sim.__dict__.setdefault("_gnar_states", {}).setdefault(
        ctx.source.uid, GnarState()
    )


def _valid(ctx):
    u = ctx.source
    return (
        u.alive
        and u.current_hp > 0
        and u.position is not None
        and ctx.sim.by_uid.get(u.uid) is u
        and u.position in ctx.sim.board
    )


def _enemy(ctx, unit, *, targetable=False):
    return (
        unit is not None
        and unit.alive
        and unit.current_hp > 0
        and unit.team != ctx.source.team
        and unit.position is not None
        and ctx.sim.by_uid.get(unit.uid) is unit
        and (not targetable or not unit.is_untargetable)
    )


def _validate(ctx):
    if ctx.source._resource_policy is None:
        raise ValueError("Gnar requires its declared Rage resource contract")
    from engine.schema import STAR_LEVELS

    for key in _REQUIRED:
        if key not in ctx.params:
            raise ValueError(f"missing Gnar {key}")
        values = ctx.params[key]
        if type(values) in (list, tuple):
            if len(values) != STAR_LEVELS:
                raise ValueError(f"invalid Gnar {key} star array")
        else:
            values = (values,)
        for value in values:
            try:
                valid = (
                    type(value) in (int, float)
                    and math.isfinite(value)
                    and value >= 0
                    and (
                        key not in ("TransformSearchRadius", "TransformHexRadius")
                        or int(value) == value
                    )
                )
            except (ValueError, OverflowError):
                valid = False
            if not valid:
                raise ValueError(f"invalid Gnar {key}")


@register("ability_DA_18_GnarSmall", EffectTrigger.ON_COMBAT_START)
def start(ctx):
    _validate(ctx)
    ctx.sim.__dict__.setdefault("_gnar_states", {})[ctx.source.uid] = GnarState()


def _move(sim, unit, destination, label):
    if destination == unit.position:
        return
    from engine.combat import EventKind

    old = unit.position
    unit.position = destination
    sim.log.add(
        sim.t,
        sim.tick_index,
        EventKind.MOVE,
        unit,
        **{"from": str(old), "to": str(destination), "via": label},
    )


def _transform(ctx, state):
    sim, source = ctx.sim, ctx.source
    # Commit before HP/packet callbacks: another cast already sees Mega.
    state.mega = True
    source.add_combat_health(ctx.number("TransformHealth"))
    origin = source.position
    radius = ctx.number("TransformHexRadius")
    living = [u for u in sim.enemies_of(source) if _enemy(ctx, u)]
    centers = [
        u
        for u in living
        if not u.is_untargetable
        and distance(origin, u.position) <= ctx.number("TransformSearchRadius")
    ]
    if centers and not source.is_rooted:
        center = min(
            centers,
            key=lambda u: (
                -sum(distance(u.position, v.position) <= radius for v in living),
                distance(origin, u.position),
                u.uid,
            ),
        )
        free = [h for h in sim.board if h not in sim.occupied or h == origin]
        if free:
            landing = min(
                free,
                key=lambda h: (
                    distance(center.position, h),
                    distance(origin, h),
                    h.q,
                    h.r,
                ),
            )
            _move(sim, source, landing, "gnar_transform")
    recipients = sorted(
        (u for u in living if distance(source.position, u.position) <= radius),
        key=lambda u: u.uid,
    )
    stats = source.derived_stats()
    damage = stats.attack_damage * ctx.number("LeapDamage") / 100
    reduction = stats.ability_power_multiplier * ctx.number("ResistanceReduction")
    duration = ctx.number("StunDuration")
    for target in recipients:
        _damage(ctx, target, damage, kind="physical", label="gnar_transform")
        if target.alive:
            sim.apply_status(
                target,
                StatusEffect(
                    f"gnar_resistance:{source.uid}",
                    bonuses=StatBonuses(
                        {"armor": -reduction, "magic_resist": -reduction}
                    ),
                ),
            )
            if duration > 0:
                sim.apply_stun(target, duration, source_label="gnar_transform_stun")


def _throw(ctx):
    sim, source, grabbed = ctx.sim, ctx.source, ctx.target
    if not _enemy(ctx, grabbed, targetable=True):
        return
    living = [u for u in sim.enemies_of(source) if _enemy(ctx, u)]
    if len(living) == 1:
        # Native alive->dead transition, no fake damage or off-board live body.
        sim.execute(source, grabbed, source_label="gnar_off_battlefield")
        return
    endpoints = [u for u in living if u is not grabbed and not u.is_untargetable]
    stats = source.derived_stats()
    damage = stats.attack_damage * ctx.number("Damage") / 100
    if not endpoints:
        _damage(ctx, grabbed, damage, kind="physical", label="gnar_throw")
        return
    endpoint = min(
        endpoints, key=lambda u: (-distance(source.position, u.position), u.uid)
    )
    origin = grabbed.position
    landing = origin
    if not grabbed.is_rooted and not grabbed.is_cc_immune:
        free = [h for h in sim.board if h not in sim.occupied or h == origin]
        if free:
            landing = min(
                free,
                key=lambda h: (
                    distance(endpoint.position, h),
                    distance(origin, h),
                    h.q,
                    h.r,
                ),
            )
    path = set(line(origin, landing))
    secondary = sorted(
        (u for u in living if u not in (grabbed, endpoint) and u.position in path),
        key=lambda u: (distance(origin, u.position), u.uid),
    )
    extra = stats.attack_damage * ctx.number("SecondaryDamage") / 100
    _move(sim, grabbed, landing, "gnar_throw")
    for target in (grabbed, endpoint):
        _damage(ctx, target, damage, kind="physical", label="gnar_throw")
    for target in secondary:
        _damage(ctx, target, extra, kind="physical", label="gnar_throw_path")


@register("ability_DA_18_GnarSmall")
def gnar(ctx):
    if not _valid(ctx):
        return
    _validate(ctx)
    state = _state(ctx)
    if not state.mega:
        _transform(ctx, state)
    else:
        _throw(ctx)

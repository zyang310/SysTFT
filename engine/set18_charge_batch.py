"""Ezreal cast cycles and Tristana charges (doc 99 entry 161.33)."""

from dataclasses import dataclass, field

from engine.abilities import _ad, _ap, _damage
from engine.effects import EffectTrigger, register
from engine.hexgrid import distance
from engine.set18_abilities import _combat_state
from engine.set18_geometry_batch import _best_line, _line_targets
from engine.stats import StatBonuses
from engine.unit import StatusEffect


def _valid_source(sim, source):
    return (source.alive and source.position is not None
            and sim.by_uid.get(source.uid) is source)


def _enemy(sim, source, target, *, attached=False):
    return (target is not None and target.alive and target.position is not None
            and target.team == 1 - source.team and sim.by_uid.get(target.uid) is target
            and (attached or not target.is_untargetable))


def _remove_status(source, status):
    source.status_effects = [effect for effect in source.status_effects if effect is not status]
    source._invalidate()


def _blink_away(sim, source, target):
    from engine.combat import EventKind

    if source.is_rooted:
        return
    origin = source.position
    occupied = sim.occupied
    choices = [hex_ for hex_ in sim.board if distance(origin, hex_) == 1
               and hex_ not in occupied
               and distance(hex_, target.position) > distance(origin, target.position)]
    if choices:
        source.position = min(choices, key=lambda hex_: (-distance(hex_, target.position), hex_.q, hex_.r))
        sim.log.add(sim.t, sim.tick_index, EventKind.MOVE, source,
                    to=str(source.position), via="ezreal_blink")


@dataclass
class _EzrealCycle:
    casts: int = 0
    statuses: list[StatusEffect] = field(default_factory=list)


@register("ability_DA_18_Ezreal")
def ezreal(ctx):
    sim, source = ctx.sim, ctx.source
    interval = int(ctx.number("EmpoweredCastInterval"))
    if (not _valid_source(sim, source) or not _enemy(sim, source, ctx.target)
            or interval <= 0):
        return
    state = _combat_state(ctx).setdefault(("ezreal", source.uid), _EzrealCycle())
    state.casts += 1
    if state.casts % interval == 0:
        for status in state.statuses:
            _remove_status(source, status)
        state.statuses.clear()
        damage = _ad(ctx, "EmpoweredDamage")
        reduction, floor = ctx.number("DamageReductionPerHit"), ctx.number("MinDamagePercent")
        packets = [(target, damage * max(floor, 1 - index * reduction))
                   for index, target in enumerate(_line_targets(ctx, _best_line(ctx)))]
        for target, amount in packets:
            _damage(ctx, target, amount, kind="physical", label="ezreal_blast")
        return
    damage, speed = _ad(ctx, "Damage"), _ap(ctx, "AttackSpeed")
    _blink_away(sim, source, ctx.target)
    _damage(ctx, ctx.target, damage, kind="physical", label="ezreal_shot")
    if source.alive:
        status = StatusEffect("ezreal_attack_speed", bonuses=StatBonuses({"attack_speed_pct": speed}))
        source.add_status(status)
        state.statuses.append(status)


@dataclass
class _Charge:
    target: object
    deadline: float
    damage: float
    per_attack: float
    radius: int
    status: StatusEffect
    attacks: int = 0


def _charges(sim):
    return sim.__dict__.setdefault("_tristana_charges", {})


def _repair_charge(sim, source, charge):
    if _enemy(sim, source, charge.target, attached=True):
        return charge.target
    charge.target = None
    if _valid_source(sim, source):
        selected = sim._select_target(source)
        if _enemy(sim, source, selected):
            charge.target = selected
    return charge.target


@register("ability_DA_18_Tristana")
def tristana(ctx):
    sim, source = ctx.sim, ctx.source
    duration = ctx.number("Duration")
    if (not _valid_source(sim, source) or not _enemy(sim, source, ctx.target)
            or duration <= 0):
        return
    states = _charges(sim)
    old = states.get(source.uid)
    if old is not None:
        _remove_status(source, old.status)
    diameter = max((distance(first, second) for first in sim.board for second in sim.board), default=0)
    status = StatusEffect("tristana_charge", remaining=duration, bonuses=StatBonuses({
        "attack_speed_pct": ctx.number("BaseAttackSpeed") + _ap(ctx, "AttackSpeed"),
        "attack_range": diameter}))
    source.add_status(status)
    charge = _Charge(ctx.target, sim.t + duration, _ad(ctx, "Damage"),
                     _ad(ctx, "BonusDamagePerAttack"), max(0, int(ctx.number("ExplosionHexRadius"))), status)
    states[source.uid] = charge

    def release():
        if states.get(source.uid) is not charge:
            return
        del states[source.uid]
        _remove_status(source, charge.status)
        target = _repair_charge(sim, source, charge)
        if target is None:
            return
        recipients = sorted((enemy for enemy in sim.enemies_of(source)
                             if enemy.position is not None and enemy.team == 1 - source.team
                             and sim.by_uid.get(enemy.uid) is enemy
                             and distance(target.position, enemy.position) <= charge.radius),
                            key=lambda enemy: enemy.uid)
        if not recipients:
            return
        amount = (charge.damage + charge.attacks * charge.per_attack) / len(recipients)
        for enemy in recipients:
            _damage(ctx, enemy, amount, kind="physical", label="tristana_explosion")

    sim.schedule_effect(duration, release)


@register("ability_DA_18_Tristana", EffectTrigger.ON_ATTACK_PREPARE)
def tristana_attack(ctx):
    if not _valid_source(ctx.sim, ctx.source):
        return None
    charge = _charges(ctx.sim).get(ctx.source.uid)
    if charge is not None and ctx.sim.t < charge.deadline:
        _repair_charge(ctx.sim, ctx.source, charge)
        charge.attacks += 1
    return None


@register("ability_DA_18_Tristana", EffectTrigger.PERIODIC)
def tristana_transfer(ctx):
    charge = _charges(ctx.sim).get(ctx.source.uid)
    if charge is not None and ctx.sim.t < charge.deadline:
        _repair_charge(ctx.sim, ctx.source, charge)

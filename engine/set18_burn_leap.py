"""Amumu's Burning stun and Rengar's targeted leap (doc 99 entry 161.34)."""

from engine.abilities import _ad, _ap, _damage, _hp
from engine.effects import EffectTrigger, register
from engine.hexgrid import distance


def _valid(ctx):
    source = ctx.source
    return (source.alive and source.current_hp > 0 and source.position is not None
            and ctx.sim.by_uid.get(source.uid) is source)


def _nearby(ctx, radius, *, targetable=False):
    source = ctx.source
    return sorted(
        (enemy for enemy in ctx.sim.enemies_of(source)
         if enemy.position is not None and enemy.team == 1 - source.team
         and ctx.sim.by_uid.get(enemy.uid) is enemy
         and (not targetable or not enemy.is_untargetable)
         and distance(source.position, enemy.position) <= radius),
        key=lambda enemy: enemy.uid,
    )


def _burning(sim, target):
    return any(
        burn.target_uid == target.uid and burn.remaining > 0
        and burn.pct_max_hp_per_tick > 0
        for burn in (*sim.burns.values(), *sim.stacking_burns.values())
    )


@register("ability_DA_Amumu18", EffectTrigger.ON_COMBAT_START)
def amumu_start(ctx):
    ctx.sim.__dict__.setdefault("_amumu_next_pulse", {})[ctx.source.uid] = ctx.sim.t + 1.0


@register("ability_DA_Amumu18", EffectTrigger.PERIODIC)
def amumu_pulse(ctx):
    if not _valid(ctx):
        return
    sim, source = ctx.sim, ctx.source
    deadlines = sim.__dict__.setdefault("_amumu_next_pulse", {})
    deadlines.setdefault(source.uid, 1.0)
    while deadlines[source.uid] <= sim.t + 1e-9 and _valid(ctx):
        # Commit the pulse before callbacks, including nested periodic dispatch.
        deadlines[source.uid] += 1.0
        heal = _ap(ctx, "Heal") + _hp(ctx, "HealHPPercent")
        damage = _ap(ctx, "PassiveDamage")
        recipients = _nearby(ctx, ctx.number("PassiveHexRadius"))
        sim.heal(source, heal, source_label="amumu_heal")
        for target in recipients:
            if not _valid(ctx):
                break
            _damage(ctx, target, damage, label="amumu_passive")


@register("ability_DA_Amumu18")
def amumu(ctx):
    if not _valid(ctx):
        return
    damage = _ap(ctx, "Damage")
    base, bonus = ctx.number("StunDuration"), ctx.number("BurningBonusStunDuration")
    packets = [(target, base + (bonus if _burning(ctx.sim, target) else 0))
               for target in _nearby(ctx, ctx.number("BigHexRadius"))]
    for target, duration in packets:
        if not _valid(ctx):
            break
        _damage(ctx, target, damage, label="amumu_active")
        if target.alive:
            ctx.sim.apply_stun(target, duration, source_label="amumu_stun")


def _health_fraction(target):
    maximum = target.derived_stats().max_health
    return min(1.0, max(0.0, target.current_hp / maximum)) if maximum > 0 else 1.0


@register("ability_DA_18_Rengar")
def rengar(ctx):
    if not _valid(ctx):
        return
    sim, source = ctx.sim, ctx.source
    reach = ctx.number("JumpHexRange")
    candidates = _nearby(ctx, reach, targetable=True)
    if not candidates:
        return
    origin = source.position
    target = min(candidates, key=lambda enemy: (
        _health_fraction(enemy), distance(origin, enemy.position), enemy.uid))
    damage = _ad(ctx, "Damage")
    minimum, maximum = _ap(ctx, "MinimumHeal"), _ap(ctx, "MaximumHeal")
    source.target_uid = target.uid
    if not source.is_rooted:
        occupied = sim.occupied
        landings = [hex_ for hex_ in sim.board.neighbors(target.position)
                    if distance(origin, hex_) <= reach
                    and (hex_ not in occupied or hex_ == origin)]
        if landings:
            landing = min(landings, key=lambda hex_: (
                distance(origin, hex_), hex_.q, hex_.r))
            if landing != origin:
                from engine.combat import EventKind

                source.position = landing
                sim.log.add(sim.t, sim.tick_index, EventKind.MOVE,
                            source, to=str(landing), via="rengar_leap")
    _damage(ctx, target, damage, kind="physical", label="rengar_leap")
    if _valid(ctx):
        # "Their" is explicitly interpreted as the selected target, after its
        # packet/procs; the AP endpoints remain the pre-packet cast snapshot.
        missing = 1.0 - _health_fraction(target)
        sim.heal(source, minimum + (maximum - minimum) * missing,
                 source_label="rengar_heal")

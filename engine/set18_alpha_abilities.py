"""Scarlet Cinderling and Grey Murkwolf (doc 99 entry 161.35)."""

from engine.abilities import _ad, _ap, _damage
from engine.effects import EffectTrigger, register
from engine.hexgrid import distance
from engine.set18_burn_leap import _valid
from engine.stats import StatBonuses
from engine.unit import StatusEffect


@register("ability_DA_Cinderling18")
def cinderling(ctx):
    source, target = ctx.source, ctx.target
    if (
        not _valid(ctx)
        or target is None
        or not target.alive
        or target.current_hp <= 0
        or target.is_untargetable
        or target.position is None
        or target.team == source.team
        or ctx.sim.by_uid.get(target.uid) is not target
    ):
        return
    count = max(0, int(ctx.number("NumLeaves")))
    if not count:
        return
    amount = (_ad(ctx, "Damage") + _ap(ctx, "APDamage")) / count
    if source.alpha_active:
        source.add_status(
            StatusEffect(
                "cinderling_scarlet",
                bonuses=StatBonuses({"attack_damage_pct": ctx.number("TraitADOnCast")}),
            )
        )
    for _ in range(count):
        if not target.alive:
            break
        _damage(ctx, target, amount, kind="physical", label="cinderling_leaf")
        if target.alive:
            ctx.sim.apply_status(
                target,
                StatusEffect(
                    "cinderling_wound",
                    ctx.number("WoundDuration"),
                    healing_reduction=ctx.number("WoundLevel"),
                ),
            )
            ctx.sim.apply_burn(
                source,
                target,
                ctx.number("BurnAmount"),
                ctx.number("WoundDuration"),
                source_label="cinderling_burn",
            )


@register("ability_DA_Murkwolf18", EffectTrigger.ON_COMBAT_START)
def murkwolf_grey(ctx):
    if _valid(ctx) and ctx.source.alpha_active:
        ctx.source.set_health_crit_bonus(
            ctx.number("TraitBaseCrit"), ctx.number("TraitBonusCrit")
        )
        ctx.source.add_status(StatusEffect("murkwolf_grey", precision=True))


@register("ability_DA_Murkwolf18")
def murkwolf(ctx):
    if not _valid(ctx):
        return
    sim, source = ctx.sim, ctx.source
    reach = ctx.number("LeapHexRadius")
    origin = source.position
    candidates = [
        u
        for u in sim.enemies_of(source)
        if u.current_hp > 0
        and not u.is_untargetable
        and u.position is not None
        and sim.by_uid.get(u.uid) is u
        and distance(origin, u.position) <= reach
    ]
    if not candidates:
        return
    target = min(
        candidates, key=lambda u: (u.current_hp, distance(origin, u.position), u.uid)
    )
    amount = _ad(ctx, "Damage") + _ap(ctx, "APDamage")
    source.target_uid = target.uid
    if not source.is_rooted:
        occupied = sim.occupied
        landings = [
            h
            for h in sim.board.neighbors(target.position)
            if distance(origin, h) <= reach and (h not in occupied or h == origin)
        ]
        if landings:
            landing = min(landings, key=lambda h: (distance(origin, h), h.q, h.r))
            if landing != origin:
                from engine.combat import EventKind

                source.position = landing
                sim.log.add(
                    sim.t,
                    sim.tick_index,
                    EventKind.MOVE,
                    source,
                    to=str(landing),
                    via="murkwolf_leap",
                )
    _damage(ctx, target, amount, kind="physical", label="murkwolf_leap")
    count = max(0, int(ctx.number("NumEmpoweredAttacks")))
    if not _valid(ctx) or not count:
        return
    ratio = ctx.number("EmpoweredDamage") / 100.0

    def prepare(launch):
        stats = source.derived_stats()
        amount = (
            stats.attack_damage * ratio * (stats.crit_damage if launch.is_crit else 1.0)
        )

        def impact(hit):
            _damage(
                hit,
                hit.target,
                amount,
                kind="physical",
                label="murkwolf_empowered",
                is_crit=launch.is_crit,
                can_crit=False,
            )

        return impact

    sim.grant_attacks(
        source,
        key="murkwolf_empowered",
        count=count,
        bonuses=StatBonuses({"attack_speed_pct": ctx.number("EmpowerAspd")}),
        prepare_hit=prepare,
    )

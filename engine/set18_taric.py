"""Complete Emerald Radiance with owned pairing (doc 99 entry 161.39)."""

from engine.abilities import _ap
from engine.effects import EffectTrigger, register
from engine.hexgrid import distance
from engine.set18_support_batch import _valid_source
from engine.stats import StatBonuses


def partner(ctx):
    source = ctx.source
    unit = ctx.sim.by_uid.get(source.emerald_partner_uid)
    return (
        unit
        if (
            unit is not None
            and unit is not source
            and unit.alive
            and unit.current_hp > 0
            and not unit.is_summon
            and unit.team == source.team
            and unit.position is not None
        )
        else None
    )


@register("ability_DA_Taric18", EffectTrigger.ON_COMBAT_START)
def emerald_passive(ctx):
    if not _valid_source(ctx):
        return
    source = ctx.source
    paired = partner(ctx)
    recipients = {source.uid}
    if paired is not None:
        recipients.add(paired.uid)

    def shield(_target):
        centers = [source.position]
        current = partner(ctx)
        if current is not None:
            centers.append(current.position)
        amount = ctx.number("Shield") + source.derived_stats().max_health * ctx.number(
            "PassiveShieldHPPercent"
        )
        targets = sorted(
            (
                u
                for u in ctx.sim.allies_of(source)
                if u.position is not None
                and u.current_hp > 0
                and ctx.sim.by_uid.get(u.uid) is u
                and any(
                    distance(u.position, h) <= ctx.number("PassiveHexRadius")
                    for h in centers
                )
            ),
            key=lambda u: u.uid,
        )
        result = []
        for u in targets:
            granted = ctx.sim.apply_shield(
                u,
                amount,
                duration=ctx.number("PassiveShieldDuration"),
                source_label="taric_emerald",
            )
            if granted is not None:
                result.append(granted)
        return tuple(result)

    ctx.sim.watch_team_health(
        source,
        ctx.number("PassivePercentHealthThreshold"),
        shield,
        key="taric_emerald",
        recipients=recipients,
        once=True,
    )


@register("ability_DA_Taric18")
def taric(ctx):
    from engine.combat import DamageType

    if not _valid_source(ctx):
        return
    source = ctx.source
    paired = partner(ctx)
    damage = _ap(ctx, "Damage")
    heal = _ap(ctx, "Heal")
    ctx.sim.heal(source, heal, source_label="taric_heal")

    def prepare(launch):
        amount = damage
        critical = False
        stats = launch.source.derived_stats()
        if (
            launch.source.has_precision
            and stats.crit_chance > 0
            and launch.sim.rng.random() < stats.crit_chance
        ):
            amount *= stats.crit_damage
            critical = True

        def impact(hit):
            hit.sim.deal_damage(
                hit.source,
                hit.target,
                amount,
                DamageType.MAGIC,
                source_label="taric_attack_bonus",
                is_crit=critical,
                can_crit=False,
            )

        return impact

    for recipient in [source] + ([paired] if paired is not None else []):
        ctx.sim.grant_attacks(
            recipient,
            key=f"taric_attacks:{source.uid}",
            count=int(ctx.number("NumAttacks")),
            bonuses=StatBonuses(),
            prepare_hit=prepare,
        )

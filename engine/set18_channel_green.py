"""Pebbles' Teal channel and Scuttlecrab's dance, burrow and Green (161.37)."""

import math

from engine.abilities import _ad, _ap, _damage
from engine.effects import EffectTrigger, register
from engine.set18_abilities import _combat_state, _HealingOverTime, _pay_healing_streams
from engine.set18_burn_leap import _valid
from engine.stats import StatBonuses
from engine.unit import StatusEffect


@register("ability_DA_18_Sentry")
def pebbles(ctx):
    if not _valid(ctx):
        return
    sim, source, target = ctx.sim, ctx.source, ctx.target

    def second():
        _damage(ctx, target, _ap(ctx, "Damage"), label="pebbles_laser")
        if target.alive and target.current_hp > 0:
            target.add_status(
                StatusEffect(
                    "pebbles_mr",
                    bonuses=StatBonuses({"magic_resist": -ctx.number("MRReduction")}),
                )
            )

    def elapsed(duration):
        if not source.alpha_active:
            return
        interval = ctx.number("TraitChannelSecondsTooltip")
        if interval <= 0:
            return
        states = _combat_state(ctx)
        key = ("pebbles_teal_seconds", source.uid)
        before = states.get(key, 0.0)
        after = before + duration
        states[key] = after
        earned = math.floor((after + 1e-9) / interval) - math.floor(
            (before + 1e-9) / interval
        )
        if earned > 0:
            source.add_status(
                StatusEffect(
                    "pebbles_teal",
                    bonuses=StatBonuses(
                        {"mana_regen": earned * ctx.number("TraitManaRegenTooltip")}
                    ),
                )
            )

    sim.channels.start(
        source, target, ctx.number("PercentManaPerSecond"), second, elapsed
    )


@register("ability_DA_Scuttlecrab18", EffectTrigger.ON_COMBAT_START)
def scuttle_green(ctx):
    if not _valid(ctx) or not ctx.source.alpha_active:
        return

    def heal(target):
        return ctx.sim.heal(
            target,
            target.derived_stats().max_health * ctx.number("TraitPercentHeal"),
            source_label="scuttle_green",
        )

    ctx.sim.watch_team_health(
        ctx.source, ctx.number("TraitHealthThreshold"), heal, key="scuttle_green"
    )


@register("ability_DA_Scuttlecrab18", EffectTrigger.ON_ATTACK_PREPARE)
def scuttle_dance(ctx):
    from engine.combat import AttackPayload, DamageType

    if not _valid(ctx):
        return None
    source, target = ctx.source, ctx.target
    neighbors = set(ctx.sim.board.neighbors(source.position))
    recipients = sorted(
        (
            u
            for u in ctx.sim.enemies_of(source)
            if u is not target
            and u.position in neighbors
            and ctx.sim.by_uid.get(u.uid) is u
        ),
        key=lambda u: u.uid,
    )
    raw, multiplier = _ad(ctx, "Damage"), source.derived_stats().crit_damage

    def splash(hit):
        amount = raw * (multiplier if hit.is_crit else 1)
        for enemy in recipients:
            if enemy.alive and enemy.current_hp > 0:
                _damage(
                    ctx,
                    enemy,
                    amount,
                    kind="physical",
                    label="scuttle_dance_area",
                    can_crit=False,
                    is_crit=hit.is_crit,
                )

    return AttackPayload(
        raw if target is not None and target.position in neighbors else 0,
        DamageType.PHYSICAL,
        "scuttle_dance",
        splash,
        on_hit_requires_living_target=False,
    )


@register("ability_DA_Scuttlecrab18")
def scuttle_burrow(ctx):
    if not _valid(ctx):
        return
    key = ("scuttle_burrow", ctx.source.uid)
    _pay_healing_streams(ctx, key, "scuttle_burrow_heal")
    duration = ctx.number("BurrowDuration")
    if duration <= 0:
        return
    states = _combat_state(ctx)
    states[key] = [_HealingOverTime(ctx.sim.t, duration, _ap(ctx, "Heal"))]
    old = states.get(("scuttle_burrow_status", ctx.source.uid))
    if old is not None:
        ctx.source.status_effects = [
            s for s in ctx.source.status_effects if s is not old
        ]
    status = StatusEffect(
        "scuttle_burrow",
        duration,
        bonuses=StatBonuses({"durability": ctx.number("BurrowDurability")}),
        stun=True,
    )
    ctx.source.add_status(status)
    states[("scuttle_burrow_status", ctx.source.uid)] = status


@register("ability_DA_Scuttlecrab18", EffectTrigger.PERIODIC)
def scuttle_heal(ctx):
    if _valid(ctx):
        _pay_healing_streams(
            ctx, ("scuttle_burrow", ctx.source.uid), "scuttle_burrow_heal"
        )

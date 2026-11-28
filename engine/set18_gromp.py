"""Selected AP-form bubble and Purple principal model (161.53).

Instant discrete interception, committed AP/cohort, native independent flat DoT
and additive AP-point Purple stacks are qualified conventions. Alternate AD
heavy Slow and dynamic Adaptor switching remain outside this shipped AP form.
"""

import math

from engine.abilities import _damage
from engine.effects import EffectTrigger, register
from engine.hexgrid import distance, line
from engine.set18_burn_leap import _valid
from engine.stats import StatBonuses
from engine.unit import StatusEffect


def _source_values(ctx):
    """A selected ability is complete; missing source fields cannot half-work."""
    values = {}
    for key in (
        "Damage",
        "AreaDamage",
        "PoisonRadius",
        "PoisonDurationAP",
        "TraitTimer",
        "TraitTimedAP",
    ):
        try:
            value = ctx.param(key)
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError
        except (ValueError, TypeError, IndexError, OverflowError) as error:
            raise ValueError(
                f"Gromp source contract requires finite nonnegative {key}"
            ) from error
        values[key] = value
    if (
        values["PoisonDurationAP"] <= 0
        or values["TraitTimer"] <= 0
        or int(values["PoisonRadius"]) != values["PoisonRadius"]
    ):
        raise ValueError(
            "Gromp source contract requires positive duration/timer and integer radius"
        )
    return values


def _deadlines(sim):
    return sim.__dict__.setdefault("_gromp_purple_deadlines", {})


@register("ability_DA_Gromp18_AP", EffectTrigger.ON_COMBAT_START)
def start(ctx):
    values = _source_values(ctx)
    _deadlines(ctx.sim)[ctx.source.uid] = ctx.sim.t + values["TraitTimer"]


@register("ability_DA_Gromp18_AP", EffectTrigger.ON_DEATH)
def died(ctx):
    # Cadence resets on a real death. Earned AP follows native per-fight status
    # lifetime; a revival waits a fresh sourced interval, without dead catch-up.
    if ctx.sim.by_uid.get(ctx.source.uid) is ctx.source:
        _deadlines(ctx.sim)[ctx.source.uid] = None


@register("ability_DA_Gromp18_AP", EffectTrigger.PERIODIC)
def purple(ctx):
    if not _valid(ctx) or not ctx.source.alpha_active:
        return
    values = _source_values(ctx)
    sim, source = ctx.sim, ctx.source
    deadlines = _deadlines(sim)
    deadline = deadlines.get(source.uid)
    if deadline is None:
        deadlines[source.uid] = sim.t + values["TraitTimer"]
        return
    while (
        deadlines[source.uid] is not None
        and deadlines[source.uid] <= sim.t + 1e-9
        and _valid(ctx)
    ):
        # Consume this crossing before status callbacks can reenter PERIODIC.
        deadlines[source.uid] += values["TraitTimer"]
        sim.apply_status(
            source,
            StatusEffect(
                "gromp_purple",
                bonuses=StatBonuses({"ability_power": values["TraitTimedAP"]}),
            ),
        )


@register("ability_DA_Gromp18_AP")
def gromp(ctx):
    if not _valid(ctx):
        return
    source, target, sim = ctx.source, ctx.target, ctx.sim
    if (
        target is None
        or not target.alive
        or target.current_hp <= 0
        or target.is_untargetable
        or target.position is None
        or target.team == source.team
        or sim.by_uid.get(target.uid) is not target
    ):
        return
    values = _source_values(ctx)
    ray = set(line(source.position, target.position))
    candidates = [
        enemy
        for enemy in sim.targetable_enemies_of(source)
        if enemy.current_hp > 0
        and enemy.position in ray
        and sim.by_uid.get(enemy.uid) is enemy
    ]
    if not candidates:
        return
    primary = min(
        candidates,
        key=lambda enemy: (distance(source.position, enemy.position), enemy.uid),
    )
    center = primary.position
    recipients = sorted(
        (
            enemy
            for enemy in sim.enemies_of(source)
            if enemy.current_hp > 0
            and enemy.position is not None
            and sim.by_uid.get(enemy.uid) is enemy
            and distance(center, enemy.position) <= values["PoisonRadius"]
        ),
        key=lambda enemy: enemy.uid,
    )
    multiplier = source.derived_stats().ability_power_multiplier
    damage, poison = values["Damage"] * multiplier, values["AreaDamage"] * multiplier
    _damage(ctx, primary, damage, label="gromp_bubble")
    # Cohort, center and AP were committed before primary reactions. Caster
    # death cannot erase these applications; native dead-target rules fizzle.
    from engine.combat import DamageType

    for enemy in recipients:
        if enemy.alive and enemy.current_hp > 0:
            sim.apply_damage_over_time(
                source,
                enemy,
                poison,
                values["PoisonDurationAP"],
                DamageType.MAGIC,
                source_label="gromp_poison",
            )

"""Owned shields that release damage and self states (doc 99 entry 161.31)."""

from engine.abilities import _ap, _damage
from engine.effects import register
from engine.stats import StatBonuses
from engine.unit import StatusEffect


def _valid_source(ctx):
    source = ctx.source
    return (source.alive and source.position is not None
            and ctx.sim.by_uid.get(source.uid) is source)


def _remove_owned_status(source, status):
    source.status_effects = [effect for effect in source.status_effects if effect is not status]
    source._invalidate()


def _release_callback(ctx, *, coefficient, ap_coefficient, radius, kind, label, petrified=None):
    """Freeze each release's live stats/membership after its own shield ends."""
    def release(shield, reason):
        source = ctx.source
        if petrified is not None:
            _remove_owned_status(source, petrified)
        if not _valid_source(ctx) or reason not in {"depleted", "expired"}:
            return
        stats = source.derived_stats()
        amount = coefficient * (stats.armor + stats.magic_resist)
        amount += ap_coefficient * stats.ability_power_multiplier
        targets = ctx.sim.units_within(source.position, radius, team=1 - source.team)
        for target in targets:
            _damage(ctx, target, amount, kind=kind, label=label)
    return release


@register("ability_DA_18_Rammus")
def rammus(ctx):
    """Refresh owned resists, create an independent shield and taunt nearby foes."""
    duration = ctx.number("Duration")
    if not _valid_source(ctx) or duration <= 0:
        return
    source = ctx.source
    owned = ctx.sim.__dict__.setdefault("_set18_rammus_resists", {})
    previous = owned.get(source.uid)
    if previous is not None:
        _remove_owned_status(source, previous)
    resistance = ctx.number("ArmorMR")
    status = StatusEffect("rammus_resists", duration,
                          bonuses=StatBonuses({"armor": resistance, "magic_resist": resistance}))
    source.add_status(status)
    owned[source.uid] = status
    radius = max(0, int(ctx.number("DamageHexRange")))
    release = _release_callback(ctx, coefficient=ctx.number("Damage"), ap_coefficient=0,
                                radius=radius, kind="physical", label="rammus_release")
    ctx.sim.apply_shield(source, _ap(ctx, "Shield"), duration=duration,
                         source_label="rammus_shield", on_end=release)
    for enemy in ctx.sim.units_within(source.position, radius, team=1 - source.team):
        if not enemy.is_untargetable:
            ctx.sim.apply_taunt(enemy, source, duration, source_label="rammus_taunt")


@register("ability_DA_18_Malphite")
def malphite(ctx):
    """Petrification belongs to its exact shield and ends before that burst."""
    duration = ctx.number("ShieldDuration")
    if not _valid_source(ctx) or duration <= 0:
        return
    source = ctx.source
    # External shield removal cancels callbacks; retain the authored deadline.
    petrified = StatusEffect("malphite_petrified", duration, stun=True)
    release = _release_callback(ctx, coefficient=ctx.number("Damage"),
                                ap_coefficient=ctx.number("APDamage"),
                                radius=max(0, int(ctx.number("AoEHexRange"))),
                                kind="magic", label="malphite_release", petrified=petrified)
    shield = ctx.sim.apply_shield(source, _ap(ctx, "Shield"), duration=duration,
                                  source_label="malphite_shield", on_end=release)
    if shield is not None:
        # This is the caster's action restriction, not hostile crowd control.
        source.add_status(petrified)

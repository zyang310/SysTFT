"""Selected native Sentinel/Yorick leaves; whole entities remain partial (161.58)."""

import math
from types import SimpleNamespace

from engine import resources
from engine.abilities import _damage
from engine.effects import consume_native_cast, register
from engine.native_fourth import COMBAT_LEVEL_MAX
from engine.schema import STAR_LEVELS
from engine.set18_geometry_batch import _best_line, _line_targets
from engine.stats import StatBonuses
from engine.unit import StatusEffect


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def _contract(ctx, *, sentinel):
    # Combat level 4 is reachable only for an approved fourth principal (161.80).
    if type(ctx.star_level) is not int or not 1 <= ctx.star_level <= COMBAT_LEVEL_MAX:
        raise ValueError("native star source contract required")
    for key in ("Shield", "Damage") if sentinel else ("Heal",):
        value = ctx.params.get(key)
        if (
            type(value) not in (list, tuple)
            or len(value) != STAR_LEVELS
            or not all(_finite(part) for part in value)
        ):
            raise ValueError("complete finite source contract required: " + key)
    if sentinel:
        for key in (
            "ShieldMaxHealthFraction",
            "ShieldDuration",
            "ManaReaveFlat",
            "TraitAlliesManaRegen",
        ):
            value = ctx.params.get(key)
            if not _finite(value) or (key == "ShieldDuration" and value <= 0):
                raise ValueError("finite scalar source contract required: " + key)


def _source(ctx):
    unit = ctx.source
    return (
        unit.alive
        and unit.current_hp > 0
        and unit.position in ctx.sim.board
        and ctx.sim.by_uid.get(unit.uid) is unit
    )


def _enemy(ctx, unit, *, primary=False):
    return (
        unit is not None
        and unit.alive
        and unit.current_hp > 0
        and unit.team != ctx.source.team
        and unit.position in ctx.sim.board
        and ctx.sim.by_uid.get(unit.uid) is unit
        and (not primary or not unit.is_untargetable)
    )


def _line_snapshot(ctx):
    # The established helper geometry/ties are retained, with actual positive-HP
    # identities captured once. Hidden bodies never score but take area packets.
    sim = SimpleNamespace(
        board=ctx.sim.board,
        targetable_enemies_of=lambda source: [
            u for u in ctx.sim.enemies_of(source) if _enemy(ctx, u, primary=True)
        ],
        enemies_of=lambda source: [
            u for u in ctx.sim.enemies_of(source) if _enemy(ctx, u)
        ],
    )
    projected = SimpleNamespace(source=ctx.source, sim=sim)
    return tuple(_line_targets(projected, _best_line(projected)))


def _blue(ctx):
    source, sim = ctx.source, ctx.sim
    if not source.alpha_active or not consume_native_cast(ctx):
        return
    recipients = tuple(
        sorted(
            (
                u
                for u in sim.allies_of(source)
                if u.current_hp > 0
                and sim.by_uid.get(u.uid) is u
                and resources.ordinary_mana(u)
            ),
            key=lambda unit: unit.uid,
        )
    )
    for unit in recipients:
        if (
            unit.alive
            and unit.current_hp > 0
            and unit.team == source.team
            and sim.by_uid.get(unit.uid) is unit
        ):
            unit.add_status(
                StatusEffect(
                    "sentinel_blue",
                    remaining=None,
                    bonuses=StatBonuses(
                        {"mana_regen": ctx.number("TraitAlliesManaRegen")}
                    ),
                    provider_uid=source.uid,
                )
            )


@register("ability_DA_Sentinel18")
def sentinel(ctx):
    from engine.set18_rift_principals import sentinel_cast
    if 'SentinelNative' in ctx.params:
        return sentinel_cast(ctx)
    from engine.combat import EventKind

    if not _source(ctx):
        return
    _contract(ctx, sentinel=True)
    stats = ctx.source.derived_stats()
    shield = (
        ctx.number("Shield") * stats.ability_power_multiplier
        + ctx.number("ShieldMaxHealthFraction") * stats.max_health
    )
    amount = ctx.number("Damage") * stats.ability_power_multiplier
    if not _finite(shield) or not _finite(amount):
        raise ValueError("finite Sentinel snapshot required")
    cohort = _line_snapshot(ctx)
    # Self effects do not depend on the passed primary target's validity.
    ctx.sim.apply_shield(
        ctx.source, shield, ctx.number("ShieldDuration"), source_label="sentinel_shield"
    )
    _blue(ctx)
    for target in cohort:
        if not _enemy(ctx, target):
            continue
        before = len(ctx.sim.log.events)
        _damage(ctx, target, amount, label="sentinel_line")
        connected = any(
            event.kind is EventKind.DAMAGE
            and event.actor == ctx.source.uid
            and event.target == target.uid
            and event.detail.get("via") == "sentinel_line"
            for event in ctx.sim.log.events[before:]
        )
        if connected:
            resources.apply_mana_reave(
                ctx.sim, ctx.source, target, ctx.number("ManaReaveFlat")
            )


@register("ability_DA_18_Yorick")
def yorick(ctx):
    from engine.set18_yorick import cast
    if 'YorickNative' in ctx.params:
        return cast(ctx)
    if not _source(ctx):
        return
    _contract(ctx, sentinel=False)
    amount = ctx.number("Heal") * ctx.source.derived_stats().ability_power_multiplier
    if not _finite(amount):
        raise ValueError("finite Yorick heal snapshot required")
    ctx.sim.heal(ctx.source, amount, source_label="yorick_heal")

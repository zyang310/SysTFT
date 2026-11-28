"""Native plant-count aura under declared event/periodic refresh (161.67).

Native counts exact plant data IDs still present in the army, including the
retirement animation. Engine durability aggregation remains a model convention.
"""
from __future__ import annotations

import math
from collections.abc import Mapping

from engine.stats import StatBonuses
from engine.unit import StatusEffect

TRAIT = 'DA_18_ZyraUniqueTrait'
STATUS = 'thornmaiden_native'


def validate_thornmaiden(params):
    """Check the complete optional capability before any aura state changes."""
    if not isinstance(params, Mapping):
        raise ValueError('Thornmaiden requires a parameter mapping')
    native = params.get('ThornmaidenNative')
    if native is None:
        return None
    required = {'Version', 'PlantDataID', 'PlantNumThreshold',
                'BaseIncomingMultiplier', 'IncreasedIncomingMultiplier', 'CountRetiring'}
    if (not isinstance(native, Mapping) or set(native) != required
            or type(native.get('Version')) is not int or native['Version'] != 1
            or not isinstance(native.get('PlantDataID'), str) or not native['PlantDataID']
            or type(native.get('PlantNumThreshold')) is not int or native['PlantNumThreshold'] <= 0
            or native.get('CountRetiring') is not True):
        raise ValueError('Thornmaiden requires a complete versioned native capability')
    values = [native['BaseIncomingMultiplier'], native['IncreasedIncomingMultiplier']]
    try:
        valid = math.isfinite(native['PlantNumThreshold']) and all(
            type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 1 for v in values)
    except OverflowError:
        valid = False
    if not valid or values[1] > values[0]:
        raise ValueError('Thornmaiden incoming multipliers must be finite and ordered')
    return native


def _allies(sim, team):
    return [unit for unit in sim.units if unit.team == team
            and sim.by_uid.get(unit.uid) is unit]


def _clear(unit):
    retained = [status for status in unit.status_effects if status.source != STATUS]
    if len(retained) != len(unit.status_effects):
        unit.status_effects = retained
        unit._invalidate()


def refresh_thornmaiden(sim, team):
    """Refresh only the team's owned aura; absent capabilities are inert."""
    if type(team) is not int or team not in (0, 1):
        raise ValueError('Thornmaiden team must be0 or1')
    states = getattr(sim, 'trait_states', ())
    if len(states) != 2:
        return False
    breakpoint = states[team].active.get(TRAIT)
    native = None if breakpoint is None else validate_thornmaiden(breakpoint.params)
    if native is None:
        for unit in _allies(sim, team):
            _clear(unit)
        return False
    from engine.offgrid_companions import manager

    present = manager(sim).count(team, native['PlantDataID'])
    key = ('IncreasedIncomingMultiplier' if present >= native['PlantNumThreshold']
           else 'BaseIncomingMultiplier')
    durability = 1.0 - native[key]
    for unit in _allies(sim, team):
        if not unit.alive or unit.current_hp <= 0:
            _clear(unit)
            continue
        owned = [s for s in unit.status_effects if s.source == STATUS]
        if len(owned) == 1 and owned[0].bonuses.values == {'durability': durability}:
            continue
        _clear(unit)
        unit.add_status(StatusEffect(STATUS, bonuses=StatBonuses({'durability': durability})))
    return True


def thornmaiden_start(ctx):
    refresh_thornmaiden(ctx.sim, ctx.team)


def thornmaiden_periodic(ctx):
    refresh_thornmaiden(ctx.sim, ctx.team)

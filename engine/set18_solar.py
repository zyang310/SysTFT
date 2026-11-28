"""Solar's eight-3-star ascension from the 18.3/B source (doc 99 entry 161.80).

At ``AscensionThresholdParam`` unique 3-stars the trait runs RepeatAction:
the first action happens at activation, then one every period, for a fixed
total count. Each action applies the target rules in source order and gives
the one random pick a source-owned +1 Level handle that leaves with Combat.

Deviation (counted, keeps the trait partial): a pick whose fourth principal
is not approved is not promoted; the action is spent, as the native random
pick would have been, so other champions' pick odds are unchanged.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field

RULES = ["AddAllAllies", "RemoveIfNotGameplayChampion", "RemoveIfNotInArmy",
         "RemoveOutsideLevelRange", "PickRandomN"]
FIELDS = {"Version", "AscensionThresholdParam", "AscensionPeriodParam", "AscensionRepeatCount",
          "AscensionFirstActionAtActivation", "AscensionTargetRules", "AscensionLevelLowerBound",
          "AscensionLevelUpperBound", "AscensionPickCount", "AscensionLevelProgram"}


def parse_solar_native(native):
    if not isinstance(native, Mapping) or set(native) != FIELDS or native["Version"] != 1:
        raise ValueError("Solar native ascension fields differ")
    count = native["AscensionRepeatCount"]
    if type(count) is not int or count <= 0:
        raise ValueError("Solar ascension needs a positive integer repeat count")
    low, high = native["AscensionLevelLowerBound"], native["AscensionLevelUpperBound"]
    if (not all(type(v) in (int, float) and math.isfinite(v) for v in (low, high))
            or not 0 < low < high <= 4):
        raise ValueError("Solar ascension level range differs")
    if list(native["AscensionTargetRules"]) != RULES or native["AscensionPickCount"] != 1:
        raise ValueError("Solar ascension target rules differ from the reviewed source order")
    if (native["AscensionLevelProgram"] != "SolarAddLevel"
            or native["AscensionFirstActionAtActivation"] is not True):
        raise ValueError("Solar ascension program/timing differs")
    return native


@dataclass
class Ascension:
    team: int
    period: float
    remaining: int
    next_at: float
    low: float
    high: float
    phase_owner: object = field(default_factory=object)
    promoted: list = field(default_factory=list)
    unapproved_picks: int = 0


def _candidates(sim, team, low, high):
    champions = sim.data.champions
    return sorted((u for u in sim.teams[team]
                   if u.alive and u.current_hp > 0 and u.team == team and not u.is_summon
                   and champions.get(u.champion.id) is u.champion
                   and low <= u.combat_level <= high),
                  key=lambda u: u.uid)


def _act(sim, state):
    from engine.native_fourth import fourth_principal_approved

    state.remaining -= 1
    state.next_at += state.period
    candidates = _candidates(sim, state.team, state.low, state.high)
    if not candidates:
        return
    pick = candidates[sim.rng.randrange(len(candidates))]
    if not fourth_principal_approved(pick.champion, sim.data):
        state.unapproved_picks += 1
        return
    sim.native_levels.apply(pick, program="SolarAddLevel", provider=pick,
                            phase_owner=state.phase_owner)
    state.promoted.append(pick)


def start(ctx, unique_three_stars):
    """Called by the Solar combat-start hook with its live unique count."""
    native = ctx.params.get("SolarNative")
    if native is None or getattr(ctx.sim, "native_levels", None) is None:
        return None
    parse_solar_native(native)
    if unique_three_stars < ctx.number(native["AscensionThresholdParam"], float("inf")):
        return None
    period = ctx.number(native["AscensionPeriodParam"])
    if not math.isfinite(period) or period <= 0:
        raise ValueError("Solar ascension period must be positive")
    state = Ascension(ctx.team, period, native["AscensionRepeatCount"], ctx.sim.t,
                      float(native["AscensionLevelLowerBound"]),
                      float(native["AscensionLevelUpperBound"]))
    ctx.sim.__dict__.setdefault("_solar_ascensions", {})[ctx.team] = state
    _act(ctx.sim, state)
    return state


def tick(ctx):
    state = getattr(ctx.sim, "_solar_ascensions", {}).get(ctx.team)
    while state is not None and state.remaining > 0 and ctx.sim.t + 1e-9 >= state.next_at:
        _act(ctx.sim, state)

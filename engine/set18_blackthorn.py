"""Native fixed-altar sacrifice, with atomic preparation (doc 99 entry 161.66).

The native arrival ceremony is collapsed before combat-start effects. Ordinary
engine death dispatch is retained, without a damage packet or credited killer.
Both sides' plans must be captured before either side is settled.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass, field

from engine.schema import ITEM_STAT_KEYS, STAR_LEVELS
from engine.stats import StatBonuses
from engine.traits import unit_traits
from engine.unit import StatusEffect

TRAIT = "DA_18_Blackthorn"
log = logging.getLogger(__name__)


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def _contract(params):
    value = params.get("BlackthornNative")
    if value is None:
        return None
    if (not isinstance(value, Mapping) or type(value.get("version")) is not int
            or value["version"] != 1):
        raise ValueError("Blackthorn native contract version differs")
    if any(type(value.get(k)) is not int or value[k] < 0 for k in ("altar_row", "altar_col")):
        raise ValueError("Blackthorn altar coordinate differs")
    if any(not _number(value.get(k)) for k in ("team_health", "tier_multiplier")):
        raise ValueError("Blackthorn native magnitude differs")
    roles, bonuses, scaling = (value.get(k) for k in ("roles", "role_bonuses", "cost_star"))
    if (not isinstance(roles, Mapping) or not isinstance(bonuses, Mapping)
            or not isinstance(scaling, Mapping) or not roles):
        raise ValueError("Blackthorn native role/scaling tables absent")
    for identity, role in roles.items():
        if not isinstance(identity, str) or not identity or role not in bonuses:
            raise ValueError("Blackthorn native role mapping differs")
    for stats in bonuses.values():
        if (not isinstance(stats, Mapping) or not stats
                or any(k not in ITEM_STAT_KEYS | {"max_health_pct"} or not _number(v)
                       for k, v in stats.items())):
            raise ValueError("Blackthorn native role bonus differs")
    for cost, stars in scaling.items():
        if (not isinstance(cost, str) or not cost.isdigit()
                or not isinstance(stars, (tuple, list)) or len(stars) != STAR_LEVELS
                or any(not _number(v) for v in stars)):
            raise ValueError("Blackthorn native cost/star curve differs")
    return value


@dataclass(frozen=True)
class BlackthornPlan:
    """Fight-owned commitment; recipient membership precedes sacrifice."""

    simulator: object = field(repr=False, compare=False)
    side: int
    victim: object = field(repr=False)
    recipients: tuple = field(repr=False)
    role: str
    multiplier: float
    grants: tuple = field(repr=False)
    generations: tuple = field(repr=False)


def prepare_blackthorn_plans(sim):
    """Capture both original teams without applying effects or consuming RNG."""
    plans = {}
    for side, team in enumerate(sim.teams):
        breakpoint = sim.trait_states[side].active.get(TRAIT)
        if breakpoint is None:
            continue
        capability = _contract(breakpoint.params)
        if capability is None:
            continue
        altar = sim.board.to_combat(side, capability["altar_row"], capability["altar_col"])
        victims = [u for u in team if u.alive and u.current_hp > 0 and u.position == altar]
        if not victims:
            continue
        if len(victims) != 1:
            raise ValueError("Blackthorn altar has duplicate occupants")
        victim = victims[0]
        role = capability["roles"].get(victim.champion.id)
        scaling = capability["cost_star"].get(str(victim.champion.cost))
        if victim.is_summon or role is None or scaling is None:
            log.warning("Blackthorn altar occupant %r lacks a native principal contract", victim.champion.id)
            continue
        multiplier = scaling[victim.star_level - 1] * capability["tier_multiplier"]
        recipients = tuple(sorted((u for u in team if u.alive and u.current_hp > 0
                                  and not u.is_summon and u.champion.id in capability["roles"]),
                                 key=lambda u: u.uid))
        grants = []
        for recipient in recipients:
            stats = {"health": capability["team_health"]}
            if TRAIT in unit_traits(recipient):
                for key, amount in capability["role_bonuses"][role].items():
                    stats[key] = stats.get(key, 0.0) + amount * multiplier
            grants.append(tuple(sorted(stats.items())))
        generations = tuple(u._combat_generation for u in (victim, *recipients))
        plans[side] = BlackthornPlan(sim, side, victim, recipients, role, multiplier, tuple(grants), generations)
    return plans


def apply_blackthorn_plan(sim, plan):
    """Settle one captured side once, without damage/heal/attack proc dispatch."""
    if plan is None:
        return False
    if (type(plan) is not BlackthornPlan or plan.simulator is not sim
            or sim.by_uid.get(plan.victim.uid) is not plan.victim
            or plan.victim.team != plan.side
            or any(sim.by_uid.get(u.uid) is not u or u.team != plan.side for u in plan.recipients)):
        raise ValueError("Blackthorn plan does not belong to this fight")
    if any(u._combat_generation != generation for u, generation in
           zip((plan.victim, *plan.recipients), plan.generations, strict=True)):
        raise ValueError("Blackthorn plan belongs to an earlier combat generation")
    settled = sim.__dict__.setdefault("_blackthorn_settled_sides", set())
    if plan.side in settled:
        return False
    settled.add(plan.side)
    # execute() emits a true-damage event and attraction; this is nondamage.
    sim._kill(plan.victim, None)
    for recipient, values in zip(plan.recipients, plan.grants, strict=True):
        if not recipient.alive or recipient.current_hp <= 0:
            continue
        before = recipient.derived_stats().max_health
        stats = dict(values)
        health_pct = stats.pop("max_health_pct", 0.0)
        # Native flat team HP precedes its Tank-role multiplicative HP. This
        # snapshot follows the existing percentage-health trait convention.
        stats["health"] += (before + stats["health"]) * health_pct
        recipient.add_status(StatusEffect("blackthorn_native", bonuses=StatBonuses(stats)))
        after = recipient.derived_stats().max_health
        recipient.current_hp = min(after, recipient.current_hp + after - before)
    from engine.combat import EventKind

    sim.log.add(sim.t, sim.tick_index, EventKind.STATUS, plan.victim,
                via="blackthorn_native", team=plan.side, role=plan.role,
                multiplier=plan.multiplier,
                recipients=[u.uid for u in plan.recipients if u.alive])
    return True

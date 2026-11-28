"""Typed fight-only resource routing; ordinary mana remains the default (161.53)."""

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class RagePolicy:
    starting: float
    capacity: float
    per_second: float
    per_attack: float


def _number(value, name, *, positive=False):
    try:
        valid = (
            type(value) in (int, float)
            and math.isfinite(value)
            and value >= 0
            and (not positive or value > 0)
        )
    except (OverflowError, ValueError):
        valid = False
    if not valid:
        raise ValueError(f"invalid Rage {name}")
    return float(value)


def _authored(ability, key, star_level):
    from engine.schema import STAR_LEVELS

    value = ability.params[key]
    if type(value) in (list, tuple):
        if len(value) != STAR_LEVELS:
            raise ValueError(f"invalid Rage {key} star array")
        for part in value:
            _number(part, key)
    return _number(ability.param_at(key, star_level), key)


def policy_for(champion, star_level):
    ability = champion.ability
    if ability is None or "ResourceKind" not in ability.params:
        return None
    if (
        ability.params["ResourceKind"] != "rage"
        or type(ability.params["ResourceKind"]) is not str
    ):
        raise ValueError("unsupported declared ResourceKind")
    if ability.cast_mode != "mana":
        raise ValueError("Rage requires a native resource-bar cast")
    for key in ("RagePerSecond", "RagePerAttack"):
        if key not in ability.params:
            raise ValueError(f"missing Rage {key}")
    starting = _number(champion.stats.starting_mana, "native starting bar")
    capacity = _number(champion.stats.max_mana, "native capacity", positive=True)
    if starting > capacity:
        raise ValueError("Rage starting bar exceeds capacity")
    return RagePolicy(
        starting,
        capacity,
        _authored(ability, "RagePerSecond", star_level),
        _authored(ability, "RagePerAttack", star_level),
    )


def gain(unit, amount):
    """Grant authored Rage independently of mana locks, multipliers and overflow."""
    policy = unit._resource_policy
    if policy is None or not unit.alive or unit.current_hp <= 0:
        return 0.0
    amount = _number(amount, "gain")
    before = unit.current_mana
    unit.current_mana = min(policy.capacity, before + amount)
    return unit.current_mana - before


def advance(unit, previous, now):
    policy = unit._resource_policy
    if policy is None:
        return
    previous = _number(previous, "previous elapsed time")
    now = _number(now, "elapsed time")
    if now < previous:
        raise ValueError("Rage time cannot run backwards")
    start = max(previous, unit._resource_elapsed)
    # A dead interval still advances this clock; native revival cannot catch up.
    unit._resource_elapsed = max(unit._resource_elapsed, now)
    if now > start:
        gain(unit, policy.per_second * (now - start))


def attack_launched(unit):
    if unit._resource_policy is not None:
        gain(unit, unit._resource_policy.per_attack)


def mana_spent(unit):
    return 0.0 if unit._resource_policy is not None else cast_cost(unit).effective


@dataclass(frozen=True)
class CastCost:
    """One pre-callback native cost snapshot; capacity is not a storage clamp."""

    native: float
    pending: float
    effective: float
    ordinary: bool


def cast_profile(unit):
    """Strict source profile only; dispatch/registration coverage is separate."""
    ability = unit.champion.ability
    if ability is None:
        return None
    if "CastProfile" in ability.params:
        value = ability.params["CastProfile"]
        if type(value) is not str or value != "passive":
            raise ValueError("unsupported declared CastProfile")
        return value
    return ability.cast_mode


def ordinary_mana(unit):
    """Coverage is never an eligibility condition for a source-native mana bar."""
    profile = cast_profile(unit)
    authored = unit.champion.stats.max_mana
    return (
        unit._resource_policy is None
        and type(authored) in (int, float)
        and math.isfinite(authored)
        and authored > 0
        and profile in ("mana", "channel")
    )


def cast_cost(unit):
    profile = cast_profile(unit)
    native = float(unit.derived_stats().max_mana)
    ordinary = ordinary_mana(unit)
    pending = (
        _number(unit._pending_mana_reave_flat, "pending Mana Reave")
        if ordinary
        else 0.0
    )
    effective = _number(native + pending, "effective mana cost")
    if profile == "passive":
        effective = 0.0
    return CastCost(native, pending, effective, ordinary)


def apply_mana_reave(sim, source, target, amount):
    """Connected packet's target-owned, nonstacking next ordinary cast charge."""
    amount = _number(amount, "Mana Reave")
    if (
        target is None
        or not target.alive
        or target.current_hp <= 0
        or sim.by_uid.get(target.uid) is not target
        or sim.by_uid.get(source.uid) is not source
        or target.team == source.team
        or target.position not in sim.board
        or not ordinary_mana(target)
    ):
        return False
    previous = _number(target._pending_mana_reave_flat, "pending Mana Reave")
    target._pending_mana_reave_flat = max(previous, amount)
    notify = getattr(sim, "_on_mana_reave_applied", None)
    if notify is not None:
        notify(source, target, amount)
    return True


def resource_snapshot(unit, sim=None):
    """Read-only combat bar view; effective next threshold includes pending cost."""
    cost = cast_cost(unit)
    rage = unit._resource_policy
    profile = cast_profile(unit)
    state = sim.channels.states.get(unit.uid) if sim is not None else None
    return {
        "kind": "rage" if rage is not None else "mana" if cost.ordinary else "none",
        "cast_profile": profile,
        "authored_base_mana": unit.champion.stats.max_mana,
        "native_base_capacity": cost.native,
        "pending": cost.pending,
        "effective_next_cast_capacity": rage.capacity
        if rage
        else cost.effective
        if cost.ordinary
        else None,
        "current_amount": unit.current_mana,
        "overflow": max(0.0, unit.current_mana - cost.effective)
        if cost.ordinary
        else 0.0,
        "active_channel_rate": state.rate if state is not None else None,
    }

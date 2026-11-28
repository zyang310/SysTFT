"""Strict optional packet/role rules and pure damage-mana arithmetic (161.67)."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping

from engine.schema import (
    NativeCombatRules,
    NativeDamageManaStream,
    NativeRoleProfile,
    NativeSharedBurnPolicy,
)

_BASES = frozenset({"pre_mitigation", "post_mitigation_pre_shield"})
_TAG = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*")


def _number(value):
    try:
        valid = type(value) in (int, float) and math.isfinite(value) and value >= 0
    except (OverflowError, ValueError):
        valid = False
    if not valid:
        raise ValueError("native combat rules require finite nonnegative numbers")
    return float(value)


def _identity(value):
    return type(value) is str and bool(value) and value.strip() == value


def _tags(values, *, container=(list, tuple, set, frozenset)):
    if type(values) not in container or any(type(v) is not str or _TAG.fullmatch(v) is None for v in values):
        raise ValueError("native combat rules require canonical tag containers")
    if len(values) != len(set(values)):
        raise ValueError("native combat rules reject duplicate tags")
    return frozenset(values)


def validate_rules(rules):
    if type(rules.schema_version) is not int or rules.schema_version != 1 or not _identity(rules.source_epoch):
        raise ValueError("native combat rules require supported version/source epoch")
    if not isinstance(rules.unit_role_profiles, Mapping) or not isinstance(rules.role_profiles, Mapping):
        raise ValueError("native combat rules require profile mappings")
    for key, value in rules.role_profiles.items():
        if not _identity(key) or type(value) is not NativeRoleProfile or type(value.grants_damage_mana) is not bool:
            raise ValueError("native combat rules require typed role profiles")
        _tags(value.tags)
        if value.grants_damage_mana and "Role.Manaless" in value.tags:
            raise ValueError("native combat rules cannot grant damage mana to manaless profiles")
    for key, profile in rules.unit_role_profiles.items():
        if not _identity(key) or not _identity(profile) or profile not in rules.role_profiles:
            raise ValueError("native combat rules contain dangling unit/profile identity")
    if not _tags(rules.required_source_tags):
        raise ValueError("native combat rules require explicit source qualification")
    if type(rules.damage_mana_streams) not in (tuple, list) or len(rules.damage_mana_streams) != len(_BASES):
        raise ValueError("native combat rules require both independent damage stages")
    bases = []
    for stream in rules.damage_mana_streams:
        if type(stream) is not NativeDamageManaStream or stream.basis not in _BASES or stream.rounding != "half_up_nonnegative":
            raise ValueError("native combat rules contain unsupported stream")
        _number(stream.coefficient)
        _number(stream.cap)
        bases.append(stream.basis)
    if set(bases) != _BASES:
        raise ValueError("native combat rules contain duplicate/missing stage")
    if rules.shared_burn is not None and type(rules.shared_burn) is not NativeSharedBurnPolicy:
        raise ValueError("native combat rules require a typed shared Burn policy")


def _keys(obj, required, optional=()):
    if (type(obj) is not dict or not set(required) <= set(obj)
            or set(obj) - set(required) - set(optional)):
        raise ValueError("native combat rules contain missing/unknown fields")


def parse_rules(raw, *, known_unit_ids=None):
    """Parse an explicitly supplied file; malformed input never becomes opt-out."""
    _keys(raw, ("schema_version", "source_epoch", "unit_role_profiles", "role_profiles",
                "required_source_tags", "damage_mana_streams"), optional=("shared_burn",))
    if type(raw["unit_role_profiles"]) is not dict or type(raw["role_profiles"]) is not dict:
        raise ValueError("native combat rules require JSON profile objects")
    profiles = {}
    for key, value in raw["role_profiles"].items():
        _keys(value, ("tags", "grants_damage_mana"))
        profiles[key] = NativeRoleProfile(_tags(value["tags"], container=(list,)), value["grants_damage_mana"])
    if type(raw["damage_mana_streams"]) is not list:
        raise ValueError("native combat rules require a stream list")
    streams = []
    for value in raw["damage_mana_streams"]:
        _keys(value, ("basis", "coefficient", "cap", "rounding"))
        streams.append(NativeDamageManaStream(**value))
    tags = _tags(raw["required_source_tags"], container=(list,))
    shared_burn = None
    if "shared_burn" in raw:
        _keys(raw["shared_burn"], ("source_tag", "allow_omnivamp", "reset_tick_on_refresh"))
        shared_burn = NativeSharedBurnPolicy(**raw["shared_burn"])
    rules = NativeCombatRules(raw["schema_version"], raw["source_epoch"],
                              raw["unit_role_profiles"], profiles, tags, tuple(streams), shared_burn)
    if known_unit_ids is not None and set(rules.unit_role_profiles) - set(known_unit_ids):
        raise ValueError("native combat rules refer to unknown loaded unit IDs")
    return rules


def damage_mana_grants(rules, unit_id, packet_source_tags, pre_mitigation, post_mitigation_pre_shield):
    """Return one amount per stage; callers own delivery, locks and multipliers.

    ``pre_mitigation`` is post-crit/post-outgoing amplification, before defenses.
    Post is after defenses and before shields. Child tags satisfy their parents.
    """
    if type(rules) is not NativeCombatRules or not _identity(unit_id):
        raise ValueError("native damage mana requires typed rules and unit identity")
    tags = _tags(packet_source_tags)
    pre = _number(pre_mitigation)
    post = _number(post_mitigation_pre_shield)
    profile = rules.role_profiles.get(rules.unit_role_profiles.get(unit_id))
    eligible = profile is not None and profile.grants_damage_mana and all(
        any(actual == required or actual.startswith(required + ".") for actual in tags)
        for required in rules.required_source_tags
    )
    if not eligible:
        return tuple(0.0 for _ in rules.damage_mana_streams)
    values = {"pre_mitigation": pre, "post_mitigation_pre_shield": post}
    # Avoid overflowing the product when an otherwise finite input is huge.
    return tuple(float(math.floor(min(values[s.basis] * s.coefficient, s.cap) + .5))
                 for s in rules.damage_mana_streams)

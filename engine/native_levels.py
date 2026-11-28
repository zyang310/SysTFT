"""Typed native stat profiles and source-owned temporary combat levels.

Owned stars remain 1..3. This component alone gives no fourth-principal credit.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Callable

_FOURTH_PRINCIPALS: dict[str, Callable] = {}


def register_fourth_principal(effect_id, validator):
    """Register a trusted pure source/hook validator; a data flag alone is inert."""
    if (type(effect_id) is not str or not effect_id.strip() or effect_id != effect_id.strip()
            or not callable(validator)):
        raise ValueError("fourth principal registration requires an effect ID and validator")
    if effect_id in _FOURTH_PRINCIPALS:
        raise ValueError("fourth principal already registered")
    _FOURTH_PRINCIPALS[effect_id] = validator
    return validator


def _fourth_principal_approved(unit, data=None):
    from engine.native_fourth import generic_fourth_approved

    if data is not None and generic_fourth_approved(unit.champion, data):
        return True
    profile = getattr(unit.champion, "native_level_profile", None)
    ability = unit.champion.ability
    if (profile is None or not profile.whole_fourth_principal_approved or ability is None):
        return False
    if type(ability.effect_id) is not str or not isinstance(ability.params, Mapping):
        return False
    validator = _FOURTH_PRINCIPALS.get(ability.effect_id)
    descriptor = ability.params.get("NativeFourthPrincipal")
    if (validator is None or not isinstance(descriptor, Mapping)
            or set(descriptor) != {"Version", "DataID", "SourceContractFingerprint"}
            or type(descriptor["Version"]) is not int or descriptor["Version"] != 1
            or descriptor["DataID"] != unit.champion.id):
        return False
    fingerprint = descriptor["SourceContractFingerprint"]
    if (type(fingerprint) is not str or len(fingerprint) != 64
            or any(value not in "0123456789abcdef" for value in fingerprint)):
        return False
    return validator(unit) is True


def _number(value, label, *, positive=False):
    if type(value) not in (int, float):
        raise ValueError(f"{label} must be a finite real number")
    try:
        result = float(value)
    except (ValueError, OverflowError) as error:
        raise ValueError(f"{label} must be finite") from error
    if not math.isfinite(result) or result < 0 or (positive and result <= 0):
        raise ValueError(f"{label} must be finite and {'positive' if positive else 'nonnegative'}")
    return result


def _integer(value, label, low, high):
    number = _number(value, label)
    if not number.is_integer() or not low <= number <= high:
        raise ValueError(f"{label} outside integral domain {low}..{high}")
    return int(number)


def _keys(value, expected, label):
    if not isinstance(value, Mapping) or set(value) != set(expected):
        raise ValueError(f"{label} has incomplete or unknown fields")


def _vector(value, label, *, positive=False):
    if not isinstance(value, (tuple, list)) or len(value) != 4:
        raise ValueError(f"{label} needs four source levels")
    return tuple(_number(x, label, positive=positive) for x in value)


def _level(level):
    return _integer(level, "native reference level", 1, 4) - 1


@dataclass(frozen=True)
class NativeCastProtocol:
    version: int
    data_id: str
    effect_id: str
    ability_tags: tuple[str, ...]
    source_packages: tuple[str, ...]
    trigger_tag: str
    trigger_source: str
    selection: str
    source_fingerprint: str

    def __post_init__(self):
        if type(self.version) is not int or self.version != 1:
            raise ValueError("unsupported native cast protocol version")
        for value in (self.data_id, self.effect_id, self.trigger_tag, self.trigger_source):
            if type(value) is not str or not value or value.strip() != value:
                raise ValueError("native cast protocol identity/trigger must be explicit")
        for values in (self.ability_tags, self.source_packages):
            if (type(values) is not tuple
                    or any(type(value) is not str or not value or value.strip() != value for value in values)
                    or len(set(values)) != len(values)):
                raise ValueError("native cast protocol tags/packages must be immutable unique strings")
        if not self.source_packages or any(not value.startswith("/") for value in self.source_packages):
            raise ValueError("native cast protocol requires actual source package paths")
        if (self.selection not in ("SinglePrimary", "CommonCandidateTags")
                or (self.selection == "SinglePrimary" and len(self.source_packages) != 1)
                or (self.selection == "CommonCandidateTags" and len(self.source_packages) < 2)):
            raise ValueError("native cast protocol source selection/count differs")
        if (type(self.source_fingerprint) is not str or len(self.source_fingerprint) != 64
                or any(value not in "0123456789abcdef" for value in self.source_fingerprint)):
            raise ValueError("native cast protocol fingerprint must be explicit lowercase hex")

    def __deepcopy__(self, memo):
        return self


CAST_PROTOCOL_FIELDS = ("Version", "DataID", "EffectID", "AbilityTags", "SourcePackages",
                        "TriggerTag", "TriggerSource", "Selection", "SourceFingerprint")


def parse_cast_protocol(raw, *, data_id=None):
    if raw is None:
        return None
    _keys(raw, CAST_PROTOCOL_FIELDS, "native cast protocol")
    if any(not isinstance(raw[key], (tuple, list)) for key in ("AbilityTags", "SourcePackages")):
        raise ValueError("native cast protocol tags/packages require ordered collections")
    protocol = NativeCastProtocol(raw["Version"], raw["DataID"], raw["EffectID"],
        tuple(raw["AbilityTags"]), tuple(raw["SourcePackages"]), raw["TriggerTag"],
        raw["TriggerSource"], raw["Selection"], raw["SourceFingerprint"])
    if data_id is not None and protocol.data_id != data_id:
        raise ValueError("native cast protocol belongs to another profile")
    return protocol


@dataclass(frozen=True)
class NativeLevelProfile:
    data_id: str
    native_level_max: int
    native_fresh_level: int
    health_base: float
    health_scale_by_level: tuple[float, ...]
    ordinary_damage_by_level: tuple[float, ...]
    shop_tier: int
    shared_cost_health_by_level: tuple[float, ...]
    shared_cost_mana_per_second_by_level: tuple[float, ...]
    shared_cost_scale_by_level: tuple[float, ...]
    normalized_fresh_ad: float
    normalized_fresh_ap: float
    whole_fourth_principal_approved: bool = False
    cast_protocol: NativeCastProtocol | None = None

    def __post_init__(self):
        _validate_profile(self)

    def __deepcopy__(self, memo):
        return self

    def health(self, level):
        i = _level(level)
        return self.health_base * self.health_scale_by_level[i] + self.shared_cost_health_by_level[i]

    def attack_damage(self, level):
        return self.ordinary_damage_by_level[_level(level)]

    def shared_mana(self, level):
        return self.shared_cost_mana_per_second_by_level[_level(level)]

    def shared_scale(self, level):
        return self.shared_cost_scale_by_level[_level(level)]


def _validate_profile(profile):
    if (not isinstance(profile.data_id, str) or not profile.data_id.strip()
            or profile.data_id != profile.data_id.strip()
            or type(profile.whole_fourth_principal_approved) is not bool):
        raise ValueError("invalid typed native profile identity/policy")
    _integer(profile.native_level_max, "native maximum", 4, 4)
    _integer(profile.native_fresh_level, "native fresh", 1, 1)
    _integer(profile.shop_tier, "native tier", 1, 5)
    _number(profile.health_base, "native health", positive=True)
    for name in ("health_scale_by_level", "ordinary_damage_by_level",
                 "shared_cost_health_by_level", "shared_cost_mana_per_second_by_level",
                 "shared_cost_scale_by_level"):
        values = getattr(profile, name)
        if type(values) is not tuple:
            raise ValueError("typed native vectors must be immutable tuples")
        _vector(values, name, positive=name in ("health_scale_by_level", "shared_cost_scale_by_level"))
    if (_number(profile.normalized_fresh_ad, "nativeAD") != 1
            or _number(profile.normalized_fresh_ap, "nativeAP") != 1):
        raise ValueError("typed native normalized baseline differs")
    if not all(math.isfinite(profile.health_base * factor + extra)
               for factor, extra in zip(profile.health_scale_by_level,
                                        profile.shared_cost_health_by_level, strict=True)):
        raise ValueError("typed native derived health overflows")
    if profile.cast_protocol is not None:
        if type(profile.cast_protocol) is not NativeCastProtocol or profile.cast_protocol.data_id != profile.data_id:
            raise ValueError("typed native cast protocol/profile binding differs")
        profile.cast_protocol.__post_init__()


PROFILE_FIELDS = (
    "Version", "DataID", "NativeLevelMax", "NativeFreshLevel", "HealthBase",
    "HealthScaleByLevel", "OrdinaryDamageByLevel", "ShopTier",
    "SharedCostHealthByLevel", "SharedCostManaPerSecondByLevel",
    "SharedCostScaleByLevel", "NormalizedFreshAD", "NormalizedFreshAP",
    "Basis", "WholeFourthPrincipalApproved",
)


def parse_profile(raw, *, data_id=None):
    if raw is None:
        return None
    _keys(raw, (*PROFILE_FIELDS, "CastProtocol") if isinstance(raw, Mapping) and "CastProtocol" in raw
          else PROFILE_FIELDS, "native level profile")
    ident = raw["DataID"]
    if not isinstance(ident, str) or not ident.strip() or ident != ident.strip():
        raise ValueError("invalid native DataID")
    if data_id is not None and ident != data_id:
        raise ValueError("native profile identity mismatch")
    if type(raw["Version"]) is not int or raw["Version"] != 1:
        raise ValueError("unsupported native profile version")
    if raw["Basis"] != "native18.3B source layer only":
        raise ValueError("unknown native level source basis")
    if type(raw["WholeFourthPrincipalApproved"]) is not bool:
        raise ValueError("fourth principal flag must be bool")
    maximum = _integer(raw["NativeLevelMax"], "NativeLevelMax", 4, 4)
    fresh = _integer(raw["NativeFreshLevel"], "NativeFreshLevel", 1, 1)
    tier = _integer(raw["ShopTier"], "ShopTier", 1, 5)
    health = _number(raw["HealthBase"], "HealthBase", positive=True)
    scales = _vector(raw["HealthScaleByLevel"], "HealthScaleByLevel", positive=True)
    damage = _vector(raw["OrdinaryDamageByLevel"], "OrdinaryDamageByLevel")
    cost_hp = _vector(raw["SharedCostHealthByLevel"], "SharedCostHealthByLevel")
    cost_mana = _vector(raw["SharedCostManaPerSecondByLevel"], "SharedCostManaPerSecondByLevel")
    cost_scale = _vector(raw["SharedCostScaleByLevel"], "SharedCostScaleByLevel", positive=True)
    ad = _number(raw["NormalizedFreshAD"], "NormalizedFreshAD", positive=True)
    ap = _number(raw["NormalizedFreshAP"], "NormalizedFreshAP", positive=True)
    if ad != 1 or ap != 1:
        raise ValueError("unreviewed native normalized baseline")
    if not all(math.isfinite(health * s + b) for s, b in zip(scales, cost_hp, strict=True)):
        raise ValueError("native derived health overflows")
    return NativeLevelProfile(ident, maximum, fresh, health, scales, damage, tier,
                              cost_hp, cost_mana, cost_scale, ad, ap,
                              raw["WholeFourthPrincipalApproved"],
                              parse_cast_protocol(raw.get("CastProtocol"), data_id=ident))


@dataclass(frozen=True)
class NativeLevelProgram:
    name: str
    op: str
    channel: int
    magnitude: int
    unapply_when_leaving: tuple[str, ...] = ()
    actor_base_route_resolved: bool = True

    def __post_init__(self):
        if (not isinstance(self.name, str) or not self.name.strip()
                or self.name != self.name.strip() or self.op not in ("Additive", "Maximum")
                or type(self.channel) is not int or self.channel != 1
                or type(self.magnitude) is not int or self.magnitude <= 0
                or type(self.unapply_when_leaving) is not tuple
                or any(not isinstance(x, str) or not x.strip() or x != x.strip()
                       for x in self.unapply_when_leaving)
                or len(set(self.unapply_when_leaving)) != len(self.unapply_when_leaving)
                or type(self.actor_base_route_resolved) is not bool):
            raise ValueError("typed native level program is malformed")


def parse_program(name, raw):
    required = {"Attribute", "Op", "Channel", "Magnitude"}
    optional = {"Stacking", "UnapplyWhenLeaving", "ActorBaseRouteResolved"}
    if (not isinstance(raw, Mapping) or not required <= set(raw)
            or set(raw) - required - optional or raw["Attribute"] != "Level"):
        raise ValueError("native level source program fields differ")
    if "Stacking" in raw and raw["Stacking"] != "IndependentActiveHandle":
        raise ValueError("unsupported native level stacking")
    if raw["Op"] not in ("Additive", "Maximum"):
        raise ValueError("unsupported native level operation")
    if type(raw["Channel"]) is not int or raw["Channel"] != 1:
        raise ValueError("unsupported native level channel")
    magnitude = _number(raw["Magnitude"], "level magnitude", positive=True)
    if not magnitude.is_integer():
        raise ValueError("level magnitude must be integral")
    phases = raw.get("UnapplyWhenLeaving", [])
    if not isinstance(phases, (list, tuple)):
        raise ValueError("native cleanup phases must be a sequence")
    return NativeLevelProgram(name, raw["Op"], raw["Channel"], int(magnitude),
                              tuple(phases), raw.get("ActorBaseRouteResolved", True))


@dataclass(frozen=True)
class NativeLevelCatalog:
    def __deepcopy__(self, memo):
        return self

    profiles: Mapping[str, NativeLevelProfile]
    programs: Mapping[str, NativeLevelProgram]

    def __post_init__(self):
        if (not isinstance(self.profiles, Mapping) or not self.profiles
                or not isinstance(self.programs, Mapping) or not self.programs):
            raise ValueError("typed native catalog keyset differs")
        for key, value in self.profiles.items():
            if not isinstance(value, NativeLevelProfile) or value.data_id != key:
                raise ValueError("typed native catalog profile differs")
            _validate_profile(value)
        for key, value in self.programs.items():
            if not isinstance(value, NativeLevelProgram) or value.name != key:
                raise ValueError("typed native catalog program differs")
            value.__post_init__()
        object.__setattr__(self, "profiles", MappingProxyType(dict(self.profiles)))
        object.__setattr__(self, "programs", MappingProxyType(dict(self.programs)))


def parse_catalog(raw):
    if raw is None:
        return None
    _keys(raw, ("version", "profiles", "programs"), "native level catalog")
    if type(raw["version"]) is not int or raw["version"] != 1:
        raise ValueError("unsupported native level catalog version")
    profiles, programs = raw["profiles"], raw["programs"]
    if not isinstance(profiles, Mapping) or not profiles:
        raise ValueError("native catalog profiles must be a nonempty mapping")
    if not isinstance(programs, Mapping) or not programs:
        raise ValueError("native catalog programs must be a nonempty mapping")
    parsed = {key: parse_profile(value, data_id=key) for key, value in profiles.items()}
    if any(value is None for value in parsed.values()):
        raise ValueError("native catalog cannot contain absent profiles")
    return NativeLevelCatalog(MappingProxyType(parsed), MappingProxyType({
        name: parse_program(name, value) for name, value in programs.items()}))


def _owned_level(unit):
    return _integer(unit.star_level, "owned star", 1, 3)


def native_level(unit):
    state = getattr(unit, "_native_level_state", None)
    if state is None:
        return _owned_level(unit)
    if not isinstance(state, NativeLevelState) or not isinstance(state.runtime, NativeLevelRuntime):
        raise ValueError("malformed native level state")
    if state.unit is not unit or not state.runtime._valid_state(state):
        return _owned_level(unit)
    return state.effective_level


class UnsupportedNativeLevel(ValueError):
    """Source numerical references do not authorize a missing principal."""


@dataclass(frozen=True, eq=False)
class NativeLevelHandle:
    runtime: Any = field(repr=False)
    serial: int
    target: Any = field(repr=False)
    target_generation: int
    provider: Any = field(repr=False)
    provider_generation: int
    program: NativeLevelProgram
    phase_owner: Any = field(repr=False)
    stat_only: bool = False


@dataclass(frozen=True)
class NativeLevelState:
    runtime: Any = field(repr=False)
    unit: Any = field(repr=False)
    generation: int
    base_stat_level: int
    level_max: int
    effective_level: int
    handles: tuple[NativeLevelHandle, ...] = ()


@dataclass(frozen=True)
class NativeLevelChange:
    unit: Any = field(repr=False)
    before: int
    after: int
    handle: NativeLevelHandle | None
    reason: str


class NativeLevelRuntime:
    def __init__(self, sim, catalog=None):
        if catalog is None:
            catalog = getattr(sim.data, "native_unit_levels", None)
        if catalog is not None and not isinstance(catalog, NativeLevelCatalog):
            raise ValueError("native level runtime needs a typed catalog")
        self.sim, self.catalog = sim, catalog
        self.states = {}
        self.handles = {}
        self._subscribers = {}
        self._serial = 0
        self._closed = False
        self._closing = False
        self._notifying = False

    def cast_protocol(self, unit):
        """Source tag facts require the original attached catalog and current ability."""
        state = getattr(unit, "_native_level_state", None)
        profile = unit.champion.native_level_profile
        if (not isinstance(state, NativeLevelState) or state.unit is not unit or not self._valid_state(state)
                or self.catalog is None or profile is None
                or self.catalog.profiles.get(unit.champion.id) is not profile):
            return None
        protocol = profile.cast_protocol
        ability = unit.champion.ability
        if protocol is None or ability is None or ability.effect_id != protocol.effect_id:
            return None
        return protocol

    def _identity(self, unit):
        prepared = getattr(self.sim, "_prepared_unit_generations", {}).get(unit.uid)
        return (not self._closed and self.sim.by_uid.get(unit.uid) is unit
                and prepared is not None and prepared[0] is unit
                and prepared[1] == unit._combat_generation
                and any(body is unit for body in self.sim.units)
                and unit.team in (0, 1)
                and any(body is unit for body in self.sim.teams[unit.team]))

    def _valid_state(self, state):
        return (state.runtime is self and self._identity(state.unit)
                and state.unit._combat_generation == state.generation
                and getattr(state.unit, "_native_level_state", None) is state
                and self.states.get(state.unit.uid) is state)

    def attach(self, unit, *, clone_source=None):
        profile = getattr(unit.champion, "native_level_profile", None)
        if profile is None:
            return None
        if not isinstance(profile, NativeLevelProfile) or profile.data_id != unit.champion.id:
            raise ValueError("untyped or mismatched native profile")
        if (self.catalog is None
                or self.catalog.profiles.get(unit.champion.id) is not profile):
            raise ValueError("native profile lacks exact catalog authority")
        if not self._identity(unit):
            raise ValueError("foreign native level unit")
        previous = getattr(unit, "_native_level_state", None)
        if previous is not None:
            if isinstance(previous, NativeLevelState) and previous.unit is unit and self._valid_state(previous):
                return previous
            raise ValueError("stale or foreign native level state")
        owned = _owned_level(unit)
        if clone_source is not None:
            if (not unit.is_summon or clone_source is unit or clone_source.team != unit.team
                    or clone_source.champion is not unit.champion):
                raise ValueError("native level clone needs its physical source")
            owned = self._state(clone_source).base_stat_level
        elif getattr(unit, "owned_fourth_star", False):
            # Owned four-star base level (doc 99 entry 161.80, P-owned4).
            if not _fourth_principal_approved(unit, self.sim.data):
                raise UnsupportedNativeLevel("owned four-star needs an approved fourth principal")
            owned = 4
        state = NativeLevelState(self, unit, unit._combat_generation, owned,
                                 profile.native_level_max, owned)
        unit._native_level_state = state
        self.states[unit.uid] = state
        unit._invalidate()
        return state

    def _state(self, unit):
        state = getattr(unit, "_native_level_state", None)
        if not isinstance(state, NativeLevelState) or state.unit is not unit or not self._valid_state(state):
            raise ValueError("native level target is not attached to this fight")
        return state

    @staticmethod
    def _reduce(state, handles):
        additive = sum(h.program.magnitude for h in handles if h.program.op == "Additive")
        floors = [h.program.magnitude for h in handles if h.program.op == "Maximum"]
        return min(state.level_max, max(0, state.base_stat_level + additive, *floors))

    def _commit(self, state, handles, handle, reason):
        level = self._reduce(state, handles)
        unit = state.unit
        before_max = unit.derived_stats().max_health
        updated = NativeLevelState(self, unit, state.generation, state.base_stat_level,
                                   state.level_max, level, tuple(handles))
        unit._native_level_state = updated
        self.states[unit.uid] = updated
        unit._invalidate()
        self.sim.allocate_max_health_delta(unit, before_max)
        event = NativeLevelChange(unit, state.effective_level, level, handle, reason)
        if (level != state.effective_level and not self._notifying
                and not getattr(self.sim, "_disposing_native_levels", False)):
            self._notifying = True
            try:
                for callback in tuple(self._subscribers.get(unit.uid, ())):
                    # Reentrant mutation is committed but cannot recursively notify.
                    if not self._valid_state(updated):
                        break
                    callback(event)
            finally:
                self._notifying = False
        return updated

    def apply(self, target, *, program, provider, phase_owner=None, stat_only=False):
        if type(stat_only) is not bool:
            raise ValueError("stat_only must be bool")
        if self._closing:
            raise ValueError("native level runtime is resetting")
        state = self._state(target)
        if not self._identity(provider):
            raise ValueError("foreign native level provider")
        if self.catalog is None or not isinstance(program, str) or program not in self.catalog.programs:
            raise ValueError("unknown native source program")
        source = self.catalog.programs[program]
        if not isinstance(source, NativeLevelProgram) or source.name != program:
            raise ValueError("native program lacks exact catalog authority")
        if source.unapply_when_leaving and phase_owner is None:
            raise ValueError("source phase owner is required")
        # Fresh Elder actor initialization remains a distinct unresolved source gate.
        if not source.actor_base_route_resolved and not stat_only:
            raise UnsupportedNativeLevel("fresh Elder native base route remains unresolved")
        handle = NativeLevelHandle(self, self._serial + 1, target, state.generation,
                                   provider, provider._combat_generation, source,
                                   phase_owner, stat_only)
        level = self._reduce(state, (*state.handles, handle))
        if level == 4 and not _fourth_principal_approved(target, self.sim.data) and not stat_only:
            raise UnsupportedNativeLevel("fourth principal is not approved")
        self._serial += 1
        self.handles[handle.serial] = handle
        self._commit(state, (*state.handles, handle), handle, "apply")
        return handle

    def remove(self, handle):
        if (not isinstance(handle, NativeLevelHandle) or handle.runtime is not self
                or self.handles.get(handle.serial) is not handle):
            return False
        state = getattr(handle.target, "_native_level_state", None)
        if not isinstance(state, NativeLevelState) or state.unit is not handle.target or not self._valid_state(state):
            return False
        if handle.target._combat_generation != handle.target_generation:
            return False
        self.handles.pop(handle.serial)
        self._commit(state, tuple(h for h in state.handles if h is not handle), handle, "remove")
        return True

    def leave_phase(self, phase_owner, phase="Combat"):
        if not isinstance(phase, str) or not phase.strip() or phase != phase.strip():
            raise ValueError("phase must be named")
        if phase_owner is None:
            raise ValueError("phase owner required")
        for handle in tuple(self.handles.values()):
            if handle.phase_owner is phase_owner and phase in handle.program.unapply_when_leaving:
                self.remove(handle)

    def subscribe(self, target, callback: Callable):
        self._state(target)
        if not callable(callback):
            raise ValueError("native level callback must be callable")
        self._subscribers.setdefault(target.uid, []).append(callback)
        return callback

    def unsubscribe(self, target, callback: Callable):
        """Remove one exact listener from this original fight body."""
        if not callable(callback):
            raise ValueError("native level callback must be callable")
        state = getattr(target, "_native_level_state", None)
        if not isinstance(state, NativeLevelState) or state.unit is not target or not self._valid_state(state):
            return False
        callbacks = self._subscribers.get(target.uid, ())
        for index, current in enumerate(callbacks):
            if current is callback:
                callbacks.pop(index)
                if not callbacks:
                    self._subscribers.pop(target.uid, None)
                return True
        return False

    def ensure_combat_ready(self):
        """Stat-only reference inspection never authorizes a missing principal."""
        for state in tuple(self.states.values()):
            if (self._valid_state(state) and state.effective_level == 4
                    and not _fourth_principal_approved(state.unit, self.sim.data)):
                raise UnsupportedNativeLevel("stat-only fourth level cannot enter combat")

    def reset(self):
        if self._closed or self._closing:
            return
        self._closing = True
        failure = None
        try:
            for state in tuple(self.states.values()):
                if self._valid_state(state):
                    try:
                        self._commit(state, (), None, "reset")
                    except Exception as error:
                        if failure is None:
                            failure = error
        finally:
            for state in tuple(self.states.values()):
                if (getattr(state.unit, "_native_level_state", None) is state
                        and state.unit._combat_generation == state.generation):
                    state.unit._native_level_state = None
                    state.unit._invalidate()
            self._closed = True
            self._closing = False
            self.handles.clear()
            self.states.clear()
            self._subscribers.clear()
        if failure is not None:
            raise failure


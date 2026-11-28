"""Optional original-actor native damage frames and synchronous phase events.

Source hierarchy tags are authored per application. A causal parent id is an
attribution fact and never supplies tags, crit state, or damage multipliers.
"""
from __future__ import annotations

import math
from contextlib import contextmanager
from dataclasses import dataclass


def tag_matches(tags, required):
    return any(tag == required or tag.startswith(required + '.') for tag in tags)


def _tags(values):
    if not isinstance(values, (tuple, list, set, frozenset)) or any(
            type(value) is not str or not value or value.strip() != value for value in values):
        raise ValueError('native damage tags must be explicit nonempty strings')
    return frozenset(values)


def amount_value(value):
    try:
        valid = type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError('native damage amount must be finite and nonnegative')
    return float(value)


@dataclass(frozen=True)
class NativeDamageSpec:
    source_tag: str | None
    type_tag: str
    specifier_tags: frozenset[str] = frozenset()
    crit_condition: str | None = None
    spec_tags: frozenset[str] = frozenset()
    causal_parent_application_id: int | None = None
    source_item_instance_uid: int | None = None

    def __post_init__(self):
        for value, prefix in ((self.source_tag, 'Damage.Source.'), (self.type_tag, 'Damage.Type.')):
            if value is None and prefix == 'Damage.Source.':
                continue
            if type(value) is not str or not value.startswith(prefix) or value.strip() != value:
                raise ValueError('native damage source/type tag is invalid')
        if self.crit_condition is not None and (type(self.crit_condition) is not str
                or not self.crit_condition.startswith('Damage.CritCondition.')):
            raise ValueError('native damage crit condition is invalid')
        parent = self.causal_parent_application_id
        if parent is not None and (type(parent) is not int or parent < 1):
            raise ValueError('native damage causal parent is invalid')
        item = self.source_item_instance_uid
        if item is not None and (type(item) is not int or item < 0):
            raise ValueError('native damage physical item identity is invalid')
        object.__setattr__(self, 'specifier_tags', _tags(self.specifier_tags))
        object.__setattr__(self, 'spec_tags', _tags(self.spec_tags))

    @property
    def packet_tags(self):
        condition = () if self.crit_condition is None else (self.crit_condition,)
        source = () if self.source_tag is None else (self.source_tag,)
        return frozenset((*source, self.type_tag, *self.specifier_tags, *condition))


@dataclass(frozen=True)
class NativeActorIdentity:
    original: object
    uid: int
    generation: int


@dataclass(frozen=True)
class NativeDamageEvent:
    sim: object
    application_id: int
    phase: str
    source: object | None
    target: object
    source_identity: NativeActorIdentity | None
    target_identity: NativeActorIdentity
    native_spec: NativeDamageSpec
    amount: float
    is_crit: bool
    pre_crit_damage: float | None
    pre_mitigated: float | None
    post_mitigated: float | None
    post_apply_damage: float | None
    damage_remaining: float | None
    absorbed: float | None
    hp_lost: float | None
    native_semantics: bool
    source_effects_allowed: bool
    health_delta: float | None = None

    @property
    def damage_specifier_tags(self):
        return self.native_spec.specifier_tags

    @property
    def packet_tags(self):
        result = ('Damage.Result.WasCrit',) if self.is_crit else ()
        return self.native_spec.packet_tags | frozenset(result)

    @property
    def source_item_instance_uid(self):
        return self.native_spec.source_item_instance_uid


class NativeDamageFrame:
    def __init__(self, bus, identity, source, target, spec, amount, native_semantics=True,
                 source_effects_allowed=True):
        self.bus, self.application_id = bus, identity
        self.source = bus.identity(source) if source is not None else None
        self.target = bus.identity(target)
        self.spec = spec
        self.native_semantics = native_semantics
        self.source_effects_allowed = source_effects_allowed
        self.phase = None
        self.amount = amount_value(amount)
        self.is_crit = False
        self.pre_crit_damage = self.pre_mitigated = self.post_mitigated = None
        self.post_apply_damage = self.damage_remaining = self.absorbed = self.hp_lost = None
        self.health_delta = None

    def valid(self):
        return all(self.bus.is_current(value) for value in (self.source, self.target) if value is not None)

    def emit(self, phase):
        if not self.valid():
            raise ValueError('native damage original actor/generation differs')
        self.phase = phase
        previous = self.bus._dispatching
        previous_event = self.bus._active_event
        self.bus._dispatching = self
        try:
            for observer in tuple(self.bus.observers):
                event = NativeDamageEvent(self.bus.sim, self.application_id, phase,
                                          self.source.original if self.source else None, self.target.original,
                                          self.source, self.target, self.spec, self.amount, self.is_crit,
                                          self.pre_crit_damage, self.pre_mitigated, self.post_mitigated,
                                          self.post_apply_damage, self.damage_remaining, self.absorbed, self.hp_lost,
                                          self.native_semantics, self.source_effects_allowed, self.health_delta)
                self.bus._active_event = event
                observer(event)
                if not self.valid():
                    raise ValueError('native damage callback changed original actor generation')
        finally:
            self.bus._dispatching = previous
            self.bus._active_event = previous_event
        return self.amount


class NativeDamageBus:
    def __init__(self, sim):
        self.sim = sim
        self.observers = []
        self._sequence = 0
        self._dispatching = None
        self._active_event = None

    def identity(self, unit):
        uid, generation = getattr(unit, 'uid', None), getattr(unit, '_combat_generation', None)
        if type(uid) is not int or type(generation) is not int:
            raise ValueError('native damage requires actual prepared actor')
        value = NativeActorIdentity(unit, uid, generation)
        if not self.is_current(value):
            raise ValueError('native damage requires actual prepared actor')
        return value

    def is_current(self, identity):
        unit = identity.original
        prepared = self.sim._prepared_unit_generations.get(identity.uid)
        return (prepared is not None and prepared[0] is unit and prepared[1] == identity.generation
                and unit.uid == identity.uid and unit._combat_generation == identity.generation
                and self.sim.by_uid.get(identity.uid) is unit
                and any(value is unit for value in self.sim.units))

    def subscribe(self, callback):
        if not callable(callback):
            raise ValueError('native damage observer must be callable')
        if not any(value is callback for value in self.observers):
            self.observers.append(callback)

    def unsubscribe(self, callback):
        self.observers[:] = [value for value in self.observers if value is not callback]

    def adjust(self, application_id, amount):
        frame = self._dispatching
        if (frame is None or type(application_id) is not int or frame.application_id != application_id
                or not frame.valid() or frame.phase not in
                ('PreCalculation', 'NativePreCritMultiplier', 'PreMitigation', 'PreApply')):
            raise ValueError('native damage payload requires exact active application')
        frame.amount = amount_value(amount)

    def is_active_event(self, event):
        frame = self._dispatching
        return (event is self._active_event and type(event) is NativeDamageEvent
                and frame is not None and frame.valid() and event.sim is self.sim
                and event.application_id == frame.application_id
                and event.phase == frame.phase and event.native_spec is frame.spec)

    @contextmanager
    def application(self, source, target, spec, amount, *, native_semantics=True,
                    source_effects_allowed=True):
        if type(spec) is not NativeDamageSpec:
            raise ValueError('native damage spec must be typed')
        spec.__post_init__()
        if type(native_semantics) is not bool or type(source_effects_allowed) is not bool:
            raise ValueError('native damage frame policies must be boolean')
        # Identity/type/amount rejection precedes application IDs and all RNG.
        source_identity = self.identity(source) if source is not None else None
        self.identity(target)
        amount_value(amount)
        self._sequence += 1
        frame = NativeDamageFrame(self, self._sequence, source_identity.original if source_identity else None,
                                  target, spec, amount, native_semantics, source_effects_allowed)
        yield frame

"""Source-bound shield phases with explicit caster and original-actor authority."""
from __future__ import annotations

import struct
from contextlib import contextmanager
from dataclasses import dataclass

from engine.native_damage import NativeDamageBus, NativeDamageFrame, _tags, amount_value

NATIVE_SHIELD_MINIMUM = struct.unpack('<f', bytes.fromhex('17b7d138'))[0]


@dataclass(frozen=True)
class NativeShieldSpec:
    source_tag: str
    skip_multipliers: bool = False
    crit_condition: str | None = None
    specifier_tags: frozenset[str] = frozenset()
    source_item_instance_uid: int | None = None

    def __post_init__(self):
        if (type(self.source_tag) is not str or not self.source_tag.startswith('Shield.Source.')
                or self.source_tag.strip() != self.source_tag or type(self.skip_multipliers) is not bool):
            raise ValueError('native shield source/policy is invalid')
        if self.crit_condition is not None:
            raise ValueError('native positive shield crit conditions are not implemented')
        item = self.source_item_instance_uid
        if item is not None and (type(item) is not int or item < 0):
            raise ValueError('native shield physical item identity is invalid')
        object.__setattr__(self, 'specifier_tags', _tags(self.specifier_tags))


@dataclass(frozen=True)
class NativeShieldEvent:
    sim: object
    application_id: int
    phase: str
    source: object | None
    target: object
    source_identity: object | None
    target_identity: object
    native_spec: NativeShieldSpec | None
    amount: float
    calculated_amount: float | None
    outgoing_multiplier: float | None
    incoming_multiplier: float | None
    accepted: bool | None
    applied_shield: object | None
    native_semantics: bool

    @property
    def source_item_instance_uid(self):
        return self.native_spec.source_item_instance_uid if self.native_spec is not None else None


class NativeShieldFrame(NativeDamageFrame):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.calculated_amount = None
        self.outgoing_multiplier = self.incoming_multiplier = None
        self.accepted = self.applied_shield = None

    def emit(self, phase):
        if not self.valid():
            raise ValueError('native shield original actor/generation differs')
        self.phase = phase
        previous, previous_event = self.bus._dispatching, self.bus._active_event
        self.bus._dispatching = self
        try:
            for observer in tuple(self.bus.observers):
                event = NativeShieldEvent(self.bus.sim, self.application_id, phase,
                                          self.source.original if self.source else None, self.target.original,
                                          self.source, self.target, self.spec, self.amount, self.calculated_amount,
                                          self.outgoing_multiplier, self.incoming_multiplier, self.accepted,
                                          self.applied_shield, self.native_semantics)
                self.bus._active_event = event
                observer(event)
                if not self.valid():
                    raise ValueError('native shield callback changed original actor generation')
        finally:
            self.bus._dispatching, self.bus._active_event = previous, previous_event
        return self.amount


class NativeShieldBus(NativeDamageBus):
    def adjust(self, application_id, amount):
        frame = self._dispatching
        if (frame is None or type(application_id) is not int or application_id != frame.application_id
                or not frame.valid() or frame.phase not in ('PreCalculation', 'PreMultipliers', 'PreApply')):
            raise ValueError('native shield payload requires exact active application')
        frame.amount = amount_value(amount)

    def is_active_event(self, event):
        frame = self._dispatching
        return (event is self._active_event and type(event) is NativeShieldEvent
                and frame is not None and frame.valid() and event.sim is self.sim
                and event.application_id == frame.application_id and event.phase == frame.phase
                and event.native_spec is frame.spec)

    @contextmanager
    def application(self, source, target, spec, amount, *, native_semantics=True):
        if spec is not None:
            if type(spec) is not NativeShieldSpec:
                raise ValueError('native shield spec must be typed')
            spec.__post_init__()
        if type(native_semantics) is not bool or (native_semantics and spec is None):
            raise ValueError('native shield semantics require explicit spec')
        if source is not None:
            self.identity(source)
        self.identity(target)
        amount_value(amount)
        self._sequence += 1
        yield NativeShieldFrame(self, self._sequence, source, target, spec, amount, native_semantics)

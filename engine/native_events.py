"""Authenticated observations of actual committed gameplay facts.

Combat owns emission and attribution. This bus never infers a source or tags
from a status label, provider UID, or a target's existing tags. ``None`` tags
mean unknown; an empty frozen set means explicitly known empty.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from engine.combat_ownership import DeathIdentity
from engine.native_damage import NativeActorIdentity, NativeDamageBus
from engine.unit import StatusEffect


def _text(value):
    if type(value) is not str or not value or value.strip() != value:
        raise ValueError("native event metadata requires explicit nonempty strings")
    return value


def _integer(value, *, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError("native event identity/count requires a nonnegative integer")
    return value


def _optional_integer(value, *, minimum=0):
    return None if value is None else _integer(value, minimum=minimum)


def _amount(value):
    try:
        valid = type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError("native event committed amount must be finite and nonnegative")
    return float(value)


def _tags(values):
    if values is None:
        return None
    if not isinstance(values, (tuple, list, set, frozenset)):
        raise ValueError("native event tags require an explicit collection or unknown None")
    return frozenset(_text(value) for value in values)


def _freeze(value, ancestry=()):
    if value is None or type(value) in (bool, int, str):
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise ValueError("native event params must contain finite data")
        return value
    if id(value) in ancestry:
        raise ValueError("native event params cannot contain cycles")
    ancestry = (*ancestry, id(value))
    if isinstance(value, Mapping):
        if any(type(key) is not str for key in value):
            raise ValueError("native event parameter keys must be strings")
        return MappingProxyType({key:_freeze(part, ancestry) for key,part in value.items()})
    if isinstance(value, (tuple, list)):
        return tuple(_freeze(part, ancestry) for part in value)
    raise ValueError("native event params must be immutable data snapshots")


@dataclass(frozen=True)
class NativeGameplayEvent:
    sim: object
    event_id: int
    kind: str
    source: object | None
    target: object | None
    source_identity: NativeActorIdentity | None
    target_identity: NativeActorIdentity | None
    source_death_serial: int | None
    target_death_serial: int | None
    native_spec: object | None
    source_effects_allowed: bool


@dataclass(frozen=True)
class NativeCastActivationEvent(NativeGameplayEvent):
    activation_id: int
    ability: object
    ability_effect_id: str
    params: Mapping
    star_level: int
    mana_committed: float
    source_kind: str
    ability_tags: frozenset[str] | None


@dataclass(frozen=True)
class NativeStatusAcceptedEvent(NativeGameplayEvent):
    status: StatusEffect
    accepted: bool
    accepted_stun: bool
    accepted_knockup: bool
    effect_asset_tags: frozenset[str] | None
    granted_tags: frozenset[str] | None
    application_id: int | None
    source_item_instance_uid: int | None


@dataclass(frozen=True)
class NativeDeathEvent(NativeGameplayEvent):
    death_serial: int
    death_witness: DeathIdentity
    killer: object | None
    killer_identity: NativeActorIdentity | None
    killer_death_serial: int | None
    application_id: int | None


@dataclass(frozen=True)
class NativeTakedownEvent(NativeDeathEvent):
    pass


_KINDS = {"cast":NativeCastActivationEvent, "status":NativeStatusAcceptedEvent,
          "death":NativeDeathEvent, "takedown":NativeTakedownEvent}


class NativeGameplayEventBus(NativeDamageBus):
    """One synchronous bus with original-actor and exact active-object authority.

    Observer registration is by identity. Each dispatch snapshots its listeners;
    subscription changes affect later/nested dispatches. Actor lifetime changes
    stop later listeners safely. Exceptions restore the previous nested context.
    """
    def __init__(self, sim):
        super().__init__(sim)
        self._activation_sequence = 0
        self._death_claims = {}

    def _serial(self, unit):
        return _integer(self.sim._death_serials.get(unit.uid, 0))

    def _base(self, kind, source, target, native_spec, source_effects_allowed):
        if type(source_effects_allowed) is not bool:
            raise ValueError("native event source effects policy must be boolean")
        source_identity = None if source is None else self.identity(source)
        target_identity = None if target is None else self.identity(target)
        return dict(sim=self.sim, event_id=self._sequence+1, kind=kind,
            source=source, target=target, source_identity=source_identity, target_identity=target_identity,
            source_death_serial=None if source is None else self._serial(source),
            target_death_serial=None if target is None else self._serial(target),
            native_spec=native_spec, source_effects_allowed=source_effects_allowed)

    def _valid(self, event):
        if (type(event) is not _KINDS.get(event.kind) or event.sim is not self.sim):
            return False
        for unit,identity,serial in ((event.source,event.source_identity,event.source_death_serial),
                                     (event.target,event.target_identity,event.target_death_serial)):
            if unit is None:
                if identity is not None or serial is not None:
                    return False
            elif (identity is None or identity.original is not unit or not self.is_current(identity)
                    or self._serial(unit) != serial):
                return False
        if isinstance(event, NativeDeathEvent):
            if not self._death_current(event.target, event.death_serial, event.death_witness):
                return False
            if event.killer is not None and (event.killer_identity.original is not event.killer
                    or not self.is_current(event.killer_identity)
                    or self._serial(event.killer) != event.killer_death_serial):
                return False
        return True

    def is_active_event(self, event):
        return event is self._active_event and type(event) in _KINDS.values() and self._valid(event)

    def _emit(self, event, claim=None):
        if not self._valid(event):
            raise ValueError("native event actor authority changed before dispatch")
        if claim is not None:
            if claim in self._death_claims:
                return None
            # Claim before any observer may reenter the same actual death.
            self._death_claims[claim] = event.death_witness
        self._sequence += 1
        if type(event) is NativeCastActivationEvent:
            self._activation_sequence += 1
        previous = self._active_event
        self._active_event = event
        try:
            for observer in tuple(self.observers):
                if not self._valid(event):
                    break
                observer(event)
        finally:
            self._active_event = previous
        return event

    def _cast_event(self, source, *, ability, params, star_level, mana_committed, source_kind,
                    ability_tags=None, native_spec=None, source_effects_allowed=True):
        base = self._base("cast", source, None, native_spec, source_effects_allowed)
        if (source is None or ability is None or ability is not source.champion.ability
                or params is not ability.params or not isinstance(params, Mapping)):
            raise ValueError("native cast requires actual source ability and parameters")
        star_level = _integer(star_level, minimum=1)
        if star_level > 4:
            raise ValueError("native cast execution level outside supported domain")
        event = NativeCastActivationEvent(**base, activation_id=self._activation_sequence+1,
            ability=ability, ability_effect_id=_text(ability.effect_id), params=_freeze(params),
            star_level=star_level, mana_committed=_amount(mana_committed),
            source_kind=_text(source_kind), ability_tags=_tags(ability_tags))
        return event

    def validate_cast(self, source, **metadata):
        """Pure metadata/admission preflight before Combat commits resources."""
        self._cast_event(source, **metadata)

    def emit_cast(self, source, **metadata):
        return self._emit(self._cast_event(source, **metadata))

    def _status_event(self, source, target, *, status, effect_asset_tags=None, granted_tags=None,
                      accepted_stun=False, accepted_knockup=False, application_id=None,
                      native_spec=None, source_item_instance_uid=None, source_effects_allowed=True,
                      require_attached=True):
        base = self._base("status", source, target, native_spec, source_effects_allowed)
        if (target is None or not isinstance(status, StatusEffect)
                or (require_attached and not any(value is status for value in target.status_effects))):
            raise ValueError("native accepted status must be the actual attached object")
        if type(accepted_stun) is not bool or type(accepted_knockup) is not bool:
            raise ValueError("native accepted CC flags must be boolean")
        event = NativeStatusAcceptedEvent(**base, status=status, accepted=True,
            accepted_stun=accepted_stun, accepted_knockup=accepted_knockup,
            effect_asset_tags=_tags(effect_asset_tags), granted_tags=_tags(granted_tags),
            application_id=_optional_integer(application_id, minimum=1),
            source_item_instance_uid=_optional_integer(source_item_instance_uid))
        return event

    def validate_status(self, source, target, **metadata):
        """Pure preflight; acceptance still requires exact attachment at emission."""
        if "require_attached" in metadata:
            raise ValueError("native status attachment authority is not caller metadata")
        self._status_event(source, target, **metadata, require_attached=False)

    def emit_status(self, source, target, **metadata):
        if "require_attached" in metadata:
            raise ValueError("native status attachment authority is not caller metadata")
        return self._emit(self._status_event(source, target, **metadata))

    def validate_death_metadata(self, *, application_id=None, source_effects_allowed=True):
        """Validate explicit packet metadata before Combat settles a death."""
        _optional_integer(application_id, minimum=1)
        if type(source_effects_allowed) is not bool:
            raise ValueError("native event source effects policy must be boolean")

    def _death_current(self, target, serial, witness):
        return (type(witness) is DeathIdentity and witness.sim is self.sim and witness.unit is target
                and witness.generation == target._combat_generation and witness.serial == serial
                and self.sim._death_witnesses.get(target.uid) is witness and self._serial(target) == serial)

    def _death(self, kind, source, target, death_serial, killer, application_id, native_spec, allowed):
        base = self._base(kind, source, target, native_spec, allowed)
        death_serial = _integer(death_serial, minimum=1)
        if target is None:
            raise ValueError("native death requires the actual target")
        witness = self.sim._death_witnesses.get(target.uid)
        if not self._death_current(target, death_serial, witness):
            raise ValueError("native death requires the actual current death receipt")
        killer_identity = None if killer is None else self.identity(killer)
        event_type = _KINDS[kind]
        event = event_type(**base, death_serial=death_serial, death_witness=witness,
            killer=killer, killer_identity=killer_identity,
            killer_death_serial=None if killer is None else self._serial(killer),
            application_id=_optional_integer(application_id, minimum=1))
        claim = (kind, id(witness))
        if kind == "takedown":
            claim += (id(source), source._combat_generation)
        return self._emit(event, claim)

    def emit_death(self, source, target, *, death_serial, application_id=None,
                   native_spec=None, source_effects_allowed=True):
        return self._death("death", source, target, death_serial, source, application_id,
                           native_spec, source_effects_allowed)

    def emit_takedown(self, source, target, *, death_serial, killer=None, application_id=None,
                      native_spec=None, source_effects_allowed=True):
        if source is None:
            raise ValueError("native takedown requires actual attributed owner")
        return self._death("takedown", source, target, death_serial, killer, application_id,
                           native_spec, source_effects_allowed)

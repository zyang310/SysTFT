"""Actual paid attack-launch observations, separate from attack-applying damage."""
from dataclasses import dataclass

from engine.native_damage import NativeDamageBus, amount_value


@dataclass(frozen=True)
class NativeAttackLaunchEvent:
    sim: object
    launch_id: int
    source: object
    target: object
    source_identity: object
    target_identity: object
    attack_session: object | None
    raw_damage: float
    damage_type: object
    is_crit: bool
    source_label: str
    command: bool
    source_effects_allowed: bool = True


class NativeAttackLaunchBus(NativeDamageBus):
    def emit(self, source, target, raw, damage_type, is_crit, source_label, *, command=False):
        source_identity, target_identity = self.identity(source), self.identity(target)
        raw = amount_value(raw)
        if type(is_crit) is not bool or type(command) is not bool or type(source_label) is not str:
            raise ValueError('native attack launch metadata is invalid')
        self._sequence += 1
        event = NativeAttackLaunchEvent(self.sim, self._sequence, source, target,
                                        source_identity, target_identity, self.sim.current_attack_session(source),
                                        raw, damage_type, is_crit, source_label, command)
        previous = self._active_event
        self._active_event = event
        try:
            for observer in tuple(self.observers):
                if not self.is_current(source_identity) or not self.is_current(target_identity):
                    raise ValueError('native attack launch actor generation changed')
                observer(event)
        finally:
            self._active_event = previous
        return event

    def is_active_event(self, event):
        return (event is self._active_event and type(event) is NativeAttackLaunchEvent
                and event.sim is self.sim and self.is_current(event.source_identity)
                and self.is_current(event.target_identity))

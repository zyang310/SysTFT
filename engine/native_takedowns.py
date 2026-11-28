"""Authenticated encounter windows for the native actor-death task.

The source threshold is caller data. Prepared original actor identity and sim.t
project the native actor-ID/world-double clock protocol. Ability task lifetime,
ASC redirects and native pooling/time dilation remain separate qualifications.
"""

import math


def _nonnegative(value, label):
    try:
        valid = type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError("native takedown " + label + " must be finite and nonnegative")
    return float(value)


class NativeTakedownWindow:
    def __init__(self, sim, source, *, threshold):
        threshold = _nonnegative(threshold, "threshold")
        if not sim._native_event_actor_current(source):
            raise ValueError("native takedown requires actual credited original")
        self.sim = sim
        self.source = source
        self.generation = source._combat_generation
        self.threshold = threshold
        self._targets = {}
        self._closed = False

    def _current(self):
        return (
            not self._closed
            and self.source._combat_generation == self.generation
            and self.sim._native_event_actor_current(self.source)
        )

    def _clock(self):
        return _nonnegative(self.sim.t, "model clock")

    def observe(self, event):
        if (
            not self._current()
            or not self.sim.native_damage.is_active_event(event)
            or event.phase != "PreCalculation"
            or event.source is not self.source
            or not event.source_effects_allowed
        ):
            return False
        identity = event.target_identity
        target = event.target
        if identity.original is not target or not self.sim.native_damage.is_current(
            identity
        ):
            return False
        self._targets[target.uid] = (
            target,
            identity.generation,
            self.sim._death_serials.get(target.uid, 0),
            self._clock(),
        )
        return True

    def consume(self, event):
        if (
            not self._current()
            or not self.sim.native_events.is_active_event(event)
            or event.kind != "death"
            or event.target is None
        ):
            return False
        target = event.target
        observed = self._targets.get(target.uid)
        if observed is None:
            return False
        original, generation, serial, clock = observed
        if (
            target is not original
            or target._combat_generation != generation
            or event.death_serial != serial + 1
        ):
            return False
        elapsed = self._clock() - clock
        # A real death consumes the observed lifetime before user callbacks.
        self._targets.pop(target.uid)
        return 0 <= elapsed <= self.threshold and target.team != self.source.team

    def close(self):
        self._closed = True
        self._targets.clear()

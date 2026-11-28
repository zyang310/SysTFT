"""Fight-owned continuous mana drain with whole-second callbacks (161.37)."""

import math
from dataclasses import dataclass
from typing import Callable

from engine.hexgrid import distance


@dataclass
class ManaChannel:
    source: object
    target: object
    rate: float
    on_second: Callable
    on_elapsed: Callable | None
    elapsed: float = 0.0
    pulses: int = 0


class ManaChannels:
    def __init__(self, sim):
        self.sim = sim
        self.states: dict[int, ManaChannel] = {}

    def valid(self, state):
        source, target = state.source, state.target
        return (
            source.alive
            and source.current_hp > 0
            and not source.is_stunned
            and self.sim.by_uid.get(source.uid) is source
            and target is not None
            and target.alive
            and target.current_hp > 0
            and not target.is_untargetable
            and self.sim.by_uid.get(target.uid) is target
            and source.position is not None
            and target.position is not None
            and source.team != target.team
            and distance(source.position, target.position)
            <= source.derived_stats().attack_range
        )

    def start(self, source, target, fraction, on_second, on_elapsed=None):
        if source.uid in self.states:
            return self.states[source.uid]
        rate = source.derived_stats().max_mana * fraction
        state = ManaChannel(source, target, rate, on_second, on_elapsed)
        if (
            not math.isfinite(rate)
            or rate <= 0
            or source.current_mana <= 0
            or not self.valid(state)
        ):
            return None
        self.states[source.uid] = state
        return state

    def active(self, source):
        return source.uid in self.states

    def stop(self, source, *, expected=None):
        if expected is None or self.states.get(source.uid) is expected:
            self.states.pop(source.uid, None)

    def advance(self, dt):
        if dt <= 0:
            return
        for uid, state in tuple(self.states.items()):
            remaining = dt
            while remaining > 1e-9 and self.states.get(uid) is state:
                if not self.valid(state) or state.source.current_mana <= 1e-9:
                    self.stop(state.source, expected=state)
                    break
                until_pulse = state.pulses + 1 - state.elapsed
                chunk = min(
                    remaining, until_pulse, state.source.current_mana / state.rate
                )
                state.source.current_mana = max(
                    0.0, state.source.current_mana - state.rate * chunk
                )
                state.elapsed += chunk
                remaining -= chunk
                if state.on_elapsed is not None:
                    state.on_elapsed(chunk)
                if not self.valid(state):
                    self.stop(state.source, expected=state)
                    break
                if state.elapsed + 1e-9 >= state.pulses + 1:
                    state.pulses += 1
                    state.on_second()
                if not self.valid(state) or state.source.current_mana <= 1e-9:
                    self.stop(state.source, expected=state)

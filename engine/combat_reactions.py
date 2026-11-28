"""Fight-owned shield ends, taunts and damage-sensitive Sleep (161.31)."""

import math
from collections import deque
from dataclasses import dataclass
from typing import Callable

from engine.unit import Shield, StatusEffect, UnitInstance


@dataclass
class _Sleep:
    target: UnitInstance
    status: StatusEffect
    threshold: float
    on_wake: Callable[[], None]
    lost: float = 0.0


@dataclass
class _HealthWatch:
    source: UnitInstance
    team: int
    threshold: float
    callback: Callable
    consumed: set[int]
    recipients: frozenset[int] | None = None
    once: bool = False
    fired: bool = False


def _owns(unit, status):
    return any(current is status for current in unit.status_effects)


class CombatReactions:
    """Detach owned state before callbacks, after outer damage has settled."""

    def __init__(self, sim):
        self.sim = sim
        self.shields: dict[int, tuple[UnitInstance, Shield, Callable]] = {}
        self.sleeps: dict[int, list[_Sleep]] = {}
        self.taunts: dict[int, list[tuple[StatusEffect, UnitInstance]]] = {}
        self.depth = 0
        self.flushing = False
        self.pending_wakes: deque[_Sleep] = deque()
        self.health_watches: dict[tuple[int, str], _HealthWatch] = {}
        self.pending_health: deque[tuple[tuple[int, str], UnitInstance]] = deque()
        self.pending_health_keys: set[tuple[tuple[int, str], int]] = set()

    def watch_team_health(
        self, source, threshold, callback, *, key, recipients=None, once=False
    ):
        identity = (source.uid, key)
        if identity in self.health_watches:
            return self.health_watches[identity]
        if (
            not math.isfinite(threshold)
            or not 0 < threshold <= 1
            or not self._health_source_valid(source)
        ):
            return None
        watch = _HealthWatch(
            source,
            source.team,
            threshold,
            callback,
            set(),
            frozenset(recipients) if recipients is not None else None,
            once,
        )
        self.health_watches[identity] = watch
        return watch

    def _health_source_valid(self, source):
        return (
            source.alive
            and source.current_hp > 0
            and self.sim.by_uid.get(source.uid) is source
        )

    def damage(self, target, apply):
        # Capturing before the packet prevents a proc-applied Sleep from
        # counting the hit that installed it. Nested packets capture separately.
        before = tuple(self.sleeps.get(target.uid, ()))
        health_before = (
            target.current_hp / target.derived_stats().max_health
            if self.health_watches
            else None
        )
        self.depth += 1
        try:
            lost = apply()
            if health_before is not None and lost > 0:
                after = target.current_hp / target.derived_stats().max_health
                for identity, watch in tuple(self.health_watches.items()):
                    pending = (identity, target.uid)
                    if (
                        (not watch.once or not watch.fired)
                        and (watch.recipients is None or target.uid in watch.recipients)
                        and watch.team == target.team
                        and health_before >= watch.threshold > after
                        and target.uid not in watch.consumed
                        and pending not in self.pending_health_keys
                    ):
                        self.pending_health_keys.add(pending)
                        self.pending_health.append((identity, target))
            for state in before:
                if _owns(target, state.status):
                    state.lost += lost
            return lost
        finally:
            self.depth -= 1
            if not self.depth:
                self.flush()

    def flush(self):
        if self.depth or self.flushing:
            return
        self.flushing = True
        try:
            while True:
                ended = None
                for identity, (unit, shield, callback) in list(self.shields.items()):
                    reason = (
                        "depleted"
                        if shield.amount <= 0
                        else "expired"
                        if shield.remaining is not None and shield.remaining <= 0
                        else None
                    )
                    if not unit.alive:
                        del self.shields[identity]
                    elif reason:
                        del self.shields[identity]
                        ended = (shield, reason, callback)
                        break
                    elif not any(current is shield for current in unit.shields):
                        del self.shields[identity]
                if ended:
                    shield, reason, callback = ended
                    callback(shield, reason)
                    continue
                # All simultaneously ready sleepers detach before any wake
                # damage, so nested wake packets cannot count against them.
                for uid, states in list(self.sleeps.items()):
                    keep = []
                    for state in states:
                        target = state.target
                        if (
                            not target.alive
                            or not _owns(target, state.status)
                            or state.status.expired
                        ):
                            continue
                        if state.lost >= state.threshold:
                            target.status_effects = [
                                s
                                for s in target.status_effects
                                if s is not state.status
                            ]
                            target._invalidate()
                            self.pending_wakes.append(state)
                        else:
                            keep.append(state)
                    if keep:
                        self.sleeps[uid] = keep
                    else:
                        del self.sleeps[uid]
                if self.pending_wakes:
                    state = self.pending_wakes.popleft()
                    if state.target.alive:
                        state.on_wake()
                    continue
                if self.pending_health:
                    cohort = []
                    while self.pending_health:
                        identity, target = self.pending_health.popleft()
                        self.pending_health_keys.discard((identity, target.uid))
                        watch = self.health_watches[identity]
                        if (
                            (not watch.once or not watch.fired)
                            and target.uid not in watch.consumed
                            and self._health_source_valid(watch.source)
                            and self._health_source_valid(target)
                            and target.current_hp / target.derived_stats().max_health
                            < watch.threshold
                        ):
                            watch.fired = True
                            watch.consumed.add(target.uid)
                            cohort.append((watch, target))
                    for watch, target in cohort:
                        if self._health_source_valid(
                            watch.source
                        ) and self._health_source_valid(target):
                            watch.callback(target)
                    continue
                break
        finally:
            self.flushing = False

    def apply_sleep(self, source, target, duration, threshold, on_wake, source_label):
        if (
            not source.alive
            or not target.alive
            or duration <= 0
            or threshold <= 0
            or self.sim.by_uid.get(source.uid) is not source
            or self.sim.by_uid.get(target.uid) is not target
        ):
            return None
        status = StatusEffect(source_label or "sleep", duration, stun=True)
        self.sim.apply_status(target, status)
        if not _owns(target, status):
            return None
        self.sleeps.setdefault(target.uid, []).append(
            _Sleep(target, status, threshold, on_wake)
        )
        return status

    def apply_taunt(self, target, source, duration, source_label):
        from engine.combat import EventKind

        if (
            duration <= 0
            or not target.alive
            or not self.valid_enemy(target, source)
            or self.sim.by_uid.get(target.uid) is not target
        ):
            return None
        if target.is_cc_immune:
            self.sim.log.add(
                self.sim.t,
                self.sim.tick_index,
                EventKind.STATUS,
                target,
                source=source_label or "taunt",
                blocked_by="cc_immune",
            )
            return None
        status = StatusEffect(source_label or "taunt", duration)
        self.sim.apply_status(target, status)
        self.taunts.setdefault(target.uid, []).append((status, source))
        return status

    def valid_enemy(self, target, source):
        return (
            source.alive
            and not source.is_untargetable
            and source.position is not None
            and source.team != target.team
            and self.sim.by_uid.get(source.uid) is source
        )

    def taunt_target(self, target):
        states = self.taunts.get(target.uid)
        if not states:
            return None
        active = [
            (status, source)
            for status, source in states
            if not status.expired and _owns(target, status)
        ]
        if active:
            self.taunts[target.uid] = active
        else:
            del self.taunts[target.uid]
        return next(
            (
                source
                for _, source in reversed(active)
                if self.valid_enemy(target, source)
            ),
            None,
        )

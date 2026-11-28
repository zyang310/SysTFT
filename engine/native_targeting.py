"""Authenticated pre-selection requests and qualified paid-release Unlocks.

Native Unlock is Chrono-loop based. This engine bridges one committed paid
release to a next-target request; marker/cancellation timing remains qualified.
Consumers own their source programs, random selection and persistent caches.
"""

from dataclasses import dataclass

from engine.hexgrid import distance
from engine.native_damage import NativeDamageBus


@dataclass(frozen=True)
class NativeTargetRequest:
    sim: object
    event_id: int
    reason: str
    source: object
    source_identity: object
    source_death_serial: int
    source_position: object
    current_target_uid: int | None
    candidates: tuple
    candidate_identities: tuple
    in_range: tuple
    launch_event: object | None = None

    @property
    def phase(self):
        return self.reason


@dataclass(frozen=True)
class NativeTargetChangedEvent:
    sim: object
    event_id: int
    source: object
    source_identity: object
    source_death_serial: int
    old_target: object | None
    new_target: object | None
    old_target_identity: object | None
    new_target_identity: object | None
    old_death_serial: int | None
    new_death_serial: int | None
    reason: str

    @property
    def phase(self):
        return "TargetChanged"

    @property
    def change_id(self):
        return self.event_id


@dataclass(frozen=True)
class _Subscription:
    identity: object
    callback: object


@dataclass
class _RequestFrame:
    event: NativeTargetRequest
    epoch: int
    current_object: object
    current_generation: object
    current_death_serial: int
    candidates: dict
    choice: object = None
    spent: bool = False


class NativeTargetingBus(NativeDamageBus):
    def __init__(self, sim):
        super().__init__(sim)
        self._subscriptions = []
        self._active_sources = set()
        self._frame = None
        self._epochs = {}
        self._seen_launches = set()
        self._next_choices = {}
        self._launch_observer = self._on_launch
        self._change_subscriptions = []
        self._committed_targets = {}
        self._active_change_event = None

    def is_current(self, identity):
        unit = identity.original
        return (
            type(unit.uid) is int
            and type(unit._combat_generation) is int
            and super().is_current(identity)
        )

    def _source_valid(self, identity):
        source = identity.original
        return (
            self.is_current(identity)
            and type(source.team) is int
            and source.team in (0, 1)
            and any(unit is source for unit in self.sim.teams[source.team])
            and source.alive
            and source.current_hp > 0
            and source.position in self.sim.board
        )

    def _candidate_valid(self, source, target):
        return (
            target is not None
            and self.sim.by_uid.get(target.uid) is target
            and type(target.team) is int
            and target.team == 1 - source.team
            and any(unit is target for unit in self.sim.teams[target.team])
            and target.alive
            and target.current_hp > 0
            and target.position in self.sim.board
            and not target.is_untargetable
        )

    def subscribe(self, source, callback):
        if not callable(callback):
            raise ValueError("native targeting controller must be callable")
        identity = self.identity(source)
        if not self._source_valid(identity):
            raise ValueError(
                "native targeting requires an actual living prepared source"
            )
        if any(
            sub.identity.original is source
            and sub.callback is callback
            and sub.identity.generation == identity.generation
            for sub in self._subscriptions
        ):
            return
        first = not self._subscriptions
        self._subscriptions.append(_Subscription(identity, callback))
        if first:
            self.sim.native_attacks.subscribe(self._launch_observer)

    def unsubscribe(self, source, callback):
        self._subscriptions[:] = [
            sub
            for sub in self._subscriptions
            if not (sub.identity.original is source and sub.callback is callback)
        ]
        if not any(sub.identity.original is source for sub in self._subscriptions):
            self._next_choices.pop(source.uid, None)
        if not self._subscriptions and self.sim._native_attack_bus is not None:
            self.sim._native_attack_bus.unsubscribe(self._launch_observer)

    def subscribe_changes(self, source, callback):
        if not callable(callback):
            raise ValueError("native target-change observer must be callable")
        identity = self.identity(source)
        if not self._source_valid(identity):
            raise ValueError(
                "native target-change observer requires a living original source"
            )
        if any(
            sub.identity.original is source
            and sub.identity.generation == identity.generation
            and sub.callback is callback
            for sub in self._change_subscriptions
        ):
            return
        if not self.has_change_subscriber(source):
            target = self.sim.current_attack_target(source)
            try:
                target_identity = None if target is None else self.identity(target)
            except ValueError:
                target_identity = None
            self._committed_targets[source.uid] = (identity, target_identity, 0)
        self._change_subscriptions.append(_Subscription(identity, callback))

    def unsubscribe_changes(self, source, callback):
        self._change_subscriptions[:] = [
            sub
            for sub in self._change_subscriptions
            if not (sub.identity.original is source and sub.callback is callback)
        ]
        if not any(
            sub.identity.original is source for sub in self._change_subscriptions
        ):
            self._committed_targets.pop(source.uid, None)

    def has_change_subscriber(self, source):
        return any(
            sub.identity.original is source and self._source_valid(sub.identity)
            for sub in self._change_subscriptions
        )

    @staticmethod
    def _same_target(a, b):
        return (a is None and b is None) or (
            a is not None
            and b is not None
            and a.original is b.original
            and a.uid == b.uid
            and a.generation == b.generation
        )

    def is_active_change(self, event):
        if (
            type(event) is not NativeTargetChangedEvent
            or event is not self._active_change_event
            or event.sim is not self.sim
            or not self._source_valid(event.source_identity)
            or self.sim._death_serials.get(event.source.uid, 0)
            != event.source_death_serial
        ):
            return False
        cached = self._committed_targets.get(event.source.uid)
        if (
            cached is None
            or cached[2] != event.event_id
            or not self._same_target(cached[1], event.new_target_identity)
        ):
            return False
        if self.sim.current_attack_target(event.source) is not event.new_target:
            return False
        return event.new_target_identity is None or (
            self.is_current(event.new_target_identity)
            and self._candidate_valid(event.source, event.new_target)
            and self.sim._death_serials.get(event.new_target.uid, 0)
            == event.new_death_serial
        )

    def observe_commit(self, source, *, reason):
        """Only actual core selection/clear paths call this post-decision seam."""
        subscriptions = tuple(
            sub
            for sub in self._change_subscriptions
            if sub.identity.original is source and self._source_valid(sub.identity)
        )
        if not subscriptions:
            return False
        identity = self.identity(source)
        target = self.sim.current_attack_target(source)
        try:
            new_identity = None if target is None else self.identity(target)
        except ValueError:
            return False
        cached = self._committed_targets.get(source.uid)
        old_identity = None if cached is None else cached[1]
        if self._same_target(old_identity, new_identity):
            return False
        # Publish the committed identity before callbacks; a nested actual change
        # supersedes this event instead of repeating it or restoring stale cache.
        self._sequence += 1
        self._committed_targets[source.uid] = (identity, new_identity, self._sequence)
        event = NativeTargetChangedEvent(
            self.sim,
            self._sequence,
            source,
            identity,
            self.sim._death_serials.get(source.uid, 0),
            None if old_identity is None else old_identity.original,
            target,
            old_identity,
            new_identity,
            None
            if old_identity is None
            else self.sim._death_serials.get(old_identity.uid, 0),
            None
            if new_identity is None
            else self.sim._death_serials.get(new_identity.uid, 0),
            reason,
        )
        previous = self._active_change_event
        self._active_change_event = event
        try:
            for sub in subscriptions:
                if not self.is_active_change(event):
                    break
                sub.callback(event)
        finally:
            self._active_change_event = previous
        return True

    def has_subscriber(self, source):
        return any(
            sub.identity.original is source and self._source_valid(sub.identity)
            for sub in self._subscriptions
        )

    def invalidate(self, source):
        if self.sim.by_uid.get(getattr(source, "uid", None)) is not source:
            return False
        self._epochs[source.uid] = self._epochs.get(source.uid, 0) + 1
        return True

    def is_active_event(self, event):
        frame = self._frame
        if (
            frame is None
            or frame.event is not event
            or event is not self._active_event
            or type(event) is not NativeTargetRequest
            or event.sim is not self.sim
            or frame.spent
            or not self._source_valid(event.source_identity)
        ):
            return False
        source = event.source
        current = self.sim.by_uid.get(source.target_uid)
        return (
            self.sim._death_serials.get(source.uid, 0) == event.source_death_serial
            and source.position == event.source_position
            and source.target_uid == event.current_target_uid
            and self._epochs.get(source.uid, 0) == frame.epoch
            and current is frame.current_object
            and (
                current is None
                or (
                    type(current._combat_generation) is int
                    and current._combat_generation == frame.current_generation
                    and self.sim._death_serials.get(current.uid, 0)
                    == frame.current_death_serial
                )
            )
        )

    def commit(self, event, target):
        if not self.is_active_event(event):
            return False
        frame = self._frame
        snapshot = frame.candidates.get(getattr(target, "uid", None))
        if snapshot is None or snapshot[0].original is not target:
            return False
        identity, death_serial, position = snapshot
        if (
            not self.is_current(identity)
            or not self._candidate_valid(event.source, target)
            or self.sim._death_serials.get(target.uid, 0) != death_serial
            or target.position != position
        ):
            return False
        frame.spent = True
        frame.choice = target
        return True

    def select(self, source):
        return self._request(source, "Target")

    def _request(self, source, reason, *, launch_event=None):
        if reason not in ("Target", "Unlock"):
            raise ValueError("native targeting request reason is unsupported")
        if reason == "Unlock" and (
            self.sim._native_attack_bus is None
            or not self.sim._native_attack_bus.is_active_event(launch_event)
            or launch_event.source is not source
        ):
            raise ValueError(
                "native targeting Unlock requires exact active committed launch"
            )
        subscriptions = tuple(
            sub
            for sub in self._subscriptions
            if sub.identity.original is source and self._source_valid(sub.identity)
        )
        if not subscriptions:
            return None
        if source.uid in self._active_sources:
            raise ValueError("native targeting same-source request is reentrant")
        identity = self.identity(source)
        candidates, snapshots = [], {}
        for target in self.sim.targetable_enemies_of(source):
            if not self._candidate_valid(source, target):
                continue
            try:
                candidate_identity = self.identity(target)
            except ValueError:
                continue
            candidates.append(target)
            snapshots[target.uid] = (
                candidate_identity,
                self.sim._death_serials.get(target.uid, 0),
                target.position,
            )
        candidates = tuple(candidates)
        in_range = tuple(
            target
            for target in candidates
            if distance(source.position, target.position)
            <= source.derived_stats().attack_range
        )
        self._sequence += 1
        event = NativeTargetRequest(
            self.sim,
            self._sequence,
            reason,
            source,
            identity,
            self.sim._death_serials.get(source.uid, 0),
            source.position,
            source.target_uid,
            candidates,
            tuple(snapshots[target.uid][0] for target in candidates),
            in_range,
            launch_event,
        )
        current = self.sim.by_uid.get(source.target_uid)
        frame = _RequestFrame(
            event,
            self._epochs.get(source.uid, 0),
            current,
            getattr(current, "_combat_generation", None),
            self.sim._death_serials.get(source.target_uid, 0),
            snapshots,
        )
        previous_frame, previous_event = self._frame, self._active_event
        self._frame, self._active_event = frame, event
        self._active_sources.add(source.uid)
        try:
            for sub in subscriptions:
                if not self.is_active_event(event):
                    break
                sub.callback(event)
            if frame.choice is not None:
                # Revalidate even if callback changed state after its accepted commit.
                frame.spent = False
                choice = frame.choice
                frame.choice = None
                if self.commit(event, choice):
                    return choice
            return None
        finally:
            self._active_sources.remove(source.uid)
            self._frame, self._active_event = previous_frame, previous_event

    def _on_launch(self, event):
        bus = self.sim._native_attack_bus
        if (
            bus is None
            or not bus.is_active_event(event)
            or not self.is_current(event.source_identity)
            or not self.is_current(event.target_identity)
            or not event.source_effects_allowed
            or not self.has_subscriber(event.source)
            or event.launch_id in self._seen_launches
            or not self._candidate_valid(event.source, event.target)
        ):
            return
        self._seen_launches.add(event.launch_id)
        choice = self._request(event.source, "Unlock", launch_event=event)
        if choice is not None:
            # A receipt/cache for the NEXT request, never the paid packet's target.
            self._next_choices[event.source.uid] = (
                event.source_identity,
                self.sim._death_serials.get(event.source.uid, 0),
                self.identity(choice),
                self.sim._death_serials.get(choice.uid, 0),
            )

    def accepted_next_choice(self, source):
        cached = self._next_choices.get(getattr(source, "uid", None))
        if (
            cached is None
            or cached[0].original is not source
            or not self._source_valid(cached[0])
        ):
            return None
        identity = cached[2]
        if (
            not self.is_current(identity)
            or self.sim._death_serials.get(source.uid, 0) != cached[1]
            or self.sim._death_serials.get(identity.uid, 0) != cached[3]
        ):
            return None
        return (
            identity.original
            if self._candidate_valid(source, identity.original)
            else None
        )

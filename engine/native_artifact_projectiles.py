"""Port-owned projectile clocks with explicitly qualified headless geometry.

No native movement, arc physics, homing precedence or client conformance is
claimed. Runtime callbacks create fresh commands; initial event authority is
never reused by a delayed arrival.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass

from engine.hexgrid import Hex
from engine.native_artifacts import NativeArtifactCommand


def _require(value, message):
    if not value:
        raise ValueError("artifact projectile: " + message)


def _number(value, *, positive=False, nonnegative=False):
    try:
        valid = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        valid = False
    _require(valid, "finite nonboolean magnitude required")
    value = float(value)
    _require(not positive or value > 0, "positive magnitude required")
    _require(not nonnegative or value >= 0, "nonnegative magnitude required")
    return value


def _point(value):
    _require(
        isinstance(value, Mapping) and set(value) == {"q", "r"},
        "exact axial position required",
    )
    return (_number(value["q"]), _number(value["r"]))


def _unit_point(unit):
    value = getattr(unit, "position", None)
    _require(type(value) is Hex, "actual original position is unknown")
    return (_number(value.q), _number(value.r))


def _distance(a, b):
    dq, dr = b[0] - a[0], b[1] - a[1]
    # Algebraically the axial planar metric; hypot avoids intermediate squares.
    return _number(math.hypot(dq + dr / 2, math.sqrt(3) * dr / 2), nonnegative=True)


@dataclass
class _Job:
    handle: object
    command: NativeArtifactCommand
    source: object
    source_generation: int
    target: object
    target_generation: int
    origin: tuple
    endpoint: tuple
    segment_start: float
    deadline: float
    mode: str
    speed: float | None
    scale: float | None
    token: object = None
    version: int = 0
    notifying: bool = False
    in_deadline: bool = False


@dataclass
class _CallbackFrame:
    kind: str
    job: _Job
    target: object
    target_generation: int
    consumed: bool = False


class NativeArtifactProjectiles:
    def __init__(self, port):
        _require(
            all(
                callable(getattr(port, name, None))
                for name in ("_original", "_admit_command", "schedule_at", "cancel")
            ),
            "actual primitive port required",
        )
        self.port, self.sim = port, port.sim
        self._jobs = {}
        self._closed = False
        self._death_bus = None
        self._death_callback = self._on_death
        self._active_callback = None

    def _callback_current(self, kind, handle, target):
        frame = self._active_callback
        if (
            frame is None
            or frame.kind != kind
            or frame.job.handle is not handle
            or frame.target is not target
            or not self._source_valid(frame.job)
        ):
            return False
        if kind == "arrival":
            return (
                frame.job.target is target
                and self._original(target, frame.target_generation)
                and self._target_valid(frame.job)
            )
        # Old target can be dead/stale: that is why invalidation was emitted.
        return self._jobs.get(frame.job.handle) is frame.job and frame.job.notifying

    def is_active_arrival(self, handle, actual_original):
        return self._callback_current("arrival", handle, actual_original)

    def is_active_invalid(self, handle, old_original):
        return self._callback_current("invalid", handle, old_original)

    def _consume_callback(self, kind, handle, target):
        if not self._callback_current(kind, handle, target):
            return False
        frame = self._active_callback
        if frame.consumed:
            return False
        frame.consumed = True  # Claim BEFORE a producer may issue any effect.
        return True

    def consume_active_arrival(self, handle, actual_original):
        return self._consume_callback("arrival", handle, actual_original)

    def consume_active_invalid(self, handle, old_original):
        return self._consume_callback("invalid", handle, old_original)

    def _invoke(self, kind, job, target, callback):
        previous = self._active_callback
        frame = _CallbackFrame(kind, job, target, job.target_generation)
        self._active_callback = frame
        try:
            callback(job.handle, target)
        finally:
            self._active_callback = previous

    def _original(self, unit, generation):
        return (
            unit is not None
            and type(unit.uid) is int
            and type(generation) is int
            and type(unit._combat_generation) is int
            and self.port._original(unit.uid) is unit
            and unit._combat_generation == generation
        )

    def _source_valid(self, job):
        return not self._closed and self._original(job.source, job.source_generation)

    def _target_valid(self, job):
        target = job.target
        return (
            self._original(target, job.target_generation)
            and target.alive
            and target.current_hp > 0
            and not target.is_untargetable
        )

    def _parse(self, command):
        _require(
            type(command) is NativeArtifactCommand and command.kind == "projectile",
            "typed projectile command required",
        )
        _require(not self._closed and not self.port._closed, "port is closed")
        for name in (
            "item_instance_uid",
            "holder_combat_uid",
            "holder_generation",
            "combat_epoch",
            "target_combat_uid",
        ):
            value = getattr(command, name)
            _require(
                type(value) is int and value >= 0,
                "strict nonnegative command identity required",
            )
        identity = command.command_uid
        _require(
            type(identity) is str
            and bool(identity)
            and identity.strip() == identity
            and not any(c.isspace() for c in identity),
            "exact command UID required",
        )
        _require(
            self._original(command.holder_original_object, command.holder_generation)
            and command.holder_original_object.uid == command.holder_combat_uid,
            "original source identity/generation differs",
        )
        target = command.target_original_object
        _require(
            target is not None
            and target.uid == command.target_combat_uid
            and self.port._original(target.uid) is target,
            "original target identity differs",
        )
        for callback in (command.arrival_callback, command.on_target_invalid):
            _require(
                callback is None or callable(callback),
                "callbacks must be callable or absent",
            )
        payload = command.payload
        expected = {"chrono_package", "travel", "source_position"}
        _require(
            isinstance(payload, Mapping)
            and set(payload) in (expected, expected | {"causal_parent_application_id"}),
            "exact projectile fields required",
        )
        package = payload["chrono_package"]
        _require(
            type(package) is str
            and package.startswith("/")
            and package.strip() == package
            and not any(c.isspace() for c in package),
            "explicit chrono package required",
        )
        if "causal_parent_application_id" in payload:
            parent = payload["causal_parent_application_id"]
            _require(
                type(parent) is int and parent >= 1,
                "causal parent application must be positive identity",
            )
        travel = payload["travel"]
        _require(isinstance(travel, Mapping), "explicit travel fields required")
        common = {
            "mode",
            "phase_duration",
            "play_percent",
            "stop_percent",
            "height_native",
        }
        mode = travel.get("mode")
        _require(
            type(mode) is str and mode in ("fixed_speed", "fixed_time"),
            "unsupported travel mode",
        )
        _require(
            set(travel)
            == common
            | (
                {"speed_native", "world_units_per_hex"}
                if mode == "fixed_speed"
                else {"duration"}
            ),
            "exact travel fields required",
        )
        _number(travel["phase_duration"], positive=True)
        play, stop = _number(travel["play_percent"]), _number(travel["stop_percent"])
        _require(0 <= play <= stop <= 1, "phase percentages out of supported domain")
        _number(travel["height_native"])
        origin, endpoint = _point(payload["source_position"]), _unit_point(target)
        speed = scale = None
        if mode == "fixed_speed":
            speed = _number(travel["speed_native"], positive=True)
            scale = _number(travel["world_units_per_hex"], positive=True)
            duration = _number(
                _distance(origin, endpoint) * scale / speed, nonnegative=True
            )
        else:
            duration = _number(travel["duration"], nonnegative=True)
        now = _number(self.sim.t, nonnegative=True)
        deadline = _number(now + duration, nonnegative=True)
        return origin, endpoint, mode, speed, scale, deadline

    def preflight(self, command):
        """Pure complete validation; does not allocate handles, listeners or timers."""
        self._parse(command)

    def launch(self, command):
        # The port routes projectile commands here BEFORE its ordinary claim.
        self.port._admit_command(command)
        origin, endpoint, mode, speed, scale, deadline = self._parse(command)
        self.port._executed.add(command.command_uid)
        handle = object()
        job = _Job(
            handle,
            command,
            command.holder_original_object,
            command.holder_generation,
            command.target_original_object,
            command.target_original_object._combat_generation,
            origin,
            endpoint,
            self.sim.t,
            deadline,
            mode,
            speed,
            scale,
        )
        self._jobs[handle] = job
        if self._death_bus is None:
            self._death_bus = self.sim.native_events
            self._death_bus.subscribe(self._death_callback)
        if not self._target_valid(job):
            self._invalid(job)
        if self._jobs.get(handle) is job:
            if job.deadline <= self.sim.t:
                self._arrive(handle, job.version)
            elif job.token is None:
                self._schedule(job)
        return handle

    def _schedule(self, job):
        version = job.version
        job.token = self.port.schedule_at(
            job.deadline, lambda: self._arrive(job.handle, version)
        )

    def _drop(self, job):
        if self._jobs.get(job.handle) is not job:
            return
        self._jobs.pop(job.handle)
        if job.token is not None:
            self.port.cancel(job.token)
            job.token = None

    def _invalid(self, job):
        if self._jobs.get(job.handle) is not job:
            return
        if job.notifying:
            self._drop(job)
            return
        callback = job.command.on_target_invalid
        if callback is None or not self._source_valid(job):
            self._drop(job)
            return
        job.notifying = True
        try:
            self._invoke("invalid", job, job.target, callback)
        except Exception:
            self._drop(job)
            raise
        finally:
            job.notifying = False
        if self._jobs.get(job.handle) is job and (
            not self._source_valid(job) or not self._target_valid(job)
        ):
            self._drop(job)

    def _arrive(self, handle, version):
        job = self._jobs.get(handle)
        if job is None or job.version != version:
            return
        if not self._source_valid(job):
            self._drop(job)
            return
        if job.token is not None:
            self.port.cancel(job.token)
        job.token = None
        job.in_deadline = True
        try:
            if not self._target_valid(job):
                self._invalid(job)
            if (
                self._jobs.get(handle) is not job
                or not self._source_valid(job)
                or not self._target_valid(job)
            ):
                return
            self._drop(job)  # Claim once BEFORE the callback can reenter.
            callback = job.command.arrival_callback
            if callback is not None:
                self._invoke("arrival", job, job.target, callback)
        finally:
            job.in_deadline = False

    def retarget(self, handle, new_original_unit):
        try:
            job = self._jobs.get(handle)
        except TypeError:
            return False
        if job is None or not self._source_valid(job):
            return False
        target = new_original_unit
        if (
            target is None
            or self.port._original(getattr(target, "uid", None)) is not target
            or not target.alive
            or target.current_hp <= 0
            or target.is_untargetable
        ):
            return False
        endpoint = _unit_point(target)
        now = _number(self.sim.t, nonnegative=True)
        span = job.deadline - job.segment_start
        progress = (
            1.0 if span <= 0 else min(1.0, max(0.0, (now - job.segment_start) / span))
        )
        origin = tuple(
            a + (b - a) * progress
            for a, b in zip(job.origin, job.endpoint, strict=True)
        )
        deadline = job.deadline
        if job.in_deadline:
            deadline = now
        elif job.mode == "fixed_speed":
            deadline = _number(
                now + _distance(origin, endpoint) * job.scale / job.speed,
                nonnegative=True,
            )
        if job.token is not None:
            self.port.cancel(job.token)
            job.token = None
        job.version += 1
        job.target, job.target_generation = target, target._combat_generation
        job.origin, job.endpoint, job.segment_start, job.deadline = (
            origin,
            endpoint,
            now,
            deadline,
        )
        if not job.in_deadline:
            self._schedule(job)
        return True

    def _on_death(self, event):
        if (
            self._closed
            or getattr(event, "kind", None) != "death"
            or self._death_bus is None
            or not self._death_bus.is_active_event(event)
        ):
            return
        for job in tuple(self._jobs.values()):
            if (
                job.target is event.target
                and job.target_generation == event.target_identity.generation
            ):
                self._invalid(job)

    def close(self):
        if self._closed:
            return
        self._closed = True
        for job in tuple(self._jobs.values()):
            self._drop(job)
        if self._death_bus is not None:
            self._death_bus.unsubscribe(self._death_callback)

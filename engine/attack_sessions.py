"""Qualified action-session bridge for instant attack primitives (161.69)."""
from __future__ import annotations

from dataclasses import dataclass

from engine.hexgrid import distance


@dataclass(frozen=True)
class AttackSession:
    sim: object
    source: object
    generation: int
    death_serial: int
    serial: int
    started: float


class AttackSessions:
    def __init__(self, sim):
        self.sim = sim
        self.sessions = {}
        self.serial = 0

    def eligible(self, source):
        sim = self.sim
        if (sim.by_uid.get(source.uid) is not source
                or source.team not in (0, 1)
                or not any(unit is source for unit in sim.teams[source.team])
                or not any(unit is source for unit in sim.units)
                or not source.alive or source.current_hp <= 0
                or source.position not in sim.board
                or source.is_stunned or source.is_disarmed
                or sim.channels.active(source)):
            return False
        target = sim.current_attack_target(source)
        return (target is not None and target.alive and target.current_hp > 0
                and target.team == 1 - source.team
                and any(unit is target for unit in sim.teams[target.team])
                and target.position in sim.board and not target.is_untargetable
                and distance(source.position, target.position) <= source.derived_stats().attack_range)

    def active(self, session):
        if (type(session) is not AttackSession or session.sim is not self.sim
                or self.sessions.get(getattr(session.source, 'uid', None)) is not session):
            return False
        if (session.source._combat_generation != session.generation
                or self.sim._death_serials.get(session.source.uid, 0) != session.death_serial
                or not self.eligible(session.source)):
            self.sessions.pop(session.source.uid)
            return False
        return True

    def invalidate_ineligible(self):
        for session in tuple(self.sessions.values()):
            self.active(session)

    def current(self, source):
        session = self.sessions.get(source.uid)
        return session if session is not None and session.source is source and self.active(session) else None

    def close(self, source):
        session = self.sessions.get(source.uid)
        if session is not None and session.source is source:
            self.sessions.pop(source.uid)

    def open(self, source, target):
        if not self.sim._attack_session_observers or not self.eligible(source):
            return None
        current = self.current(source)
        if current is not None:
            return current
        self.serial += 1
        session = AttackSession(self.sim, source, source._combat_generation,
                                self.sim._death_serials.get(source.uid, 0),
                                self.serial, self.sim.t)
        self.sessions[source.uid] = session
        for observer in tuple(self.sim._attack_session_observers):
            if not self.active(session):
                break
            observer(self.sim, source, target, session)
        return session

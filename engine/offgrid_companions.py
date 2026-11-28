"""Fight-owned non-board companion records and a declared point projection (161.67)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.unit import UnitInstance


def hex_point(board, hex_, scale: float) -> tuple[float, float]:
    """Centered world-unit point frame; the source-bound scale is caller data.

    The rotation places opposing row halves on X. This is model geometry,
    independent of board occupancy and native arena/runtime overrides.
    """
    try:
        valid = type(scale) in (int, float) and math.isfinite(scale) and scale > 0
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError('point projection requires a finite positive scale')
    points = [(h.r * math.sqrt(3) / 2, h.q + h.r / 2) for h in board]
    if not points:
        raise ValueError('point projection requires a nonempty board')
    cx = sum(p[0] for p in points) / len(points)
    cy = sum(p[1] for p in points) / len(points)
    return (scale * (hex_.r * math.sqrt(3) / 2 - cx),
            scale * (hex_.q + hex_.r / 2 - cy))


@dataclass(eq=False)
class CompanionRecord:
    serial: int
    data_id: str
    owner: UnitInstance
    owner_generation: int
    team: int
    position: tuple[float, float]
    present: bool = True
    attacking: bool = True
    retiring: bool = False
    _manager: object = field(default=None, repr=False)
    owner_death_serial: int = field(default=0, repr=False)


class CompanionManager:
    """Original-object/generation admission; records never enter the unit pool."""

    def __init__(self, sim):
        self.sim = sim
        self.records: dict[int, CompanionRecord] = {}
        self._serial = 0

    def identity_valid(self, record: CompanionRecord) -> bool:
        owner = record.owner
        return (record._manager is self
                and self.records.get(record.serial) is record
                and self.sim.by_uid.get(owner.uid) is owner
                and owner._combat_generation == record.owner_generation
                and owner.team == record.team)

    def valid(self, record: CompanionRecord, include_retiring: bool = False) -> bool:
        return (self.identity_valid(record) and record.present
                and getattr(self.sim, "_death_serials", {}).get(record.owner.uid, 0) == record.owner_death_serial
                and record.owner.alive and record.owner.current_hp > 0
                and record.owner.position in self.sim.board
                and (include_retiring or not record.retiring))

    def create(self, owner, data_id: str, position) -> CompanionRecord:
        if (not isinstance(data_id, str) or not data_id
                or not isinstance(position, (tuple, list)) or len(position) != 2
                or any(type(v) not in (int, float) for v in position)):
            raise ValueError('companion requires an identity and finite point')
        try:
            point = tuple(float(v) for v in position)
        except (ValueError, OverflowError) as error:
            raise ValueError('companion point must be finite') from error
        if not all(math.isfinite(v) for v in point):
            raise ValueError('companion point must be finite')
        if (not owner.alive or owner.current_hp <= 0
                or self.sim.by_uid.get(owner.uid) is not owner
                or owner.position not in self.sim.board):
            raise ValueError('companion owner must be a living admitted board unit')
        self._serial += 1
        record = CompanionRecord(self._serial, data_id, owner,
                                 owner._combat_generation, owner.team, point,
                                 _manager=self,
                                 owner_death_serial=getattr(self.sim, "_death_serials", {}).get(owner.uid, 0))
        self.records[record.serial] = record
        self._changed(record.team)
        return record

    def retire(self, record: CompanionRecord) -> None:
        if not self.identity_valid(record) or not record.present or record.retiring:
            return
        record.attacking = False
        record.retiring = True
        self._changed(record.team)

    def remove(self, record: CompanionRecord) -> None:
        if record._manager is not self or self.records.get(record.serial) is not record:
            return
        admitted = self.identity_valid(record)
        was_present = record.present
        record.present = False
        record.attacking = False
        if admitted and was_present:
            self._changed(record.team)

    def count(self, team: int, data_id: str) -> int:
        return sum(r.present and r.team == team and r.data_id == data_id
                   and self.identity_valid(r) for r in self.records.values())

    def _changed(self, team: int) -> None:
        from engine import set18_thornmaiden
        set18_thornmaiden.refresh_thornmaiden(self.sim, team)


def manager(sim) -> CompanionManager:
    current = getattr(sim, '_offgrid_companions', None)
    if current is None:
        current = CompanionManager(sim)
        sim._offgrid_companions = current
    if not isinstance(current, CompanionManager):
        raise ValueError('invalid fight companion manager')
    return current

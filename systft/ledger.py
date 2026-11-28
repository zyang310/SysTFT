"""Shared plan type for the planner and ledger."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Plan:
    version: int
    based_on_round: str
    level_targets: dict[str, int]
    roll_floors: dict[str, int]
    target_units: list[str]
    carry: str | None
    item_priorities: list[str]
    replan_if: list[str]
    notes: str = ""

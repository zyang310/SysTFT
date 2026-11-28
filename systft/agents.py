"""Agent role interfaces and deterministic implementations for tests."""

from dataclasses import dataclass
from typing import Protocol

from systft.env.base import GameState, LegalAction, Offer
from systft.ledger import Plan


@dataclass(frozen=True)
class StepDecision:
    actions: list[int]
    replan: str | None = None


class Planner(Protocol):
    def pick(self, offer: Offer, state: GameState, ledger_text: str) -> int:
        """Return the action index of a choice in the offer."""
        ...

    def plan(self, state: GameState, ledger_text: str) -> Plan: ...


class Executor(Protocol):
    def step(
        self, state: GameState, legal: list[LegalAction], ledger_text: str
    ) -> StepDecision: ...

    def round_line(self, state: GameState) -> str: ...


@dataclass(frozen=True)
class ScriptedPlanner:
    fixed_plan: Plan
    pick_index: int

    def pick(self, offer: Offer, state: GameState, ledger_text: str) -> int:
        return self.pick_index

    def plan(self, state: GameState, ledger_text: str) -> Plan:
        return self.fixed_plan


@dataclass(frozen=True)
class ScriptedExecutor:
    decision: StepDecision
    line: str

    def step(
        self, state: GameState, legal: list[LegalAction], ledger_text: str
    ) -> StepDecision:
        return self.decision

    def round_line(self, state: GameState) -> str:
        return self.line

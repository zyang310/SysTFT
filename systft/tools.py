"""Role-scoped MCP tools for one game environment and ledger."""

import json
import logging
from dataclasses import dataclass
from threading import RLock
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BeforeValidator, StrictInt, TypeAdapter

from systft.env.base import ActResult, Environment, GameState, LegalAction
from systft.ledger import JournalEntry, Ledger, Plan

Role = Literal["planner", "executor"]
_LOG = logging.getLogger(__name__)
_PLAN_ADAPTER = TypeAdapter(Plan)


def _validate_plan(value: object) -> Plan:
    # Strict JSON validation accepts dataclass-shaped objects and rejects type
    # coercions, like a string in place of a level or gold amount.
    return _PLAN_ADAPTER.validate_json(json.dumps(value), strict=True, extra="forbid")


_PlanInput = Annotated[Plan, BeforeValidator(_validate_plan)]


@dataclass(frozen=True)
class DeniedAction:
    round: str
    index: int


class HarnessTools:
    """Create a server per role, with shared access to one game's state."""

    def __init__(self, env: Environment, ledger: Ledger) -> None:
        self._env = env
        self._ledger = ledger
        self._lock = RLock()
        self._denied: list[DeniedAction] = []
        self._last_completed_round: str | None = None

    @property
    def denied_actions(self) -> list[DeniedAction]:
        with self._lock:
            return self._denied.copy()

    def server(self, role: Role) -> MCPServer:
        """Connect each agent to the server for its assigned role."""
        if role == "planner":
            allowed = (self.pick_augment, self.pick_offering, self.write_plan)
        elif role == "executor":
            allowed = (
                self.legal_actions,
                self.act,
                self.flag_replan,
                self.append_round,
            )
        else:
            raise ValueError(f"unknown agent role {role!r}")
        server = MCPServer(f"SysTFT {role}")
        for tool in (self.get_state, self.read_ledger, *allowed):
            server.tool()(tool)
        return server

    def get_state(self) -> GameState:
        """Read the current game state and planning timer."""
        with self._lock:
            return self._env.state()

    def legal_actions(self) -> list[LegalAction]:
        """Read the available action indices and their labels."""
        with self._lock:
            return self._env.legal_actions()

    def act(self, actions: StrictInt | list[StrictInt]) -> ActResult:
        """Send an index or an ordered batch of currently legal indices."""
        indices = actions if isinstance(actions, list) else [actions]
        if not indices:
            raise ToolError("send at least one action index")
        with self._lock:
            legal = dict(self._env.legal_actions())
            denied = [index for index in indices if index not in legal]
            if denied:
                round_id = self._env.state()["round"]
                for index in denied:
                    self._denied.append(DeniedAction(round_id, index))
                    _LOG.warning("Denied action %d in round %s", index, round_id)
                raise ToolError(f"action indices are not currently legal: {denied}")
            return self._apply(indices)

    def pick_augment(self, index: StrictInt) -> ActResult:
        """Pick an augment by its offered action index."""
        return self._pick("augment", index)

    def pick_offering(self, index: StrictInt) -> ActResult:
        """Pick a carousel offering by its offered action index."""
        return self._pick("carousel", index)

    def _pick(self, kind: Literal["augment", "carousel"], index: int) -> ActResult:
        with self._lock:
            offer = self._env.offers()
            if offer is None or offer.kind != kind:
                raise ToolError(f"there is no pending {kind} offer")
            if not any(choice.index == index for choice in offer.choices):
                raise ToolError(f"{index} is not an offered {kind} choice")
            return self._apply([index])

    def _apply(self, indices: list[int]) -> ActResult:
        round_id = self._env.state()["round"]
        result = self._env.act(indices)
        if result.phase_ended:
            self._last_completed_round = round_id
        return result

    def read_ledger(self) -> str:
        """Read the current plan, round log, and replan flag."""
        return self._ledger.render()

    def write_plan(self, plan: _PlanInput, reason: str | None = None) -> JournalEntry:
        """Record a plan and assign its next ledger version."""
        with self._lock:
            state = self._env.state()
            seconds = state["seconds_left"]
            try:
                return self._ledger.write_plan(
                    plan,
                    state["round"],
                    reason=reason,
                    phase_closed=self._env.done
                    or (seconds is not None and seconds <= 0),
                )
            except ValueError as error:
                raise ToolError(str(error)) from error

    def flag_replan(self, reason: str) -> None:
        """Request a new plan next round and record why."""
        self._ledger.flag_replan(reason)

    def append_round(self, line: str) -> None:
        """Record a one-line summary for the latest completed round."""
        with self._lock:
            round_id = self._last_completed_round or self._env.state()["round"]
            self._ledger.append_round(round_id, line)

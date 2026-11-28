"""Shared trace event type."""

from dataclasses import dataclass


@dataclass(frozen=True)
class TraceEvent:
    """A trace entry such as a model call, action, plan, pick, trigger, or timeout."""

    game_id: str
    round: str
    kind: str
    agent: str | None
    t_wall: float
    seconds_left: float | None
    payload: dict

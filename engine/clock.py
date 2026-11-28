"""Planning-phase clocks.

Live TFT gives each planning phase a fixed number of seconds. tft_rl was turn
based, so a slow policy never paid for its latency. A clock restores the timer
in one of two ways:

- ``WallClock`` counts real seconds, so model latency costs time. Runs are not
  reproducible, because latency varies.
- ``SimulatedClock`` charges a fixed cost per action and whatever the caller
  passes to ``advance``. Runs replay exactly from their seed, and thinking time
  is free unless charged, which gives an untimed mode.

The round's length comes from ``config.planning_timer`` (data, not code). The
clock only measures; ``rl.env.TFTEnv`` decides what happens when it runs out.
"""

from __future__ import annotations

import time
from typing import Callable, Mapping, Protocol


class PlanningClock(Protocol):
    def start(self, seconds: float) -> None:
        """Begin a planning phase lasting ``seconds``."""

    def remaining(self) -> float:
        """Seconds left in the current phase, never below zero."""

    def charge(self, action_kind: str) -> None:
        """Account for one action of kind ``action_kind`` (an ``ActionKind`` name)."""

    @property
    def expired(self) -> bool: ...


class WallClock:
    """Counts real elapsed seconds. ``charge`` is a no-op: time passes by itself.

    ``pause``/``resume`` stop the clock while an agent thinks, so a run can use
    real time for everything except model latency (the untimed control arm).
    """

    def __init__(self, now: Callable[[], float] = time.monotonic) -> None:
        self._now = now
        self._deadline: float | None = None
        self._paused_at: float | None = None

    def start(self, seconds: float) -> None:
        self._deadline = self._now() + seconds
        self._paused_at = None

    def remaining(self) -> float:
        if self._deadline is None:
            raise RuntimeError("clock has not been started")
        now = self._paused_at if self._paused_at is not None else self._now()
        return max(self._deadline - now, 0.0)

    @property
    def paused(self) -> bool:
        return self._paused_at is not None

    def pause(self) -> None:
        if self._deadline is None:
            raise RuntimeError("clock has not been started")
        if self._paused_at is not None:
            raise RuntimeError("clock is already paused")
        self._paused_at = self._now()

    def resume(self) -> None:
        if self._paused_at is None:
            raise RuntimeError("clock is not paused")
        assert self._deadline is not None
        self._deadline += self._now() - self._paused_at
        self._paused_at = None

    def charge(self, action_kind: str) -> None:
        return None

    @property
    def expired(self) -> bool:
        return self.remaining() <= 0.0


class SimulatedClock:
    """Charges a fixed number of seconds per action kind; deterministic."""

    def __init__(
        self,
        action_costs: Mapping[str, float] | None = None,
        default_cost: float = 1.0,
    ) -> None:
        costs = dict(action_costs or {})
        if default_cost < 0 or any(cost < 0 for cost in costs.values()):
            raise ValueError("action costs must be non-negative")
        self._costs = costs
        self._default_cost = default_cost
        self._budget: float | None = None
        self._spent = 0.0

    def start(self, seconds: float) -> None:
        self._budget = seconds
        self._spent = 0.0

    def remaining(self) -> float:
        if self._budget is None:
            raise RuntimeError("clock has not been started")
        return max(self._budget - self._spent, 0.0)

    def charge(self, action_kind: str) -> None:
        self.advance(self._costs.get(action_kind, self._default_cost))

    def advance(self, seconds: float) -> None:
        """Spend extra time, e.g. a modelled thinking delay for an agent call."""
        if seconds < 0:
            raise ValueError("cannot advance a clock by negative time")
        self._spent += seconds

    @property
    def expired(self) -> bool:
        return self.remaining() <= 0.0


__all__ = ["PlanningClock", "SimulatedClock", "WallClock"]

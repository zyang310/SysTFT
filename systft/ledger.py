"""Shared plans and the thread-safe record for one game."""

from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path
from threading import RLock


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


@dataclass(frozen=True)
class JournalEntry:
    version: int
    based_on_round: str
    recorded_round: str
    reason: str
    late: bool


class Ledger:
    """Keep a complete plan history and a compact view for agent prompts."""

    def __init__(self, cheat_sheet: str = "") -> None:
        self._prefix = f"# Game ledger\n\n## Cheat sheet\n\n{cheat_sheet.rstrip()}\n\n"
        self._plans: list[Plan] = []
        self._journal: list[JournalEntry] = []
        self._rounds: dict[str, str] = {}
        self._replan: str | None = None
        self._lock = RLock()

    @property
    def plans(self) -> list[Plan]:
        with self._lock:
            return deepcopy(self._plans)

    @property
    def journal(self) -> list[JournalEntry]:
        with self._lock:
            return self._journal.copy()

    @property
    def rounds(self) -> dict[str, str]:
        with self._lock:
            return self._rounds.copy()

    @property
    def replan(self) -> str | None:
        with self._lock:
            return self._replan

    def write_plan(
        self,
        plan: Plan,
        current_round: str,
        *,
        reason: str | None = None,
        phase_closed: bool = False,
    ) -> JournalEntry:
        """Assign the next version and record when the plan arrived."""
        based_on = _round_key(plan.based_on_round)
        current = _round_key(current_round)
        if based_on > current:
            raise ValueError("a plan cannot be based on a future round")
        with self._lock:
            version = len(self._plans) + 1
            entry = JournalEntry(
                version,
                plan.based_on_round,
                current_round,
                plan.notes if reason is None else reason,
                phase_closed or based_on < current,
            )
            self._plans.append(replace(deepcopy(plan), version=version))
            self._journal.append(entry)
            return entry

    def append_round(self, round_id: str, line: str) -> None:
        """Record one line for a round, replacing that round's line on retry."""
        with self._lock:
            self._rounds[round_id] = " ".join(line.split())

    def flag_replan(self, reason: str) -> None:
        with self._lock:
            self._replan = reason.strip() or None

    def take_replan(self) -> str | None:
        """Return and clear the pending reason at the next round boundary."""
        with self._lock:
            reason, self._replan = self._replan, None
            return reason

    def render(self) -> str:
        with self._lock:
            current = (
                _render_plan(self._plans[-1], self._journal[-1])
                if self._plans else "No plan yet."
            )
            rounds = "\n".join(f"- {round_id} · {line}" for round_id, line in self._rounds.items())
            return (
                f"{self._prefix}## Current plan\n\n{current}\n\n"
                f"## Round log\n\n{rounds or 'No rounds logged.'}\n\n"
                f"## Replan flag\n\n{self._replan or 'None'}\n"
            )

    def save(self, path: str | Path) -> None:
        """Write the prompt view and every plan version to a Markdown file."""
        path = Path(path)
        with self._lock:
            history = "\n\n".join(
                _render_plan(plan, entry)
                for plan, entry in zip(self._plans, self._journal, strict=True)
            )
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                f"{self.render()}\n## Plan history\n\n{history or 'No plans recorded.'}\n",
                encoding="utf-8",
            )


def _round_key(text: str) -> tuple[int, int]:
    stage, round_ = (int(part) for part in text.split("-"))
    if stage < 1 or round_ < 1:
        raise ValueError(f"invalid round {text!r}")
    return stage, round_


def _render_plan(plan: Plan, entry: JournalEntry) -> str:
    late = f" · arrived late in {entry.recorded_round}" if entry.late else ""
    levels = ", ".join(f"{round_id} → {level}" for round_id, level in plan.level_targets.items())
    rolls = ", ".join(f"{round_id} → {gold}g" for round_id, gold in plan.roll_floors.items())
    lines = [
        f"Version {plan.version} · based on {plan.based_on_round}{late}",
        f"- Level targets · {levels or 'None'}",
        f"- Roll floors · {rolls or 'None'}",
        f"- Target units · {', '.join(plan.target_units) or 'None'}",
        f"- Carry · {plan.carry or 'None'}",
        f"- Item priorities · {', '.join(plan.item_priorities) or 'None'}",
        f"- Replan if · {' / '.join(plan.replan_if) or 'None'}",
    ]
    if plan.notes:
        lines.append(f"- Notes · {plan.notes}")
    if entry.reason and entry.reason != plan.notes:
        lines.append(f"- Reason · {entry.reason}")
    return "\n".join(lines)

"""Agent role interfaces and deterministic implementations for tests."""

import json
import re
import time
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

from pydantic import TypeAdapter, ValidationError

from systft import models
from systft.env.base import GameState, LegalAction, Offer
from systft.ledger import Ledger, Plan
from systft.tracing import TraceEvent
from systft.triggers import TriggerSchedule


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


# --- model-backed agents (Phase 4) -----------------------------------------
#
#              LLM backend (Sol)        Decision backend (Jev)
#  Planner     LlmPlanner   (A, B)      DecisionPlanner  (C)
#  Executor    LlmExecutor  (B)         DecisionExecutor (A, C)
#
# The runner ends the game on an exception from step, pick or round_line, so
# those never raise for a model failure: they fall back and trace a
# "fallback" (D-16). plan may raise: the runner then keeps the previous plan
# and records the plan as an error.


REPO_ROOT = Path(__file__).resolve().parents[1]
PROMPTS = REPO_ROOT / "prompts"
MAX_CHOICES = 255  # Jev's limit on a choice question's options
END_PLANNING_LABEL = "end planning"
# Longest a plan wait lasts when the state has no round timer (D-56); with a
# timer, the wait ends 1 s before it runs out, whichever comes first.
MAX_HOLD_S = 30.0
# A plan asked for stops being due this long after the request (D-63): Sol's
# timeout is 60 s, and a request that failed or was never started shouldn't
# hold every later round.
DUE_TTL_S = 60.0
# A seat's half of the board, in its own frame (engine/hexgrid.py): rows 4 and
# 5 face the enemy, rows 6 and 7 are the back; each row has 7 hexes.
FRONT_ROWS = (4, 5)
BACK_ROWS = (7, 6)
BOARD_COLS = 7
MAX_MOVES = 6  # position fixes per round (D-63)
CATEGORIES = {
    "buy": "Buy a champion from the shop",
    "xp": "Buy XP",
    "reroll": "Reroll the shop",
    "sell": "Sell a unit",
    "place": "Move or place a unit by hand",
    "auto_place": "AUTO_PLACE: let the engine arrange the board",
    "items": "Equip an item or open a chest",
    "end": "End planning",
    "other": "Anything else",
}
_PLAN_ADAPTER = TypeAdapter(Plan)
_PLAN_FIELDS = (
    "level_targets",
    "roll_floors",
    "target_units",
    "carry",
    "item_priorities",
    "replan_if",
    "notes",
)


@dataclass(frozen=True)
class AgentSettings:
    """The shared [agents] table, identical in every arm (D-08)."""

    replan_threshold: float = 0.8
    unit_threshold: float = 0.5
    max_units: int = 8
    max_items: int = 4
    max_batch: int = 5
    # Seconds a planning phase stays open at least (D-51). When Jev ends
    # planning sooner, the round is held until then; a plan that arrives in
    # the meantime gets a fresh decision. 0 turns it off.
    min_round_s: float = 0.0
    # On a round that asks Sol for a plan (stage start, augment, carousel,
    # or a replan Jev raised), hold Jev's END_PLANNING until a plan lands,
    # capped by the round timer (D-56). Other rounds end when Jev is done.
    hold_for_plan: bool = False

    @classmethod
    def from_config(cls, config: dict) -> "AgentSettings":
        table = config.get("agents", {})
        unknown = set(table) - set(cls.__dataclass_fields__)
        if unknown:
            raise ValueError(f"unknown [agents] settings: {sorted(unknown)}")
        return cls(**table)


# --- inputs ----------------------------------------------------------------


def render_state(state: GameState) -> str:
    """Compact text of a game state for the LLM backend (D-12)."""
    lines = []
    for key, value in state.items():
        if value is None or value == []:
            continue
        if isinstance(value, (dict, list)):
            value = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
        lines.append(f"{key}: {value}")
    return "\n".join(lines)


def render_legal(
    legal: list[LegalAction], state: GameState | None = None, plan: Plan | None = None
) -> str:
    notes = annotations(legal, state, plan) if state is not None else {}
    return "\n".join(
        f"{index}: {label}" + (f" ({notes[index]})" if notes.get(index) else "")
        for index, label in legal
    )


def _round_key(round_id: str) -> tuple[int, int]:
    stage, _, number = str(round_id).partition("-")
    try:
        return int(stage), int(number)
    except ValueError:
        return (0, 0)


def _owned(state: GameState) -> dict[str, int]:
    counts: dict[str, int] = {}
    for unit in [*state.get("bench", []), *state.get("board", [])]:
        if unit:
            counts[unit["name"]] = counts.get(unit["name"], 0) + 1
    return counts


# Interest stops growing here: 1 per 10 gold, up to 5 (data/config.json).
INTEREST_CAP_GOLD = 50


def _excess_note(gold: int, spend: int) -> str | None:
    """Gold above the interest cap earns nothing (Phase 6, round 3)."""
    excess = gold - INTEREST_CAP_GOLD
    if excess >= spend:
        return f"{gold}g held: {excess}g above the {INTEREST_CAP_GOLD}g interest cap earns nothing"
    return None


def _interest_note(gold: int, spend: int) -> str | None:
    after = gold - spend
    if after < 0:
        return None
    if min(gold, 50) // 10 > min(after, 50) // 10:
        return f"drops below {min(gold, 50) // 10 * 10}g, losing 1 interest"
    return None


# Below this HP the primer says go all in, so a roll floor no longer applies
# (D-59). Matches prompts/strategy_primer.md.
LOW_HP = 30
REROLL_GOLD = 2

# What each utility item does when equipped (D-59, D-57's "Utility items").
_UTILITY_NOTES = {
    "Item Remover": "returns this unit's items to the bag",
    "Golden Item Remover": "returns this unit's items to the bag; reusable",
    "Reforger": "swaps this unit's items for random ones of the same kind",
}
_DUPLICATORS = {
    "Champion Duplicator",
    "Lesser Champion Duplicator",
    "Tiny Champion Duplicator",
}


def _base(name: str) -> str:
    """A unit name without the star marks labels add ("Vi**" -> "Vi")."""
    return name.rstrip("*")


_RECIPES: dict[frozenset, str] | None = None


def _recipes() -> dict[frozenset, str]:
    """Completed item by its pair of components, from Jev's sheet (D-59)."""
    global _RECIPES
    if _RECIPES is None:
        path = PROMPTS / "cheat_sheet_jev.json"
        sheet = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        _RECIPES = {
            frozenset(item["recipe"]): item["name"]
            for item in sheet.get("items", [])
            if len(item.get("recipe") or []) == 2
        }
    return _RECIPES


def item_holder(state: GameState, plan: Plan | None) -> str | None:
    """The fielded unit that should take items now (D-59).

    The carry if it's on the board; otherwise the first target unit on the
    board; otherwise the fielded unit with the most stars, then items.
    """
    board = [u for u in state.get("board", []) if u]
    if not board:
        return None
    names = [u["name"] for u in board]
    if plan:
        for name in [plan.carry, *plan.target_units]:
            if name and name in names:
                return name
    best = max(board, key=lambda u: (u.get("star_level", 1), len(u.get("items") or [])))
    return best["name"]


def _equip_note(
    item: str, unit: str, state: GameState, plan: Plan | None, holder: str | None
) -> str | None:
    if item in _UTILITY_NOTES:
        return _UTILITY_NOTES[item]
    if item in _DUPLICATORS:
        note = f"adds a copy of {unit}"
        if _owned(state).get(unit, 0) == 2:
            note += ": a third makes a 2-star"
        return note
    parts = []
    if plan and unit == plan.carry:
        parts.append("on the carry")
    elif unit == holder:
        parts.append("on the item holder")
    held = next(
        (u.get("items") or [] for u in state.get("board", []) if u["name"] == unit),
        [],
    )
    priorities = set(plan.item_priorities) if plan else set()
    for other in held:
        built = _recipes().get(frozenset((item, other)))
        if built:
            parts.append(
                f"completes {built}"
                + (" (a priority item)" if built in priorities else "")
            )
            break
    # The holder is named once, in the END_PLANNING note: repeating it on
    # every Equip option cost more tokens than the cut sheet saved (D-59).
    return "; ".join(parts) or None


_BUY = re.compile(r"^Buy (.+?) \((\d+)g\) from shop slot")
_SELL = re.compile(r"^Sell (.+?) from ")
_SELL_BENCH = re.compile(r"^Sell (.+?) from bench \d+$")


def _sellable(
    label: str, state: GameState, plan: Plan | None, owned: dict[str, int]
) -> bool:
    """A bench unit the plan has no use for (D-63): not a target or the
    carry, a 1-star, and not one of a pair that a third copy would upgrade.
    Jev sold one unit in a game whose bench stayed full from 3-2, while
    Sol's plans asked for the clutter to go."""
    match = _SELL_BENCH.match(label)
    if match is None or plan is None:
        return False
    marked = match.group(1)
    name = _base(marked)
    stars = len(marked) - len(name)
    keep = set(plan.target_units) | ({plan.carry} if plan.carry else set())
    return name not in keep and stars <= 1 and owned.get(name, 0) < 2


_EQUIP = re.compile(r"^Equip (.+?) on (.+?) at ")


def annotations(
    legal: list[LegalAction], state: GameState, plan: Plan | None
) -> dict[int, str]:
    """A short note per action from the state and plan (Phase 6, D-48).

    Notes only inform: every legal action stays offered, and nothing here
    picks for the model.
    """
    gold, level = state.get("gold", 0), state.get("level", 0)
    hp = state.get("hp", 100)
    holder = item_holder(state, plan)
    now = _round_key(state.get("round", "0-0"))
    owned = _owned(state)
    board = len(state.get("board", []))
    bench_slots = state.get("bench", []) or []
    bench_free = sum(1 for unit in bench_slots if not unit)
    bench_full = bool(bench_slots) and bench_free == 0
    sellable = [label for _, label in legal if _sellable(label, state, plan, owned)]
    targets = set(plan.target_units) if plan else set()
    carry = plan.carry if plan else None

    level_note = None
    floor = None
    if plan:
        due = [
            (r, lvl) for r, lvl in plan.level_targets.items() if _round_key(r) <= now
        ]
        ahead = sorted(
            (r, lvl)
            for r, lvl in plan.level_targets.items()
            if _round_key(r) > now and lvl > level
        )
        wanted = max((lvl for _, lvl in due), default=None)
        if wanted is not None and level < wanted:
            level_note = f"needed: behind plan, level {wanted} wanted by now"
        elif ahead:
            r, lvl = min(ahead, key=lambda pair: _round_key(pair[0]))
            level_note = f"not needed yet: plan wants level {lvl} by {r}"
        else:
            level_note = "not needed: level target met"
        started = [
            (_round_key(r), g)
            for r, g in plan.roll_floors.items()
            if _round_key(r) <= now
        ]
        floor = max(started)[1] if started else None

    notes: dict[int, str] = {}
    for index, label in legal:
        parts: list[str] = []
        text = label.casefold()
        if (match := _BUY.match(label)) is not None:
            name, cost = match.group(1), int(match.group(2))
            if name in targets:
                parts.append("target unit")
            count = owned.get(name, 0)
            if count == 2:
                parts.append("you own 2: a third makes a 2-star")
            elif count:
                parts.append(f"you own {count}")
            parts.append(_interest_note(gold, cost))
        elif text.startswith("buy") and "xp" in text:
            excess = _excess_note(gold, 4)
            if excess and level_note and level_note.startswith("not needed"):
                level_note = level_note.replace("not needed", "not required", 1)
            parts += [level_note, excess, _interest_note(gold, 4)]
        elif text.startswith("reroll"):
            if bench_full:
                parts.append(
                    "bench full: a new shop can only merge copies"
                    + (
                        f"; sell {len(sellable)} unit(s) not in the plan first"
                        if sellable
                        else ""
                    )
                )
            if hp < LOW_HP:
                parts.append(
                    f"HP {hp}, below {LOW_HP}: roll down, the floor no longer applies"
                )
            elif plan and floor is None:
                if gold - REROLL_GOLD >= INTEREST_CAP_GOLD:
                    parts.append("no roll floor yet, but gold above 50 is spare")
                else:
                    parts.append("plan says save gold: no rolling yet")
            elif floor is not None and gold - REROLL_GOLD < floor:
                parts.append(f"breaks the plan's {floor}g roll floor")
            elif floor is not None:
                parts.append(f"{gold - floor}g above the plan's {floor}g floor: roll")
            parts += [_excess_note(gold, 2), _interest_note(gold, 2)]
        elif (match := _SELL.match(label)) is not None:
            name = match.group(1).rstrip("*")
            if name in targets or name == carry:
                parts.append("target unit: keep it")
            elif label in sellable:
                parts.append(
                    "not in the plan: sell"
                    + (", the bench is full" if bench_full else "")
                )
            elif plan:
                parts.append("not in the plan")
        elif text.startswith("select") and "to move it" in text:
            parts.append("manual move; AUTO_PLACE is usually better")
        elif text == "auto_place":
            parts.append(
                f"board has {board} units at level {level}"
                + (": open slots" if board < level else "")
            )
        elif (match := _EQUIP.match(label)) is not None:
            parts.append(
                _equip_note(match.group(1), _base(match.group(2)), state, plan, holder)
            )
        elif text == END_PLANNING_LABEL:
            todo = []
            useful_buys = sum(
                1
                for _, other in legal
                if (m := _BUY.match(other)) is not None
                and int(m.group(2)) <= gold
                and (m.group(1) in targets or owned.get(m.group(1), 0))
            )
            if useful_buys:
                todo.append(f"{useful_buys} affordable buy(s) of target or owned units")
            bench = sum(1 for unit in state.get("bench", []) if unit)
            if board < level and bench:
                todo.append(f"{level - board} open board slot(s)")
            if sellable and bench_free <= 1:
                todo.append(
                    f"bench {'full' if bench_full else 'nearly full'}: "
                    f"{len(sellable)} unit(s) not in the plan to sell"
                )
            if level_note and level_note.startswith("needed"):
                todo.append("behind the level plan")
            components = sum(
                1
                for _, other in legal
                if (m := _EQUIP.match(other)) is not None
                and " at board " in other
                and m.group(1) not in _UTILITY_NOTES
                and m.group(1) not in _DUPLICATORS
            )
            if components:
                todo.append(
                    f"{components} way(s) to equip an item on the board"
                    + (f" (item holder: {holder})" if holder else "")
                )
            if hp < LOW_HP and gold >= REROLL_GOLD:
                todo.append(f"HP {hp}, below {LOW_HP}, with {gold}g unspent")
            elif floor is not None and gold - floor >= REROLL_GOLD:
                todo.append(f"{gold - floor}g above the plan's {floor}g roll floor")
            if gold - INTEREST_CAP_GOLD >= 2:
                todo.append(
                    f"{gold - INTEREST_CAP_GOLD}g above the {INTEREST_CAP_GOLD}g "
                    "interest cap earns nothing"
                )
            parts.append(
                "still to do: " + ", ".join(todo)
                if todo
                else f"nothing left in the plan; {gold}g saved"
            )
        note = "; ".join(p for p in parts if p)
        if note:
            notes[index] = note
    return notes


def category(label: str) -> str:
    text = label.casefold()
    if text == END_PLANNING_LABEL:
        return "end"
    if text == "auto_place":
        return "auto_place"
    if text.startswith("buy") and "xp" in text:
        return "xp"
    for prefix, name in (
        ("buy", "buy"),
        ("reroll", "reroll"),
        ("sell", "sell"),
        ("select", "place"),
        ("place", "place"),
        ("move", "place"),
        ("equip", "items"),
        ("take", "items"),
    ):
        if text.startswith(prefix):
            return name
    return "other"


def end_planning(legal: list[LegalAction]) -> int:
    """The END_PLANNING index, or the first legal action if a choice is pending."""
    for index, label in legal:
        if label.casefold() == END_PLANNING_LABEL:
            return index
    return legal[0][0]


def rules_in_play(rules: dict, state: GameState, plan: Plan | None) -> dict:
    """Jev's sheet cut to what this state can use (D-59).

    Champions on the board, bench or shop or in the plan; their traits; items
    held or planned (an Equip note says when an equip completes an item); and the odds for
    the current and next level. The rest of the sheet is about units and items
    Jev can't act on this step, and Jev loses accuracy as unrelated state
    grows (D-28).
    """
    if not rules:
        return rules
    names = {
        u["name"]
        for u in [
            *state.get("board", []),
            *state.get("bench", []),
            *state.get("shop", []),
        ]
        if u
    }
    if plan:
        names |= set(plan.target_units) | ({plan.carry} if plan.carry else set())
    champions = [c for c in rules.get("champions", []) if c["name"] in names]
    trait_names = {t for c in champions for t in c["traits"]}
    held = set(state.get("item_bag") or [])
    for unit in [*state.get("board", []), *state.get("bench", [])]:
        if unit:
            held |= set(unit.get("items") or [])
    wanted = held | (set(plan.item_priorities) if plan else set())
    items = [i for i in rules.get("items", []) if i["name"] in wanted]
    level = str(state.get("level", 1))
    odds = {
        k: v
        for k, v in (rules.get("shop_odds") or {}).items()
        if k in (level, str(int(level) + 1))
    }
    trimmed = {
        **rules,
        "champions": champions,
        "traits": [t for t in rules.get("traits", []) if t["name"] in trait_names],
        "items": items,
        "shop_odds": odds,
    }
    trimmed.pop("version", None)
    return trimmed


def _end_index(legal: list[LegalAction]) -> int | None:
    """The END_PLANNING index, or None (a pending choice hides it)."""
    for index, label in legal:
        if label.casefold() == END_PLANNING_LABEL:
            return index
    return None


class _PlanWait:
    """Hold END_PLANNING while a plan is due (D-51, D-56, D-63), for both executors.

    A plan is due from the round it was asked for (a trigger round, or a
    replan Jev flagged) until the ledger holds one based on that round or a
    later one. Counting plans isn't enough: when Sol is still busy with an
    older request, the runner skips the new one, and the older plan landing
    would end the wait (D-63). The wait carries over into later rounds, so
    Jev can't play several fast rounds on the old plan.

    Needs ``settings``, ``ledger``, ``triggers``, ``_round_started``,
    ``_due`` and ``_hold_until`` on the class that uses it.
    """

    def _start_round(self, state: GameState) -> bool:
        """Note a round's first step; True if this is it."""
        round_id = state["round"]
        if round_id in self._round_started:
            return False
        self._round_started[round_id] = time.monotonic()
        if (
            self.settings.hold_for_plan
            and self.ledger is not None
            and self.triggers.reasons(round_id)
            and not any(p.based_on_round == round_id for p in self.ledger.plans)
        ):
            # The runner asked Sol before this first step (D-56).
            self._ask(round_id)
        return True

    def _ask(self, round_id: str) -> None:
        """A plan was asked for in this round: it's due until one lands.

        While an earlier request is still due, a newer one moves the round
        forward but keeps the earlier count, so the plan Sol is already
        writing doesn't end the wait unless it's new enough.
        """
        if self._waiting():
            if _round_key(round_id) > _round_key(self._due[0]):
                self._due = (round_id, time.monotonic(), self._due[2])
            return
        count = len(self.ledger.plans) if self.ledger is not None else 0
        self._due = (round_id, time.monotonic(), count)

    def _waiting(self) -> bool:
        """True while a plan that was asked for hasn't landed (D-56, D-63).

        Only plans written since the request count, and only one based on
        the request's round or later: an older plan landing doesn't end the
        wait, and neither does a plan for this round that landed before a
        replan Jev flagged later in the round.
        """
        if self._due is None or self.ledger is None:
            return False
        round_id, since, count = self._due
        answered = any(
            _round_key(plan.based_on_round) >= _round_key(round_id)
            for plan in self.ledger.plans[count:]
        )
        if answered or time.monotonic() - since > DUE_TTL_S:
            # A request that failed or was never started stops blocking.
            self._due = None
            return False
        return True

    def _apply_holds(
        self, state: GameState, legal: list[LegalAction], decision: StepDecision
    ) -> StepDecision:
        """Return ``decision``, or a version that doesn't end the round yet.

        A batch (arm B) keeps its actions before END_PLANNING; the END itself
        waits like a single one.
        """
        round_id = state["round"]
        end = _end_index(legal)
        cut = decision.actions.index(end) if end in decision.actions else None
        before = decision.actions[:cut] if cut is not None else decision.actions
        if self.settings.hold_for_plan and self.ledger is not None:
            if decision.replan:
                fresh = not self._waiting()
                self._ask(round_id)
                if fresh and cut is not None:
                    # The runner asks Sol only after this step returns, so
                    # don't end yet; the next END_PLANNING waits for the plan.
                    return StepDecision(before, decision.replan)
            if cut is not None and self._waiting():
                if before:
                    return StepDecision(before, decision.replan)
                until = self._hold_until.setdefault(
                    round_id, time.monotonic() + MAX_HOLD_S
                )
                return self._hold(state, decision, until, for_plan=True)
        if decision.actions == [end] and self.settings.min_round_s > 0:
            started = self._round_started[round_id]
            return self._hold(state, decision, started + self.settings.min_round_s)
        return decision

    def _hold(
        self,
        state: GameState,
        decision: StepDecision,
        until: float,
        for_plan: bool = False,
    ) -> StepDecision:
        """Keep the round open until ``until`` (D-51, D-56).

        Returns an empty decision when a new plan arrives, so the runner asks
        again with fresh state; otherwise END_PLANNING once the time is up.
        If the plan that arrived is older than the one due, Sol was busy when
        the newer one was asked for and the runner skipped it, so this asks
        again (D-63). Never runs past the round timer.
        """
        if state.get("seconds_left") is not None:
            until = min(until, time.monotonic() + state["seconds_left"] - 1.0)
        versions = len(self.ledger.plans) if self.ledger is not None else 0
        while time.monotonic() < until:
            if self.ledger is not None and len(self.ledger.plans) != versions:
                if self._due is not None and self._waiting():
                    asked = self._due[0]
                    self._ask(state["round"])
                    return StepDecision(
                        [],
                        decision.replan
                        or f"A plan was asked for at {asked} while you were busy; "
                        "plan for the current state.",
                    )
                return StepDecision([], decision.replan)
            if for_plan and not self._waiting():
                break  # the due plan timed out (DUE_TTL_S)
            time.sleep(0.1)
        return decision


def _range_of() -> dict[str, int]:
    """Attack range by champion name, from data/champions.json (D-63)."""
    global _RANGES
    if _RANGES is None:
        path = REPO_ROOT / "data" / "champions.json"
        rows = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
        _RANGES = {
            c["display_name"]: int(c.get("stats", {}).get("attack_range", 0) or 0)
            for c in rows
            if c.get("display_name")
        }
    return _RANGES


_RANGES: dict[str, int] | None = None
_SELECT_BOARD = re.compile(r"^Select (.+?) on board \((-?\d+),(-?\d+)\) to move it$")
_MOVE_TO_BOARD = re.compile(
    r"^Move (.+?) to board \((-?\d+),(-?\d+)\)(?:, swapping with (.+))?$"
)


def misplaced(state: GameState) -> tuple[list[tuple], list[tuple]]:
    """Board units on the wrong rows (D-63): (melee in back, ranged in front).

    Each entry is ``(q, r)``. Rows 4 and 5 are the front of a seat's half of
    the board, 6 and 7 the back. Melee means attack range 1; units without
    a known range or hex are left alone.
    """
    ranges = _range_of()
    melee_back, ranged_front = [], []
    for unit in state.get("board", []) or []:
        if not unit or not unit.get("hex"):
            continue
        reach = ranges.get(_base(unit["name"]))
        if not reach:
            continue
        q, r = unit["hex"]
        if reach <= 1 and r in BACK_ROWS:
            melee_back.append((q, r))
        elif reach > 1 and r in FRONT_ROWS:
            ranged_front.append((q, r))
    return melee_back, ranged_front


class _Housekeeping:
    """Steps the code takes without asking the model (D-63).

    - AUTO_PLACE whenever the board has open slots and the bench has units:
      Jev sometimes ended a level-9 round with 8 units fielded.
    - Before the round ends, melee units move to the front rows and ranged
      units to the back. AUTO_PLACE swaps a stronger unit onto the weaker
      unit's hex whatever their roles, and nothing moved them back.

    Needs ``_forced_at``, ``_move`` and ``_moves`` on the class that uses it.
    """

    def _forced(
        self, state: GameState, legal: list[LegalAction]
    ) -> StepDecision | None:
        """A step to take without a model call, or None."""
        labels = {label: index for index, label in legal}
        if self._move is not None:
            move, self._move = self._move, None
            if move[0] == state["round"]:
                index = self._target(legal, move)
                if index is not None:
                    return self._emit_forced(state, index, dict(legal)[index])
        board = len([u for u in state.get("board", []) or [] if u])
        bench = len([u for u in state.get("bench", []) or [] if u])
        auto = labels.get("AUTO_PLACE")
        key = (state["round"], board)
        if (
            auto is not None
            and board < state.get("level", 0)
            and bench
            and self._forced_at != key
        ):
            self._forced_at = key  # once per board size, in case nothing fits
            return self._emit_forced(state, auto, "AUTO_PLACE")
        return None

    def _tidy(self, state: GameState, legal: list[LegalAction]) -> int | None:
        """The Select action that starts fixing a misplaced unit, or None."""
        round_id = state["round"]
        if (
            self._moves.get(round_id, 0) >= MAX_MOVES
            or state.get("actions_left", 3) < 3
        ):
            return None
        melee_back, ranged_front = misplaced(state)
        if not melee_back and not ranged_front:
            return None
        board = state.get("board", []) or []
        taken = {tuple(u["hex"]) for u in board if u and u.get("hex")}
        selects = {
            (int(m.group(2)), int(m.group(3))): index
            for index, label in legal
            if (m := _SELECT_BOARD.match(label)) is not None
        }
        plan = None
        if melee_back and ranged_front:
            # One swap fixes both.
            source = max(melee_back, key=lambda h: h[1])
            plan = (round_id, source, min(ranged_front, key=lambda h: h[1]), None)
        else:
            sources, rows = (
                (melee_back, FRONT_ROWS) if melee_back else (ranged_front, BACK_ROWS)
            )
            free = {r: BOARD_COLS - sum(1 for h in taken if h[1] == r) for r in rows}
            if not any(free.values()):
                return None
            source = sources[0]
            plan = (round_id, source, None, rows)
        index = selects.get(plan[1])
        if index is None:
            return None
        self._move = plan
        self._moves[round_id] = self._moves.get(round_id, 0) + 1
        self._emit_forced(state, index, dict(legal)[index])
        return index

    @staticmethod
    def _target(legal: list[LegalAction], move: tuple) -> int | None:
        _, source, swap, rows = move
        options = []
        for index, label in legal:
            m = _MOVE_TO_BOARD.match(label)
            if m is None:
                continue
            hex_ = (int(m.group(2)), int(m.group(3)))
            if swap is not None:
                if hex_ == tuple(swap):
                    return index
            elif m.group(4) is None and hex_[1] in rows:
                # Prefer the row listed first, then the column nearest the unit.
                options.append(((rows.index(hex_[1]), abs(hex_[0] - source[0])), index))
        return min(options)[1] if options else None

    def _emit_forced(self, state: GameState, index: int, label: str) -> StepDecision:
        self.emit(
            state,
            "decision",
            {
                "action": index,
                "label": label,
                "confidence": None,
                "top3": {},
                "replan_probabilities": {},
                "forced": True,
            },
        )
        return StepDecision([index])

    def _before_end(
        self, state: GameState, legal: list[LegalAction], decision: StepDecision
    ) -> StepDecision | None:
        """Fix positions before a decision that ends the round (D-63)."""
        end = _end_index(legal)
        if end is None or end not in decision.actions:
            return None
        before = decision.actions[: decision.actions.index(end)]
        if before:
            # A batch: its other actions go first, and END comes back later.
            melee_back, ranged_front = misplaced(state)
            if melee_back or ranged_front:
                return StepDecision(before, decision.replan)
            return None
        index = self._tidy(state, legal)
        if index is None:
            return None
        if decision.replan and self.settings.hold_for_plan and self.ledger is not None:
            self._ask(state["round"])
        return StepDecision([index], decision.replan)


def current_plan(ledger: Ledger | None) -> Plan | None:
    plans = ledger.plans if ledger is not None else []
    return plans[-1] if plans else None


def board_snapshot(state: GameState, phase: str) -> dict:
    """A trace "board" payload (D-52): what the seat had, saw and fought with.

    phase is "start" (planning begins: the shop Jev chose from) or "end"
    (after combat: the board that fought, HP after the fight). Board units
    also carry their hex as axial [q, r] (D-53), for scripts/view_game.py.
    """

    def unit(u: dict) -> dict:
        return {
            "name": u.get("name"),
            "star": u.get("star_level"),
            "items": list(u.get("items") or []),
        }

    def placed(u: dict) -> dict:
        return {**unit(u), "hex": u.get("hex")}

    return {
        "phase": phase,
        "hp": state.get("hp"),
        "gold": state.get("gold"),
        "level": state.get("level"),
        "xp_to_next_level": state.get("xp_to_next_level"),
        "streak": state.get("streak"),
        "board": [placed(u) for u in state.get("board") or []],
        "bench": [unit(u) for u in state.get("bench") or [] if u],
        "shop": [
            s and f"{s.get('name')} ({s.get('cost')})" for s in state.get("shop") or []
        ],
        "item_bag": list(state.get("item_bag") or []),
        "traits": [
            f"{t['name']} {t['count']}/{t['breakpoint']}"
            for t in state.get("active_traits") or []
        ],
        "opponents": [
            {"seat": o.get("seat"), "hp": o.get("hp"), "level": o.get("level")}
            for o in state.get("opponents") or []
        ],
    }


def round_line(state: GameState) -> str:
    """The template round summary every executor uses (D-22)."""
    streak = state.get("streak") or 0
    parts = [
        f"HP {state['hp']}",
        f"Gold {state['gold']}",
        f"Level {state['level']}",
    ]
    if streak:
        parts.append(f"{'win' if streak > 0 else 'loss'} streak {abs(streak)}")
    traits = state.get("active_traits") or []
    if traits:
        parts.append(", ".join(f"{t['name']} {t['count']}" for t in traits[:3]))
    return " · ".join(parts)


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.casefold()).strip("_")


# --- shared plumbing -------------------------------------------------------


@dataclass
class _Agent:
    client: object
    role: str
    tracer: object | None = None

    def context(self, state: GameState) -> "models.CallContext":
        return models.CallContext(state["round"], state.get("seconds_left"))

    def emit(self, state: GameState, kind: str, payload: dict) -> None:
        if self.tracer is None:
            return
        self.tracer.emit(
            TraceEvent(
                self.tracer.game_id,
                state["round"],
                kind,
                self.role,
                time.time(),
                state.get("seconds_left"),
                payload,
            )
        )

    def snapshot(self, state: GameState) -> None:
        """Record the board as a step begins: "start" on a round's first step
        (D-52), "step" on later ones (D-61), for the live view. A step whose
        board hasn't changed since the last snapshot records nothing."""
        seen = self.__dict__.setdefault("_snapshot_last", {})
        payload = board_snapshot(state, "step")
        if state["round"] not in seen:
            payload["phase"] = "start"
        elif seen[state["round"]] == payload:
            return
        seen[state["round"]] = {**payload, "phase": "step"}
        self.emit(state, "board", payload)

    def record_offer(self, state: GameState, offer: Offer) -> None:
        """Record what an augment or carousel offer held (D-62), so the
        runner's "pick" event, which has only the applied action index, can
        be named. Trace only: the model's request is unchanged."""
        self.emit(
            state,
            "offer",
            {
                "kind": offer.kind,
                "choices": [
                    {"index": c.index, "name": c.name, "description": c.description}
                    for c in offer.choices
                ],
            },
        )

    def fallback(self, state: GameState, reason: str) -> None:
        self.emit(
            state,
            "model_call",
            {
                "model": self.client.settings.model,
                "role": self.role,
                "outcome": "fallback",
                "reason": reason,
            },
        )


# One schema for every pick (D-58). The gateway caches the response schema
# ahead of the instructions, so a schema listing each offer's own indices
# missed the cache whenever the offer changed. pick() checks the index.
PICK_SCHEMA = {
    "type": "object",
    "properties": {"index": {"type": "integer"}},
    "required": ["index"],
    "additionalProperties": False,
}


def _plan_schema(units: list[str] | None = None) -> dict:
    """A strict JSON schema for Plan's model-written fields."""
    string_map = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {"round": {"type": "string"}, "value": {"type": "integer"}},
            "required": ["round", "value"],
            "additionalProperties": False,
        },
    }
    names = {"type": "array", "items": {"type": "string"}}
    return {
        "type": "object",
        "properties": {
            "level_targets": string_map,
            "roll_floors": string_map,
            "target_units": names,
            "carry": {"type": ["string", "null"]},
            "item_priorities": names,
            "replan_if": names,
            "notes": {"type": "string"},
        },
        "required": list(_PLAN_FIELDS),
        "additionalProperties": False,
    }


def plan_from_reply(data: dict, round_id: str) -> Plan:
    """Turn Sol's reply into a validated Plan, or raise ValueError."""
    if not isinstance(data, dict):
        raise ValueError("the reply is not a JSON object")
    try:
        fields_ = {
            "level_targets": {p["round"]: p["value"] for p in data["level_targets"]},
            "roll_floors": {p["round"]: p["value"] for p in data["roll_floors"]},
            **{k: data[k] for k in _PLAN_FIELDS[2:]},
        }
    except (KeyError, TypeError) as error:
        raise ValueError(f"missing or malformed field: {error!r}") from None
    plan = {"version": 0, "based_on_round": round_id, **fields_}
    try:
        return _PLAN_ADAPTER.validate_json(json.dumps(plan), strict=True)
    except ValidationError as error:
        raise ValueError(str(error)) from None


# --- LLM backend -----------------------------------------------------------


@dataclass
class LlmPlanner(_Agent):
    """Sol as strategist: one strict-schema call per plan or pick (D-11, D-41)."""

    task: str = ""
    cheat_sheet: str = ""

    @property
    def instructions(self) -> str:
        # Task and sheet first: the stable prefix the gateway caches (D-35).
        return f"{self.task.rstrip()}\n\n# Cheat sheet\n\n{self.cheat_sheet}"

    def plan(self, state: GameState, ledger_text: str) -> Plan:
        messages = [
            {
                "role": "user",
                "content": [
                    *models.ledger_blocks(ledger_text),
                    {"type": "text", "text": "# Game state\n\n" + render_state(state)},
                    {
                        "type": "text",
                        "text": "Write the plan for the rest of the game.",
                    },
                ],
            }
        ]
        reply = self.client.call(
            self.instructions, messages, _plan_schema(), "plan", self.context(state)
        )
        try:
            return plan_from_reply(reply.data, state["round"])
        except ValueError as error:
            # One retry with the error, then give up; the runner keeps the
            # previous plan (Phase 4, step 7).
            messages += [
                reply.message,
                {"role": "user", "content": f"That plan is invalid: {error}. Fix it."},
            ]
        reply = self.client.call(
            self.instructions, messages, _plan_schema(), "plan", self.context(state)
        )
        return plan_from_reply(reply.data, state["round"])

    def pick(self, offer: Offer, state: GameState, ledger_text: str) -> int:
        self.record_offer(state, offer)
        choices = {c.index: c for c in offer.choices}
        listing = "\n".join(
            f"{c.index}: {c.name} - {c.description}" for c in offer.choices
        )
        messages = [
            {
                "role": "user",
                "content": [
                    *models.ledger_blocks(ledger_text),
                    {"type": "text", "text": "# Game state\n\n" + render_state(state)},
                    {
                        "type": "text",
                        "text": f"Pick one {offer.kind} choice, answering with "
                        f"its index:\n{listing}",
                    },
                ],
            }
        ]
        try:
            reply = self.client.call(
                self.instructions, messages, PICK_SCHEMA, "pick", self.context(state)
            )
            index = (reply.data or {}).get("index")
        except models.ModelError as error:
            self.fallback(state, f"pick: {error}")
            return offer.choices[0].index
        if index not in choices:
            self.fallback(state, f"pick: invalid index {index!r}")
            return offer.choices[0].index
        return index


@dataclass
class LlmExecutor(_Housekeeping, _PlanWait, _Agent):
    """Sol as executor (arm B): a short batch of actions per call (D-30)."""

    task: str = ""
    cheat_sheet: str = ""
    settings: AgentSettings = field(default_factory=AgentSettings)
    ledger: Ledger | None = None
    triggers: TriggerSchedule = field(default_factory=TriggerSchedule.load)
    _round_started: dict = field(default_factory=dict, init=False, repr=False)
    # (round, when, plans in the ledger then) of the plan asked for (D-56, D-63)
    _due: tuple | None = field(default=None, init=False, repr=False)
    _hold_until: dict = field(default_factory=dict, init=False, repr=False)
    # D-63 housekeeping: last forced AUTO_PLACE, a pending move, moves per round
    _forced_at: tuple | None = field(default=None, init=False, repr=False)
    _move: tuple | None = field(default=None, init=False, repr=False)
    _moves: dict = field(default_factory=dict, init=False, repr=False)

    @property
    def instructions(self) -> str:
        return (
            f"{self.task.rstrip()}\n\nReply with up to {self.settings.max_batch} "
            "action indices from the legal list, in order, and replan set to the "
            "replan_if condition that holds, or null.\n\n"
            f"# Cheat sheet\n\n{self.cheat_sheet}"
        )

    def schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "actions": {"type": "array", "items": {"type": "integer"}},
                "replan": {"type": ["string", "null"]},
            },
            "required": ["actions", "replan"],
            "additionalProperties": False,
        }

    def step(
        self, state: GameState, legal: list[LegalAction], ledger_text: str
    ) -> StepDecision:
        self._start_round(state)
        self.snapshot(state)
        forced = self._forced(state, legal)
        if forced is not None:
            return forced
        decision = self._batch(state, legal, ledger_text)
        return self._before_end(state, legal, decision) or self._apply_holds(
            state, legal, decision
        )

    def _batch(
        self, state: GameState, legal: list[LegalAction], ledger_text: str
    ) -> StepDecision:
        messages = [
            {
                "role": "user",
                "content": [
                    *models.ledger_blocks(ledger_text),
                    {"type": "text", "text": "# Game state\n\n" + render_state(state)},
                    {
                        "type": "text",
                        "text": "# Legal actions\n\n"
                        + render_legal(legal, state, current_plan(self.ledger)),
                    },
                ],
            }
        ]
        allowed = {index for index, _ in legal}
        for attempt in range(2):
            try:
                reply = self.client.call(
                    self.instructions,
                    messages,
                    self.schema(),
                    "step",
                    self.context(state),
                )
            except models.ModelError as error:
                self.fallback(state, f"step: {error}")
                return StepDecision([end_planning(legal)])
            data = reply.data or {}
            actions = data.get("actions")
            bad = (
                "the reply has no actions list"
                if not isinstance(actions, list) or not actions
                else next(
                    (
                        f"{a!r} is not a legal index"
                        for a in actions
                        if a not in allowed
                    ),
                    None,
                )
            )
            if bad is None:
                replan = data.get("replan")
                return StepDecision(
                    actions[: self.settings.max_batch],
                    replan if isinstance(replan, str) and replan.strip() else None,
                )
            if attempt == 0:
                messages += [
                    reply.message,
                    {"role": "user", "content": f"Invalid: {bad}. Use the legal list."},
                ]
        self.fallback(state, f"step: {bad}")
        return StepDecision([end_planning(legal)])

    def round_line(self, state: GameState) -> str:
        self.emit(state, "board", board_snapshot(state, "end"))
        return round_line(state)


# --- decision backend ------------------------------------------------------


@dataclass
class DecisionExecutor(_Housekeeping, _PlanWait, _Agent):
    """Jev as executor: one typed choice per step, plus a noul per replan_if (D-28)."""

    instructions: str = ""
    rules: dict | None = None
    ledger: Ledger | None = None
    settings: AgentSettings = field(default_factory=AgentSettings)
    triggers: TriggerSchedule = field(default_factory=TriggerSchedule.load)
    _round_started: dict = field(default_factory=dict, init=False, repr=False)
    # (round, when, plans in the ledger then) of the plan asked for (D-56, D-63)
    _due: tuple | None = field(default=None, init=False, repr=False)
    _hold_until: dict = field(default_factory=dict, init=False, repr=False)
    # D-63 housekeeping: last forced AUTO_PLACE, a pending move, moves per round
    _forced_at: tuple | None = field(default=None, init=False, repr=False)
    _move: tuple | None = field(default=None, init=False, repr=False)
    _moves: dict = field(default_factory=dict, init=False, repr=False)
    # replan_if condition -> (plans in the ledger, stage) when Jev flagged it
    # (D-63): asked once a stage, not on every step
    _flagged: dict = field(default_factory=dict, init=False, repr=False)

    def payload(self, state: GameState) -> dict:
        plan = current_plan(self.ledger)
        return {
            "state": state,
            "plan": asdict(plan) if plan else None,
            "rules": rules_in_play(self.rules or {}, state, plan),
        }

    def step(
        self, state: GameState, legal: list[LegalAction], ledger_text: str
    ) -> StepDecision:
        self._start_round(state)
        self.snapshot(state)  # "start" on the round's first step, then "step"
        forced = self._forced(state, legal)
        if forced is not None:
            return forced
        decision = self._step(state, legal)
        if decision.replan:
            self._flagged[decision.replan] = (
                len(self.ledger.plans) if self.ledger is not None else 0,
                _round_key(state["round"])[0],
            )
        return self._before_end(state, legal, decision) or self._apply_holds(
            state, legal, decision
        )

    def _open_conditions(self, plan: Plan | None, state: GameState) -> list[str]:
        """The plan's replan_if conditions Jev hasn't flagged this stage (D-63).

        Jev flagged the same condition on every step, up to 27 times a game,
        and Sol answered several of them by calling the flag premature.
        """
        stage = _round_key(state["round"])[0]
        return [
            c
            for c in (plan.replan_if if plan else [])
            if self._flagged.get(c, (0, None))[1] != stage
        ]

    def _step(self, state: GameState, legal: list[LegalAction]) -> StepDecision:
        plan = current_plan(self.ledger)
        conditions = self._open_conditions(plan, state)
        replans = {
            f"replan_{i}": {
                "type": "noul",
                "instructions": f"Does this hold in the current state? {condition}",
            }
            for i, condition in enumerate(conditions)
        }
        options = legal
        flags = None  # the reply that answered the replan questions
        if len(legal) > MAX_CHOICES:
            # Two stages: a category first, then an action within it (D-29).
            # The replan questions ride on the first call (D-59).
            present = {category(label) for _, label in legal}
            flags = self._decide(
                state,
                {
                    "category": {
                        "type": "choice",
                        "instructions": self.instructions
                        + "\n\nChoose the kind of action to take next.",
                        "criteria": {
                            k: v for k, v in CATEGORIES.items() if k in present
                        },
                    },
                    **replans,
                },
            )
            if flags is None:
                return StepDecision([end_planning(legal)])
            chosen = str(flags.answers["category"].value)
            options = [(i, label) for i, label in legal if category(label) == chosen]
            options = options[:MAX_CHOICES] or legal[:MAX_CHOICES]
        if flags is not None and len(options) == 1:
            # Only one action in the category: no second call (D-59).
            index, label = options[0]
            replan, probabilities = self._replan(flags, conditions)
            self.emit(
                state,
                "decision",
                {
                    "action": index,
                    "label": label,
                    "confidence": None,
                    "top3": {},
                    "replan_probabilities": probabilities,
                    "only_option": True,
                },
            )
            return StepDecision([index], replan)
        notes = annotations(options, state, plan)
        questions = {
            "action": {
                "type": "choice",
                "instructions": self.instructions
                + "\n\nChoose the next action. Notes in parentheses come from the "
                "plan and the state.",
                "criteria": {
                    str(index): label
                    + (f" ({notes[index]})" if notes.get(index) else "")
                    for index, label in options
                },
            },
            **({} if flags is not None else replans),
        }
        reply = self._decide(state, questions)
        if reply is None:
            return StepDecision([end_planning(legal)])

        answer = reply.answers["action"]
        allowed = {str(index) for index, _ in options}
        if str(answer.value) not in allowed:  # can't happen, but checked (D-28)
            self.fallback(state, f"step: key {answer.value!r} is not legal")
            return StepDecision([end_planning(legal)])
        replan, probabilities = self._replan(flags or reply, conditions)
        top = sorted((answer.probabilities or {}).items(), key=lambda kv: -kv[1])[:3]
        self.emit(
            state,
            "decision",
            {
                "action": int(answer.value),
                "label": dict(options)[int(answer.value)],
                "confidence": answer.confidence,
                "top3": dict(top),
                "replan_probabilities": probabilities,
            },
        )
        return StepDecision([int(answer.value)], replan)

    def _replan(
        self, reply: "models.DecisionReply", conditions: list[str]
    ) -> tuple[str | None, dict[str, float]]:
        """The first replan_if condition at or over the threshold, and all of them."""
        replan = None
        probabilities = {}
        for i, condition in enumerate(conditions):
            p = float(reply.answers[f"replan_{i}"].value)
            probabilities[condition] = p
            if replan is None and p >= self.settings.replan_threshold:
                replan = condition
        return replan, probabilities

    def _decide(
        self, state: GameState, questions: dict
    ) -> "models.DecisionReply | None":
        try:
            return self.client.decide(
                self.payload(state), questions, self.context(state)
            )
        except models.ModelError as error:
            # The client already retried once (max_retries = 1); now fall back.
            self.fallback(state, f"step: {error}")
            return None

    def round_line(self, state: GameState) -> str:
        self.emit(state, "board", board_snapshot(state, "end"))
        return round_line(state)


@dataclass
class DecisionPlanner(_Agent):
    """Jev as strategist (arm C): a plan assembled from typed answers (D-31)."""

    instructions: str = ""
    rules: dict | None = None
    menus: dict | None = None
    settings: AgentSettings = field(default_factory=AgentSettings)

    def _champions(self) -> list[str]:
        return [c["name"] for c in (self.rules or {}).get("champions", [])]

    def _items(self) -> list[str]:
        return [
            i["name"]
            for i in (self.rules or {}).get("items", [])
            if i["category"] == "advanced"
        ]

    def questions(self) -> dict:
        menus = self.menus or {}
        econ = menus.get("econ", {})
        text = self.instructions
        questions = {
            "econ": {
                "type": "choice",
                "instructions": text + "\n\nChoose the economy plan.",
                "criteria": {
                    name: "level by round "
                    + ", ".join(
                        f"{r} → {lvl}" for r, lvl in preset["level_targets"].items()
                    )
                    for name, preset in econ.items()
                },
            },
            "carry": {
                "type": "choice",
                "instructions": text
                + "\n\nChoose the carry: the champion to give the best items.",
                "criteria": {"none": "No carry yet"}
                | {slug(name): name for name in self._champions()},
            },
        }
        for name in self._champions():
            questions[f"unit_{slug(name)}"] = {
                "type": "noul",
                "instructions": f"Should {name} be on the final board?",
            }
        for name in self._items():
            questions[f"item_{slug(name)}"] = {
                "type": "noul",
                "instructions": f"Should {name} be one of the first items built?",
            }
        for k, condition in enumerate(menus.get("replan_conditions", [])):
            questions[f"replan_{k}"] = {
                "type": "noul",
                "instructions": f"Should the plan be revisited when: {condition}?",
            }
        return questions

    def plan(self, state: GameState, ledger_text: str) -> Plan:
        payload = {"state": state, "plan": None, "rules": self.rules or {}}
        reply = self.client.decide(payload, self.questions(), self.context(state))
        answers = reply.answers
        preset = (self.menus or {})["econ"][str(answers["econ"].value)]

        def top(
            prefix: str, names: list[str], limit: int, threshold: float
        ) -> list[str]:
            scored = [(float(answers[f"{prefix}_{slug(n)}"].value), n) for n in names]
            scored.sort(key=lambda pair: -pair[0])
            return [n for p, n in scored if p >= threshold][:limit]

        champions = {slug(n): n for n in self._champions()}
        carry = champions.get(str(answers["carry"].value))
        conditions = (self.menus or {}).get("replan_conditions", [])
        threshold = self.settings.unit_threshold
        return Plan(
            version=0,
            based_on_round=state["round"],
            level_targets=dict(preset["level_targets"]),
            roll_floors=dict(preset["roll_floors"]),
            target_units=top(
                "unit", self._champions(), self.settings.max_units, threshold
            ),
            carry=carry,
            item_priorities=top(
                "item", self._items(), self.settings.max_items, threshold
            ),
            replan_if=[
                c
                for k, c in enumerate(conditions)
                if float(answers[f"replan_{k}"].value) >= self.settings.replan_threshold
            ],
        )

    def pick(self, offer: Offer, state: GameState, ledger_text: str) -> int:
        self.record_offer(state, offer)
        payload = {"state": state, "plan": None, "rules": self.rules or {}}
        question = {
            "pick": {
                "type": "choice",
                "instructions": self.instructions
                + f"\n\nPick one {offer.kind} choice.",
                "criteria": {
                    str(c.index): f"{c.name}: {c.description}" for c in offer.choices
                },
            }
        }
        try:
            reply = self.client.decide(payload, question, self.context(state))
            index = int(reply.answers["pick"].value)
        except (models.ModelError, ValueError, KeyError) as error:
            self.fallback(state, f"pick: {error}")
            return offer.choices[0].index
        if index not in {c.index for c in offer.choices}:
            self.fallback(state, f"pick: invalid index {index}")
            return offer.choices[0].index
        return index


# --- construction ----------------------------------------------------------


def _read(path: str | Path) -> str:
    path = Path(path)
    return (path if path.is_absolute() else REPO_ROOT / path).read_text(
        encoding="utf-8"
    )


def build_agents(
    config: dict,
    *,
    ledger: Ledger,
    tracer=None,
    prompts_dir: Path = PROMPTS,
    **client_kwargs,
) -> tuple[Planner, Executor]:
    """The planner and executor an arm config describes (D-30, D-31)."""
    settings = AgentSettings.from_config(config)
    sol_sheet = (prompts_dir / "cheat_sheet_sol.md").read_text(encoding="utf-8")
    jev_rules = json.loads(
        (prompts_dir / "cheat_sheet_jev.json").read_text(encoding="utf-8")
    )
    menus = tomllib.loads((prompts_dir / "plan_menus.toml").read_text(encoding="utf-8"))

    def client(role: str):
        return models.make_client(
            config[role], role=role, tracer=tracer, **client_kwargs
        )

    planner_table, executor_table = config["planner"], config["executor"]
    planner_client, executor_client = client("planner"), client("executor")
    planner_task = _read(planner_table.get("prompt") or prompts_dir / "planner.md")
    executor_task = _read(executor_table.get("prompt") or prompts_dir / "executor.md")

    if isinstance(planner_client, models.LlmClient):
        planner = LlmPlanner(planner_client, "planner", tracer, planner_task, sol_sheet)
    else:
        planner = DecisionPlanner(
            planner_client, "planner", tracer, planner_task, jev_rules, menus, settings
        )
    if isinstance(executor_client, models.LlmClient):
        executor = LlmExecutor(
            executor_client,
            "executor",
            tracer,
            executor_task,
            sol_sheet,
            settings,
            ledger,
        )
    else:
        executor = DecisionExecutor(
            executor_client,
            "executor",
            tracer,
            executor_task,
            jev_rules,
            ledger,
            settings,
        )
    return planner, executor

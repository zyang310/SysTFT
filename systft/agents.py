"""Agent role interfaces and deterministic implementations for tests."""

import json
import re
import time
import tomllib
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol, get_args

from pydantic import TypeAdapter, ValidationError

from systft import models
from systft.cheat_sheet import section_selection, select_sections
from systft.env.base import GameState, LegalAction, Offer
from systft.ledger import Ledger, Plan, SpendMode
from systft.tracing import TraceEvent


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
_ACTIONABLE_PLAN_FIELDS = (
    "sell_list",
    "spend_mode",
    "rolldown_to",
    "item_assignments",
    "board_now",
    "hp_rules",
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
    # Hold END_PLANNING while a plan aimed at this round or an earlier one is
    # being written, up to shortly before the deadline. The runner reads it,
    # since it knows which request is in flight (D-72, replacing D-56's wait
    # in the executors). Other rounds end when Jev is done.
    hold_for_plan: bool = False
    replan_missing_carry: bool = False
    equip_loose_components: bool = False
    cheat_sheet_sections: tuple[str, ...] | None = None

    @classmethod
    def from_config(cls, config: dict) -> "AgentSettings":
        table = config.get("agents", {})
        unknown = set(table) - set(cls.__dataclass_fields__)
        if unknown:
            raise ValueError(f"unknown [agents] settings: {sorted(unknown)}")
        return cls(**{**table, "cheat_sheet_sections": section_selection(config)})


# --- inputs ----------------------------------------------------------------


def _opponent_targets(opponent: dict, targets: set[str]) -> list[str]:
    if opponent.get("hp", 0) <= 0:
        return []
    return sorted(targets.intersection(opponent.get("unit_names", ())))


def _contested_targets(state: GameState, plan: Plan | None) -> dict[str, int]:
    targets = set(plan.target_units) if plan else set()
    return dict(
        Counter(
            unit
            for opponent in state.get("opponents", ())
            for unit in _opponent_targets(opponent, targets)
        )
    )


def _scouting_state(
    state: GameState, plan: Plan | None, *, detailed: bool
) -> GameState:
    if not detailed and "item_bag_recipes" in state:
        state = {key: value for key, value in state.items() if key != "item_bag_recipes"}
    if "opponents" not in state:
        return state
    targets = set(plan.target_units) if plan else set()
    opponents = []
    for opponent in state["opponents"]:
        summary = {
            key: opponent[key] for key in ("seat", "hp", "level") if key in opponent
        }
        if detailed:
            summary.update(
                active_traits=opponent.get(
                    "active_traits", opponent.get("top_traits", [])
                ),
                main_units=opponent.get("main_units", []),
                contesting=_opponent_targets(opponent, targets),
            )
        opponents.append(summary)
    compact = {**state, "opponents": opponents}
    if counts := _contested_targets(state, plan):
        compact["contested_targets"] = counts
    return compact


def render_state(
    state: GameState, plan: Plan | None = None, *, detailed: bool = True
) -> str:
    """Compact text of a game state for the LLM backend (D-12)."""
    lines = []
    for key, value in _scouting_state(state, plan, detailed=detailed).items():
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
    before_interest = min(gold, INTEREST_CAP_GOLD) // 10
    interest_lost = before_interest - min(after, INTEREST_CAP_GOLD) // 10
    if interest_lost > 0:
        return f"drops below {before_interest * 10}g, losing {interest_lost} interest"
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
_EQUIP = re.compile(r"^Equip (.+?) on (.+?) at (.+)$")
_SELECT = re.compile(r"^Select (.+?) on (.+?) to move it$")
_MOVE = re.compile(r"^Move (.+?) to board \([^)]+\)(?:, swapping with (.+))?$")
_COST = re.compile(r"\((\d+)g\)$")


def _is_auto_place(label: str) -> bool:
    """AUTO_PLACE, with or without the adapter's first-move preview (D-71)."""
    return label.partition(" — ")[0].casefold() == "auto_place"


def _sellable(
    label: str, state: GameState, plan: Plan | None, owned: dict[str, int]
) -> bool:
    """A bench unit the plan has no use for (D-63): not a target, the carry,
    a board_now unit or an item holder, a 1-star, and not one of a pair that a
    third copy would upgrade. Jev sold one unit in a game whose bench stayed
    full from 3-2, while Sol's plans asked for the clutter to go."""
    match = _SELL_BENCH.match(label)
    if match is None or plan is None:
        return False
    marked = match.group(1)
    name = _base(marked)
    stars = len(marked) - len(name)
    keep = (
        set(plan.target_units)
        | ({plan.carry} if plan.carry else set())
        | set(plan.board_now)
        | set(plan.item_assignments)
    )
    return name not in keep and stars <= 1 and owned.get(name, 0) < 2


def _equip_notes(
    item: str,
    name: str,
    holder: dict,
    assignments: dict[str, list[str]],
    carry: str | None,
    bag_recipes: dict[str, str],
    fielded: set[str] = frozenset(),
) -> tuple[list[str], bool]:
    """Notes for an Equip option from the plan's item_assignments (D-66)."""
    if item.casefold().endswith("item remover"):
        held = set(holder.get("items", [])) - set(assignments.get(name, []))
        recipients = [
            unit
            for unit, items in assignments.items()
            if unit != name and held.intersection(items)
        ]
        if recipients:
            parts = [
                f"planned transfer to {', '.join(recipients)}; returns held items to the bag"
            ]
            # Stripping a fighting unit for a benched one leaves the items idle
            # (seed 1013 moved Sterak's Gage to a benched carry and back, D-73).
            benched = [unit for unit in recipients if unit not in fielded]
            if name in fielded and len(benched) == len(recipients):
                verb = "is" if len(benched) == 1 else "are"
                parts.append(f"{', '.join(benched)} {verb} not fielded")
                return parts, False
            return parts, True
        return ["avoid removing items without a planned transfer"], False
    if item in _UTILITY_NOTES:
        return [_UTILITY_NOTES[item]], False
    completed = holder.get("item_completions", {}).get(item)
    parts = [f"→ completes {completed}"] if completed else []
    started = None
    if not completed:
        started = next(
            (wanted for wanted in assignments.get(name, ()) if wanted in bag_recipes),
            None,
        )
        if started:
            parts.append(f"starts {started} with {bag_recipes[started]} in the bag")
    recipients = [
        unit for unit, items in assignments.items()
        if (completed or started or item) in items
    ]
    if name in recipients:
        parts.append("matches item_assignments")
    elif recipients:
        parts.append(f"assigned to {', '.join(recipients)}")
    elif name in assignments:
        parts.append("outside this unit's item_assignments")
    elif name == carry:
        parts.append("on the carry")
    return parts, name in recipients or bool(
        completed and not recipients and name not in assignments
    )


def annotations(
    legal: list[LegalAction], state: GameState, plan: Plan | None
) -> dict[int, str]:
    """A short note per action from the state and plan (Phase 6, D-48).

    The plan's directives (D-65) drive the notes when it has them; the
    item-holder, sell and low-HP rules (D-59, D-63) fill in where it doesn't.
    Notes only inform: every legal action stays offered, and at most one is
    marked recommended (D-66).
    """
    gold, level = state.get("gold", 0), state.get("level", 0)
    hp = state.get("hp", 100)
    holder = item_holder(state, plan)
    now = _round_key(state.get("round", "0-0"))
    owned = _owned(state)
    board_units = [unit for unit in state.get("board", []) or [] if unit]
    board = len(board_units)
    board_names = {unit["name"] for unit in board_units}
    fielded = {unit["name"] for unit in board_units if unit.get("hex")}
    bench = state.get("bench", []) or []
    bench_free = state.get("bench_free", sum(1 for unit in bench if not unit))
    bench_full = bool(bench) and bench_free == 0
    units_at = {f"bench {slot}": unit for slot, unit in enumerate(bench) if unit}
    units_at.update(
        (f"board ({unit['hex'][0]},{unit['hex'][1]})", unit)
        for unit in board_units
        if unit.get("hex")
    )
    sellable = [label for _, label in legal if _sellable(label, state, plan, owned)]
    targets = set(plan.target_units) if plan else set()
    carry = plan.carry if plan else None
    board_now = set(plan.board_now) if plan else set()
    wanted_buys = targets | board_now
    sell_list = set(plan.sell_list) if plan else set()
    assignments = plan.item_assignments if plan else {}
    contested = _contested_targets(state, plan)

    level_note = None
    mode, floor = "save", None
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
        if now > (0, 0):
            mode, floor = plan.spending(state["round"], state.get("hp"))
    if mode == "spend_excess":
        floor = max(INTEREST_CAP_GOLD, floor or 0)
    # Below LOW_HP the primer says go all in: no floor applies (D-59).
    low_hp = hp < LOW_HP
    behind_level = bool(level_note and level_note.startswith("needed"))
    useful_buys = 0
    components = 0
    end_actions = []
    recommended: tuple[int, int] | None = None

    notes: dict[int, str] = {}
    for index, label in legal:
        parts: list[str | None] = []
        priority = None
        text = label.replace("_", " ").casefold()
        if text == END_PLANNING_LABEL:
            end_actions.append(index)
            continue
        if text.startswith(("pick ", "open artifact armory key")) or (
            text.startswith("take ") and text.endswith(("chest", "armory", "anvil"))
        ):
            priority = 1
        elif (match := _BUY.match(label)) is not None:
            name, cost = match.group(1), int(match.group(2))
            if name in targets:
                parts.append("target unit")
            if count := contested.get(name):
                parts.append(
                    f"contested by {count} opponent{'s' if count != 1 else ''}"
                )
            if name in board_now and name not in board_names:
                parts.append("wanted for board_now")
            count = owned.get(name, 0)
            if count == 2:
                parts.append("you own 2: a third makes a 2-star")
            elif count:
                parts.append(f"you own {count}")
            if cost <= gold and (name in wanted_buys or count):
                useful_buys += 1
                priority = 2
            parts.append(_interest_note(gold, cost))
        elif text.startswith("buy") and "xp" in text:
            cost = int(match[1]) if (match := _COST.search(label)) else 4
            excess = _excess_note(gold, cost)
            xp_note = level_note
            if excess and xp_note and xp_note.startswith("not needed"):
                xp_note = xp_note.replace("not needed", "not required", 1)
            if gold >= cost and (behind_level or (mode != "rolldown" and excess)):
                priority = 5
            parts += [xp_note, excess, _interest_note(gold, cost)]
        elif text.startswith("reroll"):
            cost = int(match[1]) if (match := _COST.search(label)) else REROLL_GOLD
            if bench_full:
                parts.append(
                    "bench full: a new shop can only merge copies"
                    + (
                        f"; sell {len(sellable)} unit(s) not in the plan first"
                        if sellable
                        else ""
                    )
                )
            if low_hp:
                parts.append(
                    f"HP {hp}, below {LOW_HP}: roll down, the floor no longer applies"
                )
                if gold >= cost:
                    priority = 7
            else:
                if mode == "rolldown":
                    parts.append(f"plan says roll down to {floor}g")
                if plan and floor is None:
                    if gold - cost >= INTEREST_CAP_GOLD:
                        parts.append("no roll floor yet, but gold above 50 is spare")
                        priority = 7
                    else:
                        parts.append("plan says save gold: no rolling yet")
                elif floor is not None:
                    if gold - cost < floor:
                        parts.append(f"breaks the plan's {floor}g roll floor")
                    else:
                        parts.append(
                            f"{gold - floor}g above the plan's {floor}g floor: roll"
                        )
                        priority = 7
                elif gold - cost >= INTEREST_CAP_GOLD:
                    priority = 7
            if bench_full and sellable:
                priority = None  # sell first
            parts += [_excess_note(gold, cost), _interest_note(gold, cost)]
        elif (match := _SELL.match(label)) is not None:
            name = match.group(1).rstrip("*")
            if name in board_now:
                parts.append("on board_now: keep it")
            elif name in targets or name == carry:
                parts.append("target unit: keep it")
            elif name in sell_list:
                parts.append("on sell_list: sell")
                if (
                    (bench_full and " from bench " in label)
                    or gold < 4
                    and behind_level
                ):
                    priority = 4
            elif label in sellable:
                parts.append(
                    "not in the plan: sell"
                    + (", the bench is full" if bench_full else "")
                )
                if bench_full:
                    priority = 4
            elif plan:
                parts.append("not in the plan")
        elif (match := _SELECT.match(label)) is not None:
            name, location = match.groups()
            if name.rstrip("*") in board_now - board_names and location.startswith(
                "bench "
            ):
                parts.append("board_now: select to field this unit")
            else:
                parts.append("manual move; AUTO_PLACE is usually better")
        elif (match := _MOVE.match(label)) is not None:
            name, swap = match.groups()
            if name.rstrip("*") in board_now - board_names and (
                not swap or swap.rstrip("*") not in board_now
            ):
                parts.append("fields a board_now unit")
        elif _is_auto_place(label):
            parts.append(
                f"board has {board} units at level {level}"
                + (": open slots" if board < level else "")
            )
            if board_now & board_names:
                parts.append("may swap out a board_now unit")
                if board_now <= board_names:
                    parts.append("board_now is already fielded")
            if board < level or not board_now:
                priority = 3
        elif (match := _EQUIP.match(label)) is not None:
            item, name, location = match.groups()
            unit = _base(name)
            on_board = location.startswith("board ")
            is_component = item not in _UTILITY_NOTES and item not in _DUPLICATORS
            components += is_component and on_board
            if assignments and item not in _DUPLICATORS:
                parts, useful = _equip_notes(
                    item,
                    unit,
                    units_at.get(location, {}),
                    assignments,
                    carry,
                    state.get("item_bag_recipes", {}).get(item, {}),
                    fielded,
                )
            else:
                # No item_assignments: the carry or item holder stands in for
                # them, and utility items say what they do (D-59).
                note = _equip_note(item, unit, state, plan, holder)
                parts.append(note)
                if item.casefold().endswith("item remover"):
                    parts.append("avoid removing items without a planned transfer")
                # The adapter's simulator recipe also covers bench units (D-66).
                completed = (
                    units_at.get(location, {}).get("item_completions", {}).get(item)
                )
                if completed and "completes" not in (note or ""):
                    parts.append(f"→ completes {completed}")
                useful = (
                    owned.get(unit, 0) == 2
                    if item in _DUPLICATORS
                    else is_component
                    and (bool(completed) or (on_board and unit in (holder, carry)))
                )
            if useful:
                priority = 6
        note = "; ".join(p for p in parts if p)
        if note:
            notes[index] = note
        if priority is not None and (recommended is None or priority < recommended[0]):
            recommended = (priority, index)

    todo = []
    if useful_buys:
        todo.append(f"{useful_buys} affordable buy(s) of target or owned units")
    if board < level and any(bench):
        todo.append(f"{level - board} open board slot(s)")
    if sellable and bench_free <= 1:
        todo.append(
            f"bench {'full' if bench_full else 'nearly full'}: "
            f"{len(sellable)} unit(s) not in the plan to sell"
        )
    if behind_level:
        todo.append("behind the level plan")
    if components:
        todo.append(
            f"{components} way(s) to equip an item on the board"
            + (f" (item holder: {holder})" if holder and not assignments else "")
        )
    end_notes = ["still to do: " + ", ".join(todo)] if todo else []
    if low_hp and gold >= REROLL_GOLD:
        end_notes.append(f"HP {hp}, below {LOW_HP}, with {gold}g unspent")
    elif mode in ("spend_excess", "rolldown") and floor is not None and gold > floor:
        end_notes.append(f"plan says spend: {gold - floor} gold to spend first")
    elif floor is not None and gold - floor >= REROLL_GOLD:
        end_notes.append(f"{gold - floor}g above the plan's {floor}g roll floor")
    if gold > INTEREST_CAP_GOLD:
        end_notes.append(f"ending now wastes {gold - INTEREST_CAP_GOLD}g above the cap")
    for index in end_actions:
        notes[index] = (
            "; ".join(end_notes) or f"nothing left in the plan; {gold}g saved"
        )
    if recommended is not None:
        index = recommended[1]
        notes[index] = (
            f"{notes[index]}; recommended" if index in notes else "recommended"
        )
    return notes


def category(label: str) -> str:
    text = label.casefold()
    if text == END_PLANNING_LABEL:
        return "end"
    if text.partition(" — ")[0] == "auto_place":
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
        if label.replace("_", " ").casefold() == END_PLANNING_LABEL:
            return index
    return None


class _PlanWait:
    """Round bookkeeping and the D-51 minimum-round hold, for both executors.

    Waiting for Sol's plan moved to the runner (D-72), which knows which
    request is in flight and the round it is for. What stays here is the
    fixed ``min_round_s`` hold of the D-51 experiment config.

    Needs ``settings``, ``ledger`` and ``_round_started`` on the class that
    uses it.
    """

    def _start_round(self, state: GameState) -> bool:
        """Note a round's first step; True if this is it."""
        round_id = state["round"]
        if round_id in self._round_started:
            return False
        self._round_started[round_id] = time.monotonic()
        return True

    def _apply_holds(
        self, state: GameState, legal: list[LegalAction], decision: StepDecision
    ) -> StepDecision:
        """Return ``decision``, or hold a lone END_PLANNING for min_round_s."""
        end = _end_index(legal)
        if end is not None and decision.actions == [end] and self.settings.min_round_s > 0:
            started = self._round_started[state["round"]]
            return self._hold(state, decision, started + self.settings.min_round_s)
        return decision

    def _hold(
        self, state: GameState, decision: StepDecision, until: float
    ) -> StepDecision:
        """Keep the round open until ``until`` (D-51), never past the timer.

        Returns an empty decision when a new plan arrives, so the runner asks
        again with fresh state; otherwise END_PLANNING once the time is up.
        """
        if state.get("seconds_left") is not None:
            until = min(until, time.monotonic() + state["seconds_left"] - 1.0)
        versions = len(self.ledger.plans) if self.ledger is not None else 0
        while time.monotonic() < until:
            if self.ledger is not None and len(self.ledger.plans) != versions:
                return StepDecision([], decision.replan)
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
        auto = next((i for label, i in labels.items() if _is_auto_place(label)), None)
        key = (state["round"], board)
        if (
            auto is not None
            and board < state.get("level", 0)
            and bench
            and self._forced_at != key
        ):
            self._forced_at = key  # once per board size, in case nothing fits
            return self._emit_forced(state, auto, dict(legal)[auto])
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

    def _emit_forced(
        self, state: GameState, index: int, label: str, *, reason: str | None = None
    ) -> StepDecision:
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
                **({"reason": reason} if reason else {}),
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
    spend_mode = {"type": "string", "enum": list(get_args(SpendMode))}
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
            "sell_list": names,
            "spend_mode": spend_mode,
            "rolldown_to": {"type": ["integer", "null"]},
            "item_assignments": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"unit": {"type": "string"}, "items": names},
                    "required": ["unit", "items"],
                    "additionalProperties": False,
                },
            },
            "board_now": names,
            "hp_rules": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "hp_below": {"type": "integer"},
                        "roll_floor": {"type": "integer"},
                        "spend_mode": spend_mode,
                    },
                    "required": ["hp_below", "roll_floor", "spend_mode"],
                    "additionalProperties": False,
                },
            },
        },
        "required": [*_PLAN_FIELDS, *_ACTIONABLE_PLAN_FIELDS],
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
            **{k: data[k] for k in _ACTIONABLE_PLAN_FIELDS if k in data},
        }
        if "item_assignments" in fields_:
            assignments = fields_["item_assignments"]
            fields_["item_assignments"] = {p["unit"]: p["items"] for p in assignments}
            if len(fields_["item_assignments"]) != len(assignments):
                raise ValueError("combine item assignments for the same unit")
    except (KeyError, TypeError) as error:
        raise ValueError(f"missing or malformed field: {error!r}") from None
    plan = {"version": 0, "based_on_round": round_id, **fields_}
    try:
        result = _PLAN_ADAPTER.validate_json(
            json.dumps(plan), strict=True, extra="forbid"
        )
        if result.spend_mode == "rolldown" and result.rolldown_to is None:
            raise ValueError("rolldown requires a gold target in rolldown_to")
        return result
    except ValidationError as error:
        raise ValueError(str(error)) from None


# --- LLM backend -----------------------------------------------------------


@dataclass
class LlmPlanner(_Agent):
    """Sol as strategist: one strict-schema call per plan or pick (D-11, D-41)."""

    task: str = ""
    cheat_sheet: str = ""
    ledger: Ledger | None = None

    @property
    def instructions(self) -> str:
        # Task and sheet first: the stable prefix the gateway caches (D-35).
        return f"{self.task.rstrip()}\n\n# Cheat sheet\n\n{self.cheat_sheet}"

    def plan(self, state: GameState, ledger_text: str) -> Plan:
        snapshot = render_state(state, current_plan(self.ledger))
        messages = [
            {
                "role": "user",
                "content": [
                    *models.ledger_blocks(ledger_text),
                    {"type": "text", "text": "# Game state\n\n" + snapshot},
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
        snapshot = render_state(state, current_plan(self.ledger))
        messages = [
            {
                "role": "user",
                "content": [
                    *models.ledger_blocks(ledger_text),
                    {"type": "text", "text": "# Game state\n\n" + snapshot},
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
    _round_started: dict = field(default_factory=dict, init=False, repr=False)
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
        plan = current_plan(self.ledger)
        snapshot = render_state(state, plan, detailed=False)
        messages = [
            {
                "role": "user",
                "content": [
                    *models.ledger_blocks(ledger_text),
                    {"type": "text", "text": "# Game state\n\n" + snapshot},
                    {
                        "type": "text",
                        "text": "# Legal actions\n\n"
                        + render_legal(legal, state, plan),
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
    _round_started: dict = field(default_factory=dict, init=False, repr=False)
    # D-63 housekeeping: last forced AUTO_PLACE, a pending move, moves per round
    _forced_at: tuple | None = field(default=None, init=False, repr=False)
    _move: tuple | None = field(default=None, init=False, repr=False)
    _moves: dict = field(default_factory=dict, init=False, repr=False)
    # replan_if condition -> (plans in the ledger, stage) when Jev flagged it
    # (D-63): asked once a stage, not on every step
    _flagged: dict = field(default_factory=dict, init=False, repr=False)
    _component_round: str | None = field(default=None, init=False, repr=False)
    _components_left: int = field(default=0, init=False, repr=False)

    def payload(self, state: GameState) -> dict:
        plan = current_plan(self.ledger)
        return {
            "state": _scouting_state(state, plan, detailed=False),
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
        if self._component_round == state["round"] and self._components_left:
            equip = self._finish_component(state, legal)
            if equip is not None:
                return equip
        decision = self._step(state, legal)
        if decision.replan:
            self._flagged[decision.replan] = (
                len(self.ledger.plans) if self.ledger is not None else 0,
                _round_key(state["round"])[0],
            )
        tidy = self._before_end(state, legal, decision)
        if tidy is not None:
            return tidy
        if (
            self.settings.equip_loose_components
            and self._component_round != state["round"]
            and _end_index(legal) in decision.actions
        ):
            self._component_round = state["round"]
            components = self._component_names()
            self._components_left = sum(
                item in components for item in state.get("item_bag", ())
            )
            if self._components_left and (
                equip := self._finish_component(state, legal)
            ):
                return StepDecision(equip.actions, decision.replan)
        return self._apply_holds(state, legal, decision)

    def _component_names(self) -> set[str]:
        return {
            item["name"]
            for item in (self.rules or {}).get("items", ())
            if item["category"] == "component"
        }

    def _finish_component(
        self, state: GameState, legal: list[LegalAction]
    ) -> StepDecision | None:
        # Each pass can equip at most the original bag's component count.
        # Leave one action for END_PLANNING and re-read legal indices after each equip.
        seconds = state.get("seconds_left")
        if state.get("actions_left", 2) >= 2 and (seconds is None or seconds > 1):
            action = self._component_action(state, legal)
            if action is not None:
                self._components_left -= 1
                return self._emit_forced(state, *action, reason="loose_component")
        self._components_left = 0
        return None

    def _component_action(
        self, state: GameState, legal: list[LegalAction]
    ) -> LegalAction | None:
        plan = current_plan(self.ledger)
        holder = item_holder(state, plan)
        assignments = plan.item_assignments if plan else {}
        components = self._component_names()
        board = {
            f"board ({u['hex'][0]},{u['hex'][1]})": u
            for u in state.get("board", ())
            if u and u.get("hex")
        }
        recipes = state.get("item_bag_recipes", {})
        options = []
        for index, label in legal:
            match = _EQUIP.match(label)
            if match is None:
                continue
            item, _, location = match.groups()
            if item not in components or location not in board:
                continue
            unit = board[location]
            name = unit["name"]
            completion = unit.get("item_completions", {}).get(item)
            assigned = assignments.get(name, ())
            planned = (
                completion in assigned
                if completion
                else any(recipe in recipes.get(item, {}) for recipe in assigned)
            )
            priority = (
                planned,
                name == holder,
                bool(completion),
                unit.get("star_level", 1),
                unit.get("cost", 0),
            )
            options.append((priority, (index, label)))
        return max(options, key=lambda option: option[0])[1] if options else None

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
        # Notes over every legal action, so at most one is recommended and the
        # category or group holding it can say so (D-66).
        notes = annotations(legal, state, plan)
        recommended = next(
            (label for i, label in legal if notes.get(i, "").endswith("recommended")),
            None,
        )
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
                            k: v
                            + (
                                f" (contains the recommended action: {recommended})"
                                if recommended and category(recommended) == k
                                else ""
                            )
                            for k, v in CATEGORIES.items()
                            if k in present
                        },
                    },
                    **replans,
                },
            )
            if flags is None:
                return StepDecision([end_planning(legal)])
            chosen = str(flags.answers["category"].value)
            options = [(i, label) for i, label in legal if category(label) == chosen]
            if not options:
                self.fallback(state, f"step: unknown action category {chosen!r}")
                return StepDecision([end_planning(legal)])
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
        if len(options) > MAX_CHOICES:
            # Every option stays reachable: pick a group first (D-66).
            groups = {
                str(start): options[start : start + MAX_CHOICES]
                for start in range(0, len(options), MAX_CHOICES)
            }
            reply = self._decide(
                state,
                {
                    "group": {
                        "type": "choice",
                        "instructions": "Choose which group of legal actions to inspect.",
                        "criteria": {
                            key: f"{group[0][1]} through {group[-1][1]}"
                            + (
                                " (contains the recommended action)"
                                if any(label == recommended for _, label in group)
                                else ""
                            )
                            for key, group in groups.items()
                        },
                    }
                },
            )
            if reply is None:
                return StepDecision([end_planning(legal)])
            options = groups.get(str(reply.answers["group"].value), [])
            if not options:
                self.fallback(state, "step: unknown action group")
                return StepDecision([end_planning(legal)])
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
    ledger: Ledger | None = None
    meta: dict = field(default_factory=dict)

    def payload(self, state: GameState) -> dict:
        plan = current_plan(self.ledger)
        payload = {
            "state": _scouting_state(state, plan, detailed=True),
            "plan": asdict(plan) if plan else None,
            "rules": self.rules or {},
        }
        if self.meta:
            payload["meta"] = self.meta
        return payload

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
        reply = self.client.decide(
            self.payload(state), self.questions(), self.context(state)
        )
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
        # The typed menu selects an economy schedule and final comp. The
        # state-specific directives use Plan defaults until the menus ask for them.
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
            reply = self.client.decide(
                self.payload(state), question, self.context(state)
            )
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
        planner = LlmPlanner(
            planner_client, "planner", tracer, planner_task,
            select_sections(sol_sheet, settings.cheat_sheet_sections), ledger,
        )
    else:
        if settings.cheat_sheet_sections is not None:
            raise ValueError("cheat_sheet_sections requires an LLM planner")
        live_meta = prompts_dir / "meta_comps.toml"
        sim_meta = prompts_dir / "meta_sim_results.json"
        meta = {}
        if live_meta.is_file():
            meta["live"] = tomllib.loads(live_meta.read_text(encoding="utf-8"))
        if sim_meta.is_file():
            sim = json.loads(sim_meta.read_text(encoding="utf-8"))
            meta["sim"] = sim
        planner = DecisionPlanner(
            planner_client,
            "planner",
            tracer,
            planner_task,
            jev_rules,
            menus,
            settings,
            ledger,
            meta,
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

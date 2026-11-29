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
    # Hold END_PLANNING while a plan aimed at this round is being written,
    # up to shortly before the deadline (D-63). Read by the runner.
    hold_for_plan: bool = False

    @classmethod
    def from_config(cls, config: dict) -> "AgentSettings":
        table = config.get("agents", {})
        unknown = set(table) - set(cls.__dataclass_fields__)
        if unknown:
            raise ValueError(f"unknown [agents] settings: {sorted(unknown)}")
        return cls(**table)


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


_BUY = re.compile(r"^Buy (.+?) \((\d+)g\) from shop slot")
_SELL = re.compile(r"^Sell (.+?) from ")
_EQUIP = re.compile(r"^Equip (.+?) on (.+?) at (.+)$")
_SELECT = re.compile(r"^Select (.+?) on (.+?) to move it$")
_MOVE = re.compile(r"^Move (.+?) to board \([^)]+\)(?:, swapping with (.+))?$")
_COST = re.compile(r"\((\d+)g\)$")


def _equip_notes(
    item: str,
    name: str,
    holder: dict,
    assignments: dict[str, list[str]],
    carry: str | None,
    bag_recipes: dict[str, str],
    fielded: set[str] = frozenset(),
) -> tuple[list[str], bool]:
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
            # (seed 1013 moved Sterak's Gage to a benched carry and back).
            benched = [unit for unit in recipients if unit not in fielded]
            if name in fielded and len(benched) == len(recipients):
                verb = "is" if len(benched) == 1 else "are"
                parts.append(f"{', '.join(benched)} {verb} not fielded")
                return parts, False
            return parts, True
        return ["avoid removing items without a planned transfer"], False
    if item.casefold() == "reforger":
        return [
            "replaces eligible items with random items of the same category in the bag"
        ], False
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

    Notes only inform: every legal action stays offered, and nothing here
    picks for the model.
    """
    gold, level = state.get("gold", 0), state.get("level", 0)
    now = _round_key(state.get("round", "0-0"))
    owned = _owned(state)
    board_units = state.get("board", [])
    board = len(board_units)
    board_names = {unit["name"] for unit in board_units}
    bench = state.get("bench", [])
    bench_full = state.get("bench_free", bench.count(None) if bench else 1) == 0
    units_at = {f"bench {slot}": unit for slot, unit in enumerate(bench) if unit}
    units_at.update(
        (f"board ({unit['hex'][0]},{unit['hex'][1]})", unit)
        for unit in board_units
        if unit.get("hex")
    )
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
    behind_level = bool(level_note and level_note.startswith("needed"))
    useful_buys = 0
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
            cost = int(match[1]) if (match := _COST.search(label)) else 2
            if mode == "rolldown":
                parts.append(f"plan says roll down to {floor}g")
            if plan and floor is None:
                parts.append("plan says save gold: no rolling yet")
            elif floor is not None:
                if gold - cost < floor:
                    parts.append(f"breaks the plan's {floor}g roll floor")
                else:
                    priority = 7
            elif gold - cost >= INTEREST_CAP_GOLD:
                priority = 7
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
            elif bench_full and " from bench " in label and not assignments.get(name):
                parts.append("bench full, not a target: safe to sell")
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
        elif label.partition(" — ")[0].casefold() == "auto_place":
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
            parts, useful = _equip_notes(
                item,
                name.rstrip("*"),
                units_at.get(location, {}),
                assignments,
                carry,
                state.get("item_bag_recipes", {}).get(item, {}),
                {unit["name"] for unit in board_units if unit.get("hex")},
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
    if behind_level:
        todo.append("behind the level plan")
    end_notes = ["still to do: " + ", ".join(todo)] if todo else []
    if gold > INTEREST_CAP_GOLD:
        end_notes.append(f"ending now wastes {gold - INTEREST_CAP_GOLD}g above the cap")
    if mode in ("spend_excess", "rolldown") and floor is not None and gold > floor:
        end_notes.append(f"plan says spend: {gold - floor} gold to spend first")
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


def _plan_schema() -> dict:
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
        choices = {c.index: c for c in offer.choices}
        schema = {
            "type": "object",
            "properties": {"index": {"type": "integer", "enum": sorted(choices)}},
            "required": ["index"],
            "additionalProperties": False,
        }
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
                        "text": f"Pick one {offer.kind} choice:\n{listing}",
                    },
                ],
            }
        ]
        try:
            reply = self.client.call(
                self.instructions, messages, schema, "pick", self.context(state)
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
class LlmExecutor(_Agent):
    """Sol as executor (arm B): a short batch of actions per call (D-30)."""

    task: str = ""
    cheat_sheet: str = ""
    settings: AgentSettings = field(default_factory=AgentSettings)
    ledger: Ledger | None = None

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
class DecisionExecutor(_Agent):
    """Jev as executor: one typed choice per step, plus a noul per replan_if (D-28)."""

    instructions: str = ""
    rules: dict | None = None
    ledger: Ledger | None = None
    settings: AgentSettings = field(default_factory=AgentSettings)
    _round_started: dict = field(default_factory=dict, init=False, repr=False)

    def payload(self, state: GameState) -> dict:
        plan = current_plan(self.ledger)
        return {
            "state": _scouting_state(state, plan, detailed=False),
            "plan": asdict(plan) if plan else None,
            "rules": self.rules or {},
        }

    def step(
        self, state: GameState, legal: list[LegalAction], ledger_text: str
    ) -> StepDecision:
        decision = self._step(state, legal)
        if decision.actions == [end_planning(legal)] and self.settings.min_round_s > 0:
            return self._hold(state, decision)
        return decision

    def _hold(self, state: GameState, decision: StepDecision) -> StepDecision:
        """Keep the round open until min_round_s has passed (D-51).

        Returns an empty decision when a new plan arrives, so the runner asks
        again with fresh state; otherwise END_PLANNING once the time is up.
        """
        started = self._round_started[state["round"]]
        until = started + self.settings.min_round_s
        if state.get("seconds_left") is not None:
            until = min(until, time.monotonic() + state["seconds_left"] - 1.0)
        versions = len(self.ledger.plans) if self.ledger is not None else 0
        while time.monotonic() < until:
            if self.ledger is not None and len(self.ledger.plans) != versions:
                return StepDecision([], decision.replan)
            time.sleep(0.1)
        return decision

    def _step(self, state: GameState, legal: list[LegalAction]) -> StepDecision:
        if state["round"] not in self._round_started:
            self._round_started[state["round"]] = time.monotonic()
            self.emit(state, "board", board_snapshot(state, "start"))
        plan = current_plan(self.ledger)
        conditions = list(plan.replan_if) if plan else []
        notes = annotations(legal, state, plan)
        recommended = next(
            (label for i, label in legal if notes.get(i, "").endswith("recommended")),
            None,
        )
        options = legal
        questions = {}
        if len(legal) > MAX_CHOICES:
            # Two stages: a category first, then an action within it (D-29).
            present = {category(label) for _, label in legal}
            reply = self._decide(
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
                    }
                },
            )
            if reply is None:
                return StepDecision([end_planning(legal)])
            chosen = str(reply.answers["category"].value)
            options = [(i, label) for i, label in legal if category(label) == chosen]
            if not options:
                self.fallback(state, f"step: unknown action category {chosen!r}")
                return StepDecision([end_planning(legal)])
        if len(options) > MAX_CHOICES:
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
        questions["action"] = {
            "type": "choice",
            "instructions": self.instructions
            + "\n\nChoose the next action. Notes in parentheses come from the plan "
            "and the state.",
            "criteria": {
                str(index): label + (f" ({notes[index]})" if notes.get(index) else "")
                for index, label in options
            },
        }
        for i, condition in enumerate(conditions):
            questions[f"replan_{i}"] = {
                "type": "noul",
                "instructions": f"Does this hold in the current state? {condition}",
            }
        reply = self._decide(state, questions)
        if reply is None:
            return StepDecision([end_planning(legal)])

        answer = reply.answers["action"]
        allowed = {str(index) for index, _ in options}
        if str(answer.value) not in allowed:  # can't happen, but checked (D-28)
            self.fallback(state, f"step: key {answer.value!r} is not legal")
            return StepDecision([end_planning(legal)])
        replan = None
        probabilities = {}
        for i, condition in enumerate(conditions):
            p = float(reply.answers[f"replan_{i}"].value)
            probabilities[condition] = p
            if replan is None and p >= self.settings.replan_threshold:
                replan = condition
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
            planner_client, "planner", tracer, planner_task, sol_sheet, ledger
        )
    else:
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

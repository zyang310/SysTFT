"""Agent role interfaces and deterministic implementations for tests."""

import json
import re
import time
import tomllib
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

from pydantic import TypeAdapter, ValidationError

from systft import models
from systft.env.base import GameState, LegalAction, Offer
from systft.ledger import Ledger, Plan
from systft.tracing import TraceEvent


@dataclass(frozen=True)
class StepDecision:
    actions: list[int]
    replan: str | None = None


class PlanUnavailable(ValueError):
    """The planner exhausted its retry, so the ledger keeps its current plan."""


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
# Both backends share the validation retry and fallback tracing below.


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


@dataclass(frozen=True)
class AgentSettings:
    """The shared [agents] table, identical in every arm (D-08)."""

    replan_threshold: float = 0.8
    unit_threshold: float = 0.5
    max_units: int = 8
    max_items: int = 4
    max_batch: int = 5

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


def render_legal(legal: list[LegalAction]) -> str:
    lines = []
    moves: dict[str, list[str]] = {}
    for index, label in legal:
        subject, separator, target = label.partition(" to ")
        if len(legal) > 150 and separator and subject.startswith("Move "):
            moves.setdefault(subject, []).append(f"{index}: {target}")
        else:
            lines.append(f"{index}: {label}")
    lines.extend(f"{move} to {'; '.join(targets)}" for move, targets in moves.items())
    return "\n".join(lines)


def category(label: str) -> str:
    text = label.casefold()
    if text.replace("_", " ") == END_PLANNING_LABEL:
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
        if label.replace("_", " ").casefold() == END_PLANNING_LABEL:
            return index
    return legal[0][0]


def current_plan(ledger: Ledger | None) -> Plan | None:
    plans = ledger.plans if ledger is not None else []
    return plans[-1] if plans else None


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

    def retry_parse[T](self, state: GameState, attempt: Callable[[str | None], T]) -> T:
        try:
            return attempt(None)
        except ValueError as error:
            self.emit(
                state,
                "model_call",
                {
                    "role": self.role,
                    "outcome": "validation_retry",
                    "reason": str(error),
                },
            )
            return attempt(str(error))

    def ask_json[T](
        self,
        state: GameState,
        instructions: str,
        messages: list[dict],
        schema: dict,
        name: str,
        parse: Callable[[dict | None], T],
    ) -> T:
        reply = None

        def attempt(error: str | None) -> T:
            nonlocal reply
            if error is not None:
                assert reply is not None
                messages.extend(
                    [
                        reply.message,
                        {
                            "role": "user",
                            "content": f"Invalid: {error}. Correct the reply.",
                        },
                    ]
                )
            reply = self.client.call(
                instructions, messages, schema, name, self.context(state)
            )
            return parse(reply.data)

        return self.retry_parse(state, attempt)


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
        try:
            return self.ask_json(
                state,
                self.instructions,
                messages,
                _plan_schema(),
                "plan",
                lambda data: plan_from_reply(data, state["round"]),
            )
        except (ValueError, models.ModelError) as error:
            self.fallback(state, f"plan: {error}")
            raise PlanUnavailable(str(error)) from error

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
        messages = [
            {
                "role": "user",
                "content": [
                    *models.ledger_blocks(ledger_text),
                    {"type": "text", "text": "# Game state\n\n" + render_state(state)},
                    {
                        "type": "text",
                        "text": f"Pick one {offer.kind} choice:\n{listing}",
                    },
                ],
            }
        ]

        def parse(data: dict | None) -> int:
            index = (data or {}).get("index")
            if type(index) is not int or index not in choices:
                raise ValueError(f"{index!r} is not an offered index")
            return index

        try:
            return self.ask_json(
                state, self.instructions, messages, schema, "pick", parse
            )
        except (ValueError, models.ModelError) as error:
            self.fallback(state, f"pick: {error}")
            return offer.choices[0].index


@dataclass
class LlmExecutor(_Agent):
    """Sol as executor (arm B): a short batch of actions per call (D-30)."""

    task: str = ""
    cheat_sheet: str = ""
    settings: AgentSettings = field(default_factory=AgentSettings)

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
        messages = [
            {
                "role": "user",
                "content": [
                    *models.ledger_blocks(ledger_text),
                    {"type": "text", "text": "# Game state\n\n" + render_state(state)},
                    {
                        "type": "text",
                        "text": "# Legal actions\n\n" + render_legal(legal),
                    },
                ],
            }
        ]
        allowed = {index for index, _ in legal}

        def parse(data: dict | None) -> StepDecision:
            data = data or {}
            actions = data.get("actions")
            if not isinstance(actions, list) or not actions:
                raise ValueError("the reply has no actions list")
            for action in actions:
                if type(action) is not int or action not in allowed:
                    raise ValueError(f"{action!r} is not a legal index")
            replan = data.get("replan")
            if replan is not None and not isinstance(replan, str):
                raise ValueError("replan must be text or null")
            reason = (replan or "").strip() or None
            return StepDecision(actions[: self.settings.max_batch], reason)

        try:
            return self.ask_json(
                state, self.instructions, messages, self.schema(), "step", parse
            )
        except (ValueError, models.ModelError) as error:
            self.fallback(state, f"step: {error}")
            return StepDecision([end_planning(legal)])

    def round_line(self, state: GameState) -> str:
        return round_line(state)


# --- decision backend ------------------------------------------------------


@dataclass
class DecisionExecutor(_Agent):
    """Jev as executor: one typed choice per step, plus a noul per replan_if (D-28)."""

    instructions: str = ""
    rules: dict | None = None
    ledger: Ledger | None = None
    settings: AgentSettings = field(default_factory=AgentSettings)

    def payload(self, state: GameState) -> dict:
        plan = current_plan(self.ledger)
        return {
            "state": state,
            "plan": asdict(plan) if plan else None,
            "rules": self.rules or {},
        }

    def step(
        self, state: GameState, legal: list[LegalAction], ledger_text: str
    ) -> StepDecision:
        payload = self.payload(state)
        conditions = (payload["plan"] or {}).get("replan_if", [])
        try:
            options = self._action_options(state, payload, legal)
            questions = {
                "action": {
                    "type": "choice",
                    "instructions": self.instructions + "\n\nChoose the next action.",
                    "criteria": {str(index): label for index, label in options},
                },
                **{
                    f"replan_{i}": {
                        "type": "noul",
                        "instructions": f"Does this hold in the current state? {condition}",
                    }
                    for i, condition in enumerate(conditions)
                },
            }
            reply = self._ask_choice(state, payload, questions, "action")
        except (ValueError, models.ModelError) as error:
            self.fallback(state, f"step: {error}")
            return StepDecision([end_planning(legal)])

        answer = reply.answers["action"]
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

    def _action_options(
        self, state: GameState, payload: dict, legal: list[LegalAction]
    ) -> list[LegalAction]:
        if len(legal) <= MAX_CHOICES:
            return legal

        # Split a large category into pages so every action remains reachable
        # in two calls, even if one category alone exceeds the option limit.
        grouped: dict[str, list[LegalAction]] = {}
        for index, label in legal:
            grouped.setdefault(category(label), []).append((index, label))
        groups, criteria = {}, {}
        for name, description in CATEGORIES.items():
            actions = grouped.get(name, [])
            for start in range(0, len(actions), MAX_CHOICES):
                key = name if start == 0 else f"{name}_{start // MAX_CHOICES + 1}"
                groups[key] = actions[start : start + MAX_CHOICES]
                criteria[key] = description
                if len(actions) > MAX_CHOICES:
                    first, last = groups[key][0][0], groups[key][-1][0]
                    criteria[key] += f" (indices {first} through {last})"
        question = {
            "category": {
                "type": "choice",
                "instructions": self.instructions
                + "\n\nChoose the kind of action to take next.",
                "criteria": criteria,
            }
        }
        reply = self._ask_choice(state, payload, question, "category")
        return groups[str(reply.answers["category"].value)]

    def _ask_choice(
        self, state: GameState, payload: dict, questions: dict, key: str
    ) -> models.DecisionReply:
        def attempt(error: str | None) -> models.DecisionReply:
            reply = self.client.decide(
                {**payload, "validation_error": error} if error else payload,
                questions,
                self.context(state),
            )
            answer = reply.answers.get(key)
            if (
                answer is None
                or answer.type != "choice"
                or str(answer.value) not in questions[key]["criteria"]
            ):
                raise ValueError(
                    f"{key}: key {None if answer is None else answer.value!r} is not legal"
                )
            return reply

        return self.retry_parse(state, attempt)

    def round_line(self, state: GameState) -> str:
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
        try:
            reply = self.client.decide(payload, self.questions(), self.context(state))
        except models.ModelError as error:
            self.fallback(state, f"plan: {error}")
            raise PlanUnavailable(str(error)) from error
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
    sol_sheet = (prompts_dir / "cheat_sheet.md").read_text(encoding="utf-8")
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
    planner_task = _read(planner_table.get("prompt") or prompts_dir / "sol.md")
    executor_task = _read(executor_table.get("prompt") or prompts_dir / "jev.md")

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
            sol_sheet.partition("\n## Augments by tier\n")[0],
            settings,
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

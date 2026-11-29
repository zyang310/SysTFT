"""Blinded round-by-round text replays of finished games, for human ratings.

One game folder (``trace.jsonl``, ``result.json``, ``ledger.md``) becomes one
plain-text replay: each round's start board and shop, the planner's picks and
plans, the executor's actions, and the board that fought.

**Blinding is by whitelist.** The replay is built only from the fields named
here: game state from board snapshots (D-52), action labels, plan contents,
the round log and the final placement. Model calls (models, tokens, cost,
latency, provider fields), clocks and seconds left, confidences and
probabilities, trigger and timeout events, and every ``result.json`` field
except ``placement`` and ``rounds_played`` are never read into the output.
Free text the models wrote (plan notes and reasons) then has model names,
provider names, run ids and hashes from the game's own result replaced by
``[redacted]``, and the finished text is checked for them again.

**What blinding can't hide.** Which sections a game records depends on its
agents: Jev as executor (arms A and C) and the scripted seat (arm S, since
``run_scripted`` records boards and labels) record action labels and start
boards, while Sol as executor (arm B) records neither, and only agent arms
have a planner's plans. ``export`` refuses a batch whose games record
different sections, because that alone would reveal the arm, unless
``allow_uneven`` is set; ``include_plans=False`` drops plans from every game,
so arm S can be blinded next to an agent arm. Augment and carousel picks are
shown the same way whether a planner or the seat's own action made them.
Playing style can still differ by arm; that is what the ratings measure.

**IDs and the key.** ``assign_ids`` gives each folder a random 8-hex ID from
a seeded RNG, in shuffled order, so the same folders and seed always give the
same IDs. The key (ID to folder, arm and seed) goes in its own file, kept
away from raters. ``export`` with the same key writes byte-identical replays.
"""

import json
import random
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

TRACE_FILE = "trace.jsonl"
RESULT_FILE = "result.json"
LEDGER_FILE = "ledger.md"
REDACTED = "[redacted]"

# Names that identify a model, provider or role-to-model mapping. Plan text
# is model-written, so it may name itself or its partner.
_IDENTIFYING_WORDS = re.compile(
    r"\b(?:Sol|Jev|GPT|OpenAI|Typesafe|Anthropic|Claude)\b"
    r"|\bgpt-[\w.-]+|\bjev-[\w.-]+|\b[0-9a-f]{40,64}\b",
    re.IGNORECASE,
)
# result.json fields whose values must never appear in a replay.
_RESULT_SECRETS = (
    "game_id",
    "arm",
    "git_sha",
    "prompts_sha",
    "config_sha",
    "planner_model",
    "executor_model",
    "clock",
    "started_at",
    "ended_at",
)
SECTIONS = ("start_boards", "end_boards", "action_labels", "plans", "picks")
# A scripted seat picks with an action; an agent arm's planner with a pick event.
_PICK_ACTION = re.compile(r"^Pick (augment|carousel) ")


@dataclass
class _Round:
    start: dict | None = None
    end: dict | None = None
    picks: list[str] = field(default_factory=list)
    plans: list[dict] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    log_line: str | None = None


@dataclass(frozen=True)
class Replay:
    text: str
    sections: frozenset[str]  # which of SECTIONS the game recorded


def secrets_of(folder: str | Path) -> list[str]:
    """Strings from a game's result.json that must not survive blinding."""
    result = _read_json(Path(folder) / RESULT_FILE)
    values = [str(result.get(key) or "") for key in _RESULT_SECRETS]
    # A one-letter arm is only identifying in context, such as "arm a".
    arm = str(result.get("arm") or "")
    values = [v for v in values if v and v != arm]
    if arm:
        values += [f"arm {arm}", f"arm_{arm}", f"arm-{arm}"]
    return sorted(set(values), key=len, reverse=True)


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    for secret in secrets:
        text = re.sub(re.escape(secret), REDACTED, text, flags=re.IGNORECASE)
    return _IDENTIFYING_WORDS.sub(REDACTED, text)


def leaks(text: str, secrets: Iterable[str] = ()) -> list[str]:
    """Identifying strings still present in ``text``."""
    found = [s for s in secrets if s.casefold() in text.casefold()]
    found += [m.group(0) for m in _IDENTIFYING_WORDS.finditer(text)]
    return found


def render_game(
    folder: str | Path, replay_id: str, *, include_plans: bool = True
) -> Replay:
    """The blinded replay text for one game folder."""
    folder = Path(folder)
    secrets = secrets_of(folder)
    result = _read_json(folder / RESULT_FILE)
    rounds, sections = _rounds(folder, secrets, include_plans=include_plans)

    lines = [f"Replay {replay_id}", ""]
    placement = result.get("placement")
    lines.append(
        "Final placement: "
        + (f"{placement} of 8" if placement else "not reached")
        # Counted from the replay: result.json's rounds_played counts match
        # rounds for arm S but planning phases for agent arms.
        + f" · Rounds played: {len(rounds)}"
    )
    for round_id in sorted(rounds, key=_round_key):
        lines += ["", f"== Round {round_id} ==", *_render_round(rounds[round_id])]
    text = "\n".join(lines) + "\n"
    if found := leaks(text, secrets):
        raise ValueError(f"{folder}: identifying text survived blinding: {found}")
    return Replay(text, frozenset(sections))


def assign_ids(folders: Iterable[str | Path], seed: int) -> dict[str, str]:
    """A random 8-hex ID per folder, deterministic for the folders and seed."""
    paths = sorted({str(Path(f)) for f in folders})
    rng = random.Random(seed)
    rng.shuffle(paths)
    ids: dict[str, str] = {}
    for path in paths:
        while (replay_id := f"{rng.getrandbits(32):08x}") in ids:
            pass
        ids[replay_id] = path
    return dict(sorted(ids.items()))


def write_key(key: Mapping[str, str], path: str | Path) -> None:
    """ID → folder, plus each game's arm and seed, for unblinding later."""
    rows = {}
    for replay_id, folder in sorted(key.items()):
        result = _read_json(Path(folder) / RESULT_FILE)
        rows[replay_id] = {
            "folder": folder,
            "arm": result.get("arm"),
            "seed": result.get("seed"),
        }
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")


def read_key(path: str | Path) -> dict[str, str]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {replay_id: row["folder"] for replay_id, row in data.items()}


def export(
    key: Mapping[str, str],
    out_dir: str | Path,
    *,
    allow_uneven: bool = False,
    include_plans: bool = True,
) -> list[Path]:
    """Write ``<out_dir>/<id>.txt`` for every ID in ``key``.

    Raises if the games record different sections (which would reveal the
    arm), unless ``allow_uneven``. Nothing is written if a check fails.
    """
    replays = {
        rid: render_game(folder, rid, include_plans=include_plans)
        for rid, folder in sorted(key.items())
    }
    kinds = {replay.sections for replay in replays.values()}
    if len(kinds) > 1 and not allow_uneven:
        detail = "; ".join(
            f"{rid}: {', '.join(sorted(r.sections)) or 'none'}"
            for rid, r in replays.items()
        )
        raise ValueError(
            "these games record different sections, which would reveal the arm "
            f"({detail}); pass allow_uneven to export anyway"
        )
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for replay_id, replay in replays.items():
        path = out / f"{replay_id}.txt"
        path.write_text(replay.text, encoding="utf-8")
        paths.append(path)
    return paths


# -- reading a game ---------------------------------------------------------


def _rounds(
    folder: Path, secrets: list[str], *, include_plans: bool = True
) -> tuple[dict[str, _Round], set[str]]:
    rounds: dict[str, _Round] = {}
    sections: set[str] = set()
    pending: tuple[int, str] | None = None  # the decision awaiting its action

    def at(round_id: str) -> _Round:
        return rounds.setdefault(round_id, _Round())

    for event in _events(folder / TRACE_FILE):
        kind, payload, round_id = event["kind"], event["payload"], event["round"]
        if kind == "board":
            phase = payload.get("phase")
            if phase in ("start", "end"):
                setattr(at(round_id), phase, payload)
                sections.add(f"{phase}_boards")
        elif kind == "decision":
            pending = (payload.get("action"), str(payload.get("label", "")))
        elif kind == "action" and event.get("agent") == "executor":
            indices = payload.get("indices") or []
            applied = payload.get("status", "applied") == "applied"
            if not indices:
                pending = None
                continue
            if pending is not None and indices == [pending[0]]:
                label = pending[1]
                sections.add("action_labels")
            else:
                label = "an action with no label recorded"
            if applied and (pick := _PICK_ACTION.match(label)):
                at(round_id).picks.append(_pick_line(pick.group(1)))
                sections.add("picks")
                pending = None
                continue
            at(round_id).actions.append(
                redact(label, secrets) + ("" if applied else " (not applied)")
            )
            pending = None
        elif kind == "pick":
            what = payload.get("offer_kind") or payload.get("kind") or "offer"
            at(round_id).picks.append(_pick_line(what))
            sections.add("picks")
        elif include_plans and kind == "plan" and payload.get("status") == "written":
            shown = payload.get("recorded_round") or round_id
            at(shown).plans.append(_plan_view(payload, secrets))
            sections.add("plans")
    for round_id, line in _round_log(folder / LEDGER_FILE).items():
        at(round_id).log_line = redact(line, secrets)
    return rounds, sections


def _pick_line(kind: str) -> str:
    return f"The {kind} pick was made"


def _plan_view(payload: dict, secrets: list[str]) -> dict:
    plan = payload.get("plan") or {}
    return {
        "version": plan.get("version", payload.get("version")),
        "based_on": plan.get("based_on_round", payload.get("based_on_round")),
        "level_targets": plan.get("level_targets") or {},
        "roll_floors": plan.get("roll_floors") or {},
        "target_units": plan.get("target_units") or [],
        "carry": plan.get("carry"),
        "item_priorities": plan.get("item_priorities") or [],
        "replan_if": [redact(c, secrets) for c in plan.get("replan_if") or []],
        "notes": redact(plan.get("notes") or "", secrets),
        "reason": redact(payload.get("reason") or "", secrets),
    }


def _round_log(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8")
    section = text.partition("## Round log")[2].partition("\n## ")[0]
    lines = {}
    for line in section.splitlines():
        match = re.match(r"- (\d+-\d+) · (.*)", line.strip())
        if match:
            lines[match.group(1)] = match.group(2)
    return lines


def _events(path: Path) -> Iterable[dict]:
    if not path.is_file():
        return
    with path.open(encoding="utf-8") as trace:
        for line in trace:
            if line.strip():
                yield json.loads(line)


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _round_key(round_id: str) -> tuple[int, int]:
    stage, _, round_ = round_id.partition("-")
    return int(stage), int(round_)


# -- writing a round ----------------------------------------------------------


def _render_round(round_: _Round) -> list[str]:
    lines = []
    if round_.start:
        lines += ["Start of planning:", *_render_board(round_.start, shop=True)]
    for pick in round_.picks:
        lines.append(pick + ".")
    for plan in round_.plans:
        lines += _render_plan(plan)
    if round_.actions:
        lines.append("Executor actions:")
        lines += [f"  {i}. {label}" for i, label in enumerate(round_.actions, 1)]
    if round_.end:
        lines += ["After the fight:", *_render_board(round_.end, shop=False)]
    elif round_.log_line:
        lines.append(f"After the fight: {round_.log_line}")
    return lines or ["(nothing recorded)"]


def _render_board(snapshot: dict, *, shop: bool) -> list[str]:
    def unit(u: dict) -> str:
        items = f" [{', '.join(u['items'])}]" if u.get("items") else ""
        return f"{u.get('name')} {u.get('star') or 1}★{items}"

    streak = snapshot.get("streak") or 0
    streak_text = (
        f"win streak {streak}"
        if streak > 0
        else f"loss streak {-streak}"
        if streak
        else "no streak"
    )
    xp = snapshot.get("xp_to_next_level")
    lines = [
        f"  HP {snapshot.get('hp')} · Gold {snapshot.get('gold')} · Level "
        f"{snapshot.get('level')}"
        + (f" ({xp} XP to next)" if xp is not None else "")
        + f" · {streak_text}",
        "  Board: "
        + (", ".join(unit(u) for u in snapshot.get("board") or []) or "empty"),
        "  Bench: "
        + (", ".join(unit(u) for u in snapshot.get("bench") or []) or "empty"),
    ]
    if shop:
        slots = [s or "sold" for s in snapshot.get("shop") or []]
        lines.append("  Shop: " + (", ".join(slots) or "empty"))
    lines.append("  Items: " + (", ".join(snapshot.get("item_bag") or []) or "none"))
    lines.append("  Traits: " + (", ".join(snapshot.get("traits") or []) or "none"))
    others = snapshot.get("opponents") or []
    if others:
        lines.append(
            "  Lobby: "
            + ", ".join(
                f"seat {o.get('seat')} HP {o.get('hp')} L{o.get('level')}"
                for o in others
            )
        )
    return lines


def _render_plan(plan: dict) -> list[str]:
    def pairs(values: dict, unit: str = "") -> str:
        return ", ".join(f"{k} → {v}{unit}" for k, v in values.items()) or "none"

    lines = [
        f"Planner's plan (version {plan['version']}, based on {plan['based_on']}):",
        f"  Level targets: {pairs(plan['level_targets'])}",
        f"  Roll floors: {pairs(plan['roll_floors'], 'g')}",
        f"  Target units: {', '.join(plan['target_units']) or 'none'}",
        f"  Carry: {plan['carry'] or 'none'}",
        f"  Item priorities: {', '.join(plan['item_priorities']) or 'none'}",
        f"  Replan if: {' / '.join(plan['replan_if']) or 'none'}",
    ]
    if plan["notes"]:
        lines.append(f"  Notes: {plan['notes']}")
    if plan["reason"] and plan["reason"] != plan["notes"]:
        lines.append(f"  Reason: {plan['reason']}")
    return lines

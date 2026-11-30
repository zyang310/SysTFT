"""Trace events and the writer for one game's trace and result.

``TraceEvent.kind`` is one of the values below, and the detail goes in
``payload`` (D-03). The type can't enforce this, so writers follow this list.
``agent`` is "planner", "executor", or None (D-24).

model_call  one per API attempt
    model, role
    tokens_in (excluding cache), tokens_out,
    tokens_cache_read, tokens_cache_write
    latency_s
    schema_name, for requests with a structured response schema
    tokens_reasoning (already inside tokens_out) and usd_reported, optional
    outcome: "ok", "retry" (failed, will try again), "timeout",
        "rate_limited" or "error" (failed, gave up), or "fallback"
        (a marker that a reply was given up on; not an API attempt)
    reason, on "retry" only: "rate_limited", "overloaded" or "server"
action      one per executor step (one env.act batch); picks are "pick"
    D-24 form: indices, applied, dropped, status "applied", "denied" or "late".
    runner.py form (D-40): actions plus the ActResult fields (applied,
    dropped, illegal, late, ...), or status "timeout", "error" or "empty".
plan        D-24: version, based_on_round, late. runner.py adds status
    "written", or "abandoned"/"error" with no version.
pick        D-24: offer_kind, choice, defaulted. runner.py: kind, index,
    defaulted, reason, or status "error" with no defaulted.
trigger     reason, skipped (runner.py gives reasons, replan and carry_replan)
timeout     closed_by_harness (D-24) or source (runner.py)
decision    DecisionExecutor, after each answered step (D-42): action, label,
    confidence, top3 probabilities, replan_probabilities. Not counted.
board       the seat's board, bench, shop, gold, traits and opponents' HP
    (D-52); phase "start", "step" (D-61) or "end". Not counted.
offer       the planner, before each pick (D-62): kind and choices (index,
    name, description), to name the "pick" event's choice. Not counted.
hold        runner.py, when END_PLANNING waited for a plan (D-72): seconds,
    plan_arrived.

result.json has every key in RESULT_FIELDS (D-04, D-25).
"""

import hashlib
import json
import os
import subprocess
import threading
import tomllib
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from systft.cheat_sheet import section_selection, select_sections

TRACE_FILE = "trace.jsonl"
RESULT_FILE = "result.json"
REPO_ROOT = Path(__file__).resolve().parents[1]
PRICING_FILE = REPO_ROOT / "configs" / "pricing.toml"
RESULT_FIELDS = (
    "game_id",
    "arm",
    "seed",
    "status",
    "error",
    "placement",
    "rounds_played",
    "git_sha",
    "prompts_sha",
    "cheat_sheet_sections",
    "planner_cheat_sheet_sha",
    "config_sha",
    "planner_model",
    "executor_model",
    "clock",
    "started_at",
    "ended_at",
    "summary",
)
# runner.py sends no status on an applied batch (D-40).
_ACTION_STATUSES = ("applied", "denied", "late", "timeout", "error", "empty")
TOKEN_FIELDS = (
    "tokens_in",
    "tokens_out",
    "tokens_cache_read",
    "tokens_cache_write",
)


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


class Tracer:
    """Writes one game's trace.jsonl and result.json into run_dir (D-23).

    Use it as a context manager: a result is then always written, and it is
    ``failed`` if an exception leaves the block. ``meta`` holds the result
    fields known before the game starts. emit() is safe to call from threads.
    """

    def __init__(
        self, run_dir: str | Path, game_id: str, meta: dict | None = None
    ) -> None:
        self.run_dir = Path(run_dir)
        self.game_id = game_id
        self._meta = dict(meta or {})
        self._result: dict | None = None
        self._started_at = _now()
        self._lock = threading.Lock()
        self.run_dir.mkdir(parents=True, exist_ok=True)
        _set_aside(self.run_dir)
        self._file = (self.run_dir / TRACE_FILE).open("x", encoding="utf-8")

    def emit(self, event: TraceEvent) -> None:
        """Append one event as a JSON line and flush it (D-05)."""
        line = json.dumps(asdict(event), allow_nan=False) + "\n"
        with self._lock:
            if self._file.closed:
                raise RuntimeError(f"tracer for {self.game_id} is closed")
            self._file.write(line)
            self._file.flush()

    def write_result(self, result: dict) -> None:
        """Write result.json, replacing any result written earlier in this run.

        ``result`` needs a ``status`` of "ok" or "failed". The caller also gives
        ``placement`` and ``rounds_played``; the rest comes from ``meta`` and here.
        """
        if result.get("status") not in ("ok", "failed"):
            raise ValueError(f"status must be ok or failed: {result.get('status')!r}")
        full = {
            **dict.fromkeys(RESULT_FIELDS),
            **self._meta,
            **result,
            "game_id": self.game_id,
            "started_at": self._started_at,
            "ended_at": _now(),
        }
        with self._lock:
            try:
                full["summary"] = summarize(self.run_dir / TRACE_FILE)
            except Exception as exc:  # a bad event must not lose the result (D-26)
                full["summary"] = {"error": f"{type(exc).__name__}: {exc}"}
            text = json.dumps(full, indent=2, allow_nan=False) + "\n"
            tmp = self.run_dir / (RESULT_FILE + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, self.run_dir / RESULT_FILE)
            self._result = full

    def close(self) -> None:
        with self._lock:
            self._file.close()

    def __enter__(self) -> "Tracer":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        # Returns None, so the exception keeps propagating.
        try:
            if exc is not None:
                error = f"{type(exc).__name__}: {exc}"
                self.write_result(
                    {**(self._result or {}), "status": "failed", "error": error}
                )
            elif self._result is None:
                self.write_result({"status": "failed", "error": "no result written"})
        finally:
            self.close()


def call_cost(payload: dict, prices: dict) -> float | None:
    """USD for one model_call payload, or None if its model has no price (D-39)."""
    if payload.get("usd_reported") is not None:
        return payload["usd_reported"]
    sent, out, read, write = (payload[field] for field in TOKEN_FIELDS)
    if not (sent or out or read or write):
        return 0.0
    price = prices.get(payload["model"])
    if price is None:
        return None
    input_factor = output_factor = 1.0
    if sent + read + write > price.get("long_context_tokens", float("inf")):
        input_factor = price["long_context_input_factor"]
        output_factor = price["long_context_output_factor"]
    inputs = (
        sent * price["input"]
        + read * price["cache_read"]
        + write * price["cache_write"]
    )
    return (inputs * input_factor + out * price["output"] * output_factor) / 1e6


def summarize(trace_path: str | Path, pricing_path: Path = PRICING_FILE) -> dict:
    """Count one game's trace. D-24 and D-39 define what each count includes."""
    prices = tomllib.loads(pricing_path.read_text(encoding="utf-8"))["models"]
    costs: dict[str, float | None] = {}
    tokens: dict[str, Counter] = {}
    model_calls: Counter = Counter()
    steps: Counter = Counter()
    cutoff_rounds: set[str] = set()
    plan_versions: set[int] = set()
    counts: Counter = Counter()
    hold_seconds = 0.0

    with Path(trace_path).open(encoding="utf-8") as trace:
        for line in trace:
            event = json.loads(line)
            kind, payload, round_ = event["kind"], event["payload"], event["round"]
            if kind == "model_call":
                if payload["outcome"] == "fallback":
                    counts["fallbacks"] += 1
                    continue
                role = payload["role"]
                model_calls[role] += 1
                counts["retries"] += payload["outcome"] == "retry"
                by_role = tokens.setdefault(role, Counter())
                for field in TOKEN_FIELDS:
                    by_role[field] += payload[field]
                by_role["tokens_reasoning"] += payload.get("tokens_reasoning", 0)
                cost, total = call_cost(payload, prices), costs.get(role, 0.0)
                costs[role] = None if cost is None or total is None else total + cost
            elif kind == "action":
                steps[round_] += 1
                status = payload.get("status")
                if status is None and "applied" in payload:
                    status = "applied"
                if status not in _ACTION_STATUSES:
                    raise ValueError(f"unknown action status: {status!r}")
                counts["denied_actions"] += status == "denied"
                counts["executor_timeouts"] += status == "timeout"
                counts["executor_errors"] += status == "error"
                if status == "late" or payload.get("late"):
                    cutoff_rounds.add(round_)
            elif kind == "timeout":
                cutoff_rounds.add(round_)
            elif kind == "pick":
                if payload.get("status") == "error":
                    counts["pick_errors"] += 1
                else:
                    counts["picks_defaulted"] += bool(payload["defaulted"])
            elif kind == "plan":
                status = payload.get("status", "written")
                if status == "written":
                    plan_versions.add(payload["version"])
                    counts["late_plans"] += bool(payload["late"])
                elif status in ("abandoned", "error"):
                    counts[f"plans_{status}"] += 1
                else:
                    raise ValueError(f"unknown plan status: {status!r}")
            elif kind in ("decision", "board", "offer"):
                pass  # executor and planner records (D-42, D-52, D-62); not counted
            elif kind == "trigger":
                counts["planner_calls_skipped"] += bool(payload["skipped"])
            elif kind == "hold":
                counts["plan_holds"] += 1
                counts["plan_holds_answered"] += bool(payload["plan_arrived"])
                hold_seconds += payload["seconds"]
            else:
                raise ValueError(f"unknown trace event kind: {kind!r}")

    return {
        "tokens": {role: dict(by_role) for role, by_role in tokens.items()},
        "cost_usd": {
            role: None if cost is None else round(cost, 8)
            for role, cost in costs.items()
        },
        "model_calls": dict(model_calls),
        "retries": counts["retries"],
        "fallbacks": counts["fallbacks"],
        "steps_per_round": dict(steps),
        "timer_cutoffs": len(cutoff_rounds),
        "picks_defaulted": counts["picks_defaulted"],
        "denied_actions": counts["denied_actions"],
        "plan_versions": len(plan_versions),
        "late_plans": counts["late_plans"],
        "planner_calls_skipped": counts["planner_calls_skipped"],
        "executor_timeouts": counts["executor_timeouts"],
        "executor_errors": counts["executor_errors"],
        "pick_errors": counts["pick_errors"],
        "plans_abandoned": counts["plans_abandoned"],
        "plans_error": counts["plans_error"],
        "plan_holds": counts["plan_holds"],
        "plan_holds_answered": counts["plan_holds_answered"],
        "plan_hold_seconds": round(hold_seconds, 3),
    }


def result_meta(
    config_path: str | Path, seed: int, repo_root: Path = REPO_ROOT
) -> dict:
    """The result fields known before a game starts, for ``Tracer(meta=...)``."""
    config_bytes = Path(config_path).read_bytes()
    config = tomllib.loads(config_bytes.decode("utf-8"))
    sections = section_selection(config)
    sheet_sha = None
    if sections is not None:
        sheet = (repo_root / "prompts" / "cheat_sheet_sol.md").read_text(encoding="utf-8")
        sheet_sha = hashlib.sha256(select_sections(sheet, sections).encode()).hexdigest()
    return {
        "arm": config["arm"],
        "seed": seed,
        "git_sha": git_sha(repo_root),
        "prompts_sha": prompts_sha(repo_root / "prompts"),
        "cheat_sheet_sections": sections,
        "planner_cheat_sheet_sha": sheet_sha,
        "config_sha": hashlib.sha256(config_bytes).hexdigest(),
        "planner_model": config.get("planner", {}).get("model"),
        "executor_model": config.get("executor", {}).get("model"),
        "clock": config.get("clock", {}).get("mode"),
    }


def git_sha(repo_root: Path) -> str | None:
    """HEAD, with "-dirty" if the tree has changes; None outside a git repo."""

    def git(*args: str) -> str:
        done = subprocess.run(
            ["git", *args], cwd=repo_root, capture_output=True, text=True, check=True
        )
        return done.stdout.strip()

    try:
        head = git("rev-parse", "HEAD")
        return f"{head}-dirty" if git("status", "--porcelain") else head
    except (OSError, subprocess.CalledProcessError):
        return None


def prompts_sha(prompts_dir: Path) -> str | None:
    """One hash over every non-hidden file under prompts_dir, or None if empty."""
    files = {}
    for path in prompts_dir.rglob("*"):
        name = path.relative_to(prompts_dir)
        if path.is_file() and not any(part.startswith(".") for part in name.parts):
            files[name.as_posix()] = path
    if not files:
        return None
    digest = hashlib.sha256()
    for name in sorted(files):
        digest.update(name.encode() + b"\0")
        digest.update(hashlib.sha256(files[name].read_bytes()).digest())
    return digest.hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def _set_aside(run_dir: Path) -> None:
    """Rename an earlier run's files to the next free number."""
    old = [p for p in (run_dir / TRACE_FILE, run_dir / RESULT_FILE) if p.exists()]
    if not old:
        return
    number = 1
    while any(run_dir.glob(f"*.{number}.json*")):
        number += 1
    for path in old:
        path.rename(path.with_name(f"{path.stem}.{number}{path.suffix}"))

"""One game's timing, cost and round endings, from its folder (Phases 5 and 6).

    python scripts/inspect_game.py runs/phase5-paused/arm_a/1000 [...]

Prints, per game: minutes, cost and calls by role, latency (p50/p95) by
role, Sol's cache hit rate, steps per round, how each round ended
(END_PLANNING, the action cap, the timer, or a forced close), cutoffs,
fallbacks, and Jev's mean action confidence.
"""

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import tomllib  # noqa: E402

from systft.tracing import PRICING_FILE, call_cost  # noqa: E402


def p95(values):
    ordered = sorted(values)
    return ordered[max(0, -(-len(ordered) * 95 // 100) - 1)] if ordered else None


def inspect(folder: Path) -> dict:
    result = json.loads((folder / "result.json").read_text())
    events = [json.loads(line) for line in (folder / "trace.jsonl").open()]
    prices = tomllib.loads(PRICING_FILE.read_text(encoding="utf-8"))["models"]
    latency, cost, calls = defaultdict(list), Counter(), Counter()
    cache_read = prompt = 0
    steps, endings, confidence = Counter(), Counter(), []
    timeouts = fallbacks = 0
    for event in events:
        kind, payload, round_id = event["kind"], event["payload"], event["round"]
        if kind == "model_call":
            if payload["outcome"] == "fallback":
                fallbacks += 1
                continue
            role = payload["role"]
            calls[role] += 1
            if payload["outcome"] == "ok":
                latency[role].append(payload["latency_s"])
            cost[role] += call_cost(payload, prices) or 0.0
            if payload["model"].startswith("gpt-"):
                cache_read += payload["tokens_cache_read"]
                prompt += (
                    payload["tokens_in"]
                    + payload["tokens_cache_read"]
                    + payload["tokens_cache_write"]
                )
        elif kind == "action":
            steps[round_id] += 1
            if payload.get("phase_ended"):
                # Only END_PLANNING ends a phase on time below the cap; its
                # index isn't in the trace, so it is inferred.
                if payload.get("late"):
                    endings["timer"] += 1
                elif steps[round_id] >= 50:
                    endings["action cap"] += 1
                else:
                    endings["END_PLANNING"] += 1
        elif kind == "timeout":
            timeouts += 1
            if payload.get("source") == "deadline":
                endings["timer"] += 1
        elif kind == "decision" and payload.get("confidence") is not None:
            confidence.append(payload["confidence"])
    rounds = len({e["round"] for e in events if e["kind"] == "action"})
    forced = rounds - sum(endings.values())
    if forced > 0:
        endings["closed by the loop"] += forced
    start, end = events[0]["t_wall"], events[-1]["t_wall"]
    return {
        "game": str(folder),
        "status": result["status"],
        "placement": result.get("placement"),
        "minutes": round((end - start) / 60, 1),
        "calls": dict(calls),
        "cost_usd": {role: round(c, 4) for role, c in cost.items()},
        "latency_s": {
            role: {"p50": round(median(v), 3), "p95": round(p95(v), 3), "n": len(v)}
            for role, v in latency.items()
        },
        "sol_cache_hit_rate": round(cache_read / prompt, 3) if prompt else None,
        "rounds": rounds,
        "steps_per_round": round(mean(steps.values()), 1) if steps else None,
        "max_steps_in_a_round": max(steps.values(), default=0),
        "round_endings": dict(endings),
        "timeout_events": timeouts,
        "fallbacks": fallbacks,
        "jev_mean_confidence": round(mean(confidence), 3) if confidence else None,
        "summary": result.get("summary"),
    }


def main(argv: list[str]) -> int:
    for folder in argv:
        report = inspect(Path(folder))
        summary = report.pop("summary") or {}
        print(json.dumps(report, indent=2))
        keys = ("timer_cutoffs", "late_plans", "plan_versions", "planner_calls_skipped")
        print({k: summary.get(k) for k in keys})
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

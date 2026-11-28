"""Summarise finished runs into tables for docs/results/ (D-20, D-32).

    python scripts/analyze.py runs/arm_s runs/arm_a --out docs/results
    python scripts/analyze.py runs/arm_* --frozen-prompts-sha <sha>

Reads every result.json (and its trace.jsonl for latency) under the given
folders, groups games by arm, and writes results.md, one arm_<x>.md per arm
and summary.json. Failed games are counted, never dropped silently.
"""

import argparse
import json
import math
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median, stdev

REPO_ROOT = Path(__file__).resolve().parents[1]

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from systft.env.tft import placement_evaluation  # noqa: E402

# Planned contrasts (D-20): A against each other arm. Negative means A placed better.
CONTRASTS = (("a", "s"), ("a", "b"), ("a", "c"))
RESAMPLES = 10_000
RNG_SEED = 0


# --- statistics ------------------------------------------------------------


def bootstrap_ci(values: list[float], resamples: int = RESAMPLES, seed: int = RNG_SEED):
    """95% percentile interval for the mean."""
    if len(values) < 2:
        return (None, None)
    rng = random.Random(seed)
    n = len(values)
    means = sorted(
        sum(rng.choice(values) for _ in range(n)) / n for _ in range(resamples)
    )
    return (means[int(0.025 * resamples)], means[int(0.975 * resamples) - 1])


def wilson(successes: int, n: int, z: float = 1.959964):
    if n == 0:
        return (None, None)
    p = successes / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (max(0.0, centre - half), min(1.0, centre + half))


def sign_flip_p(diffs: list[float], resamples: int = 20_000, seed: int = RNG_SEED):
    """Two-sided paired permutation p-value for a mean difference of zero."""
    if not diffs:
        return None
    observed = abs(mean(diffs))
    n = len(diffs)
    if n <= 16:  # exact
        hits = total = 0
        for mask in range(2**n):
            flipped = [d if mask >> i & 1 else -d for i, d in enumerate(diffs)]
            hits += abs(mean(flipped)) >= observed - 1e-12
            total += 1
        return hits / total
    rng = random.Random(seed)
    hits = sum(
        abs(mean(d if rng.random() < 0.5 else -d for d in diffs)) >= observed - 1e-12
        for _ in range(resamples)
    )
    return (hits + 1) / (resamples + 1)


def holm(pvalues: dict) -> dict:
    """Holm-adjusted p-values, keyed like the input; None stays None."""
    present = sorted((p, key) for key, p in pvalues.items() if p is not None)
    adjusted, running = {}, 0.0
    m = len(present)
    for rank, (p, key) in enumerate(present):
        running = max(running, min(1.0, (m - rank) * p))
        adjusted[key] = running
    return {key: adjusted.get(key) for key in pvalues}


def percentile(values: list[float], q: float):
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))
    return ordered[index]


# --- reading runs ----------------------------------------------------------


def load_games(folders: list[str]) -> list[dict]:
    games = []
    for folder in folders:
        for path in sorted(Path(folder).rglob("result.json")):
            result = json.loads(path.read_text(encoding="utf-8"))
            result["_dir"] = path.parent
            games.append(result)
    return games


def trace_facts(run_dir: Path) -> dict:
    """Latency and resolved models by role, from one game's trace."""
    latency: dict[str, list[float]] = defaultdict(list)
    round_time: dict[str, Counter] = defaultdict(Counter)
    resolved: dict[str, set] = defaultdict(set)
    trace = run_dir / "trace.jsonl"
    if trace.is_file():
        for line in trace.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            payload = event["payload"]
            if event["kind"] == "model_call" and "latency_s" in payload:
                round_time[payload["role"]][event.get("round", "")] += payload[
                    "latency_s"
                ]
            if event["kind"] == "model_call" and payload.get("outcome") == "ok":
                latency[payload["role"]].append(payload["latency_s"])
                if payload.get("model_resolved"):
                    resolved[payload["role"]].add(payload["model_resolved"])
    return {"latency": latency, "round_time": round_time, "resolved": resolved}


def arm_stats(games: list[dict], frozen_sha: str | None) -> dict:
    ok = [g for g in games if g["status"] == "ok" and g.get("placement")]
    placements = [g["placement"] for g in ok]
    n = len(placements)
    evaluation = placement_evaluation(placements)
    top4 = sum(p <= 4 for p in placements)
    wins = sum(p == 1 for p in placements)
    latency: dict[str, list[float]] = defaultdict(list)
    round_time: dict[str, list[float]] = defaultdict(list)
    resolved: dict[str, set] = defaultdict(set)
    costs, tokens = [], defaultdict(Counter)
    costs_by_role: dict[str, list[float | None]] = defaultdict(list)
    steps_per_round, cutoffs, denied, versions, fallbacks = [], [], [], [], []
    for game in ok:
        facts = trace_facts(game["_dir"])
        for role, values in facts["latency"].items():
            latency[role].extend(values)
        for role, times in facts["round_time"].items():
            round_time[role].extend(times.values())
        for role, values in facts["resolved"].items():
            resolved[role] |= values
        summary = game.get("summary") or {}
        if "error" in summary:
            continue
        cost = summary.get("cost_usd", {})
        costs.append(None if None in cost.values() else sum(cost.values()))
        for role, value in cost.items():
            costs_by_role[role].append(value)
        for role, counts in summary.get("tokens", {}).items():
            tokens[role].update(counts)
        rounds = summary.get("steps_per_round", {})
        if rounds:
            steps_per_round.append(sum(rounds.values()) / len(rounds))
        cutoffs.append(summary.get("timer_cutoffs", 0))
        denied.append(summary.get("denied_actions", 0))
        versions.append(summary.get("plan_versions", 0))
        fallbacks.append(summary.get("fallbacks", 0))

    def avg(values):
        values = [v for v in values if v is not None]
        return mean(values) if values else None

    unfrozen = [
        g["seed"] for g in games if frozen_sha and g.get("prompts_sha") != frozen_sha
    ]
    return {
        "games": len(games),
        "ok": n,
        "failed": len(games) - n,
        "failed_seeds": sorted(g["seed"] for g in games if g not in ok),
        "mean_placement": evaluation.avg_placement if n else None,
        "placement_ci95": bootstrap_ci(placements),
        "placement_sd": stdev(placements) if n > 1 else None,
        "placement_counts": dict(sorted(Counter(placements).items())),
        "top4_rate": evaluation.top4_rate if n else None,
        "top4_ci95": wilson(top4, n),
        "win_rate": evaluation.win_rate if n else None,
        "win_ci95": wilson(wins, n),
        "mean_lp": evaluation.avg_lp if n else None,
        "cost_per_game_usd": avg(costs),
        "cost_per_game_usd_by_role": {
            role: None if None in values else sum(values) / len(costs)
            for role, values in costs_by_role.items()
        },
        "games_without_price": sum(c is None for c in costs),
        "tokens_per_game": {
            role: {k: v / n for k, v in counts.items()}
            for role, counts in tokens.items()
        },
        "steps_per_round": avg(steps_per_round),
        "timer_cutoffs_per_game": avg(cutoffs),
        "denied_actions_per_game": avg(denied),
        "fallbacks_per_game": avg(fallbacks),
        "plan_versions_per_game": avg(versions),
        "latency_s": {
            role: {
                "p50": median(values),
                "p95": percentile(values, 0.95),
                "calls": len(values),
            }
            for role, values in latency.items()
        },
        "model_seconds_per_active_round": {
            role: mean(values) for role, values in round_time.items()
        },
        "models": sorted(
            {f"{g.get('planner_model')}/{g.get('executor_model')}" for g in games}
        ),
        "resolved_models": {role: sorted(v) for role, v in resolved.items()},
        "prompts_shas": sorted({str(g.get("prompts_sha")) for g in games}),
        "seeds_not_frozen": sorted(unfrozen),
        "seeds": {g["seed"]: g["placement"] for g in ok},
    }


def contrasts(stats: dict) -> list[dict]:
    rows = []
    for left, right in CONTRASTS:
        if left not in stats or right not in stats:
            continue
        a, b = stats[left]["seeds"], stats[right]["seeds"]
        common = sorted(set(a) & set(b))
        diffs = [a[s] - b[s] for s in common]
        rows.append(
            {
                "contrast": f"{left.upper()} - {right.upper()}",
                "paired_games": len(common),
                "mean_difference": mean(diffs) if diffs else None,
                "ci95": bootstrap_ci(diffs),
                "p": sign_flip_p(diffs),
            }
        )
    adjusted = holm({row["contrast"]: row["p"] for row in rows})
    for row in rows:
        row["p_holm"] = adjusted[row["contrast"]]
    return rows


# --- writing ---------------------------------------------------------------


def fmt(value, digits: int = 2) -> str:
    if value is None:
        return "–"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def interval(pair, digits: int = 2) -> str:
    low, high = pair
    return "–" if low is None else f"{low:.{digits}f} to {high:.{digits}f}"


def arm_table(stats: dict) -> str:
    lines = [
        "| Arm | Games (ok/failed) | Mean placement (95% CI) | SD | Top-4 (95% CI) | Win (95% CI) | Mean LP | Cost/game | Steps/round | Cutoffs/game | Denials/game | Plans/game |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for arm, s in sorted(stats.items()):
        cost = (
            "–" if s["cost_per_game_usd"] is None else f"${s['cost_per_game_usd']:.4f}"
        )
        lines.append(
            f"| {arm.upper()} | {s['ok']}/{s['failed']} "
            f"| {fmt(s['mean_placement'])} ({interval(s['placement_ci95'])}) "
            f"| {fmt(s['placement_sd'])} "
            f"| {fmt(s['top4_rate'])} ({interval(s['top4_ci95'])}) "
            f"| {fmt(s['win_rate'])} ({interval(s['win_ci95'])}) "
            f"| {fmt(s['mean_lp'], 1)} | {cost} "
            f"| {fmt(s['steps_per_round'], 1)} | {fmt(s['timer_cutoffs_per_game'], 1)} "
            f"| {fmt(s['denied_actions_per_game'], 1)} | {fmt(s['plan_versions_per_game'], 1)} |"
        )
    return "\n".join(lines)


def contrast_table(rows: list[dict]) -> str:
    if not rows:
        return "No planned contrast has both arms yet."
    lines = [
        "| Contrast | Paired games | Mean difference (95% CI) | p | p (Holm) |",
        "|---|---|---|---|---|",
    ]
    for row in rows:
        lines.append(
            f"| {row['contrast']} | {row['paired_games']} "
            f"| {fmt(row['mean_difference'])} ({interval(row['ci95'])}) "
            f"| {fmt(row['p'], 3)} | {fmt(row['p_holm'], 3)} |"
        )
    return "\n".join(lines)


def arm_page(arm: str, s: dict) -> str:
    latency = (
        "\n".join(
            f"| {role} | {v['calls']} | {v['p50']:.2f} | {v['p95']:.2f} |"
            for role, v in sorted(s["latency_s"].items())
        )
        or "| – | 0 | – | – |"
    )
    usage = []
    for role, tokens in sorted(s["tokens_per_game"].items()):
        in_tokens = sum(
            tokens.get(field, 0)
            for field in (
                "tokens_in",
                "tokens_cache_read",
                "tokens_cache_write",
            )
        )
        usage.append(
            f"| {role} | {fmt(in_tokens, 1)} | {fmt(tokens.get('tokens_out'), 1)} "
            f"| {fmt(tokens.get('tokens_reasoning'), 1)} "
            f"| {fmt(s['cost_per_game_usd_by_role'].get(role), 4)} "
            f"| {fmt(s['model_seconds_per_active_round'].get(role), 2)} |"
        )
    warnings = []
    if s["failed"]:
        warnings.append(f"- {s['failed']} failed game(s): seeds {s['failed_seeds']}.")
    if s["seeds_not_frozen"]:
        warnings.append(
            f"- Prompts differ from the frozen version on seeds {s['seeds_not_frozen']} (D-21)."
        )
    if len(s["prompts_shas"]) > 1:
        warnings.append(f"- More than one prompts version: {s['prompts_shas']}.")
    for role, models in s["resolved_models"].items():
        if len(models) > 1:
            warnings.append(f"- The {role}'s model changed during the run: {models}.")
    if s["games_without_price"]:
        warnings.append(f"- {s['games_without_price']} game(s) have an unpriced model.")
    return f"""# Arm {arm.upper()}

{arm_table({arm: s})}

Placements: {s["placement_counts"]}

## Latency by role (seconds, successful calls)

| Role | Calls | p50 | p95 |
|---|---|---|---|
{latency}

## Model usage by role

| Role | Input tokens/game | Output tokens/game | Reasoning tokens/game | USD/game | Model seconds per active round |
|---|---|---|---|---|---|
{chr(10).join(usage) or "| – | 0 | 0 | 0 | 0 | – |"}

## Checks

{chr(10).join(warnings) or "- None."}

Models: {", ".join(s["models"])}
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folders", nargs="+")
    parser.add_argument("--out", default=str(REPO_ROOT / "docs" / "results"))
    parser.add_argument("--frozen-prompts-sha", default=None)
    args = parser.parse_args(argv)

    by_arm: dict[str, list[dict]] = defaultdict(list)
    for game in load_games(args.folders):
        by_arm[str(game.get("arm"))].append(game)
    if not by_arm:
        print("no result.json found", file=sys.stderr)
        return 1
    stats = {
        arm: arm_stats(games, args.frozen_prompts_sha) for arm, games in by_arm.items()
    }
    rows = contrasts(stats)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.md").write_text(
        "# Results\n\nGenerated by `scripts/analyze.py`. Lower placement is better; "
        "a negative contrast means arm A placed better.\n\n"
        f"## Arms\n\n{arm_table(stats)}\n\n## Planned contrasts (D-20)\n\n"
        f"{contrast_table(rows)}\n",
        encoding="utf-8",
    )
    for arm, s in stats.items():
        (out / f"arm_{arm}.md").write_text(arm_page(arm, s), encoding="utf-8")
    serial = {
        arm: {k: v for k, v in s.items() if k != "seeds"} for arm, s in stats.items()
    }
    for arm, s in stats.items():
        serial[arm]["placements_by_seed"] = {str(k): v for k, v in s["seeds"].items()}
    (out / "summary.json").write_text(
        json.dumps({"arms": serial, "contrasts": rows}, indent=2, default=list) + "\n",
        encoding="utf-8",
    )
    print(arm_table(stats))
    print()
    print(contrast_table(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

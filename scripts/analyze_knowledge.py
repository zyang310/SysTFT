"""Report the frozen planner-sheet study with percentile intervals paired by seed."""

import argparse
import json
import sys
import tomllib
from datetime import datetime
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.analyze import bootstrap_ci  # noqa: E402
from scripts.analyze_harness import plan_at, summarize  # noqa: E402

FULL = "k-full"
S2 = "s2"
EXTRA_CONTRASTS = (
    ("k-sim-only", "k-no-meta"),  # simulator evidence without live meta
    ("k-no-meta", "k-min"),  # primer without meta
)


def paired(left: dict[int, int], right: dict[int, int]) -> dict:
    differences = {
        seed: left[seed] - right[seed] for seed in sorted(left.keys() & right.keys())
    }
    values = list(differences.values())
    return {
        "games": len(values),
        "mean_difference": mean(values) if values else None,
        "ci95": bootstrap_ci(values),
        "differences_by_seed": differences,
    }


def trace_evidence(
    path: Path, listed_carries: set[str]
) -> tuple[bool, bool, dict | None]:
    """Find persistent unupgraded carries and a pivot example in one game."""
    plans, boards = [], {}
    pivot, pivot_plan = None, None
    with path.open(encoding="utf-8") as trace:
        for line in trace:
            event = json.loads(line)
            kind, payload = event["kind"], event["payload"]
            if kind == "board" and payload["phase"] == "end":
                boards[event["round"]] = payload
            elif kind == "trigger" and "carry_pivot" in payload.get("reasons", ()):
                pivot = {
                    "round": event["round"],
                    "reason": payload["carry_replan"],
                    "previous_carry": plans[-1][1].get("carry") if plans else None,
                }
            elif (
                kind == "plan"
                and payload.get("status") == "written"
                and "plan" in payload
            ):
                plans.append((payload, payload["plan"]))
                if (
                    pivot
                    and pivot_plan is None
                    and payload.get("target_round") == "4-1"
                ):
                    pivot_plan = {
                        "round": payload["recorded_round"],
                        "carry": payload["plan"].get("carry"),
                    }

    before, after = boards.get("4-1", {}), boards.get("4-5", {})
    old = plan_at(plans, "4-1").get("carry")
    new = plan_at(plans, "4-5").get("carry")
    comparable = bool(before.get("board") and after.get("board") and old and new)
    stuck = False
    if comparable and old == new and old in listed_carries:
        stuck = not any(
            unit["name"] == old and (unit.get("star") or 0) >= 2
            for state in (before, after)
            for unit in state["board"] + state["bench"]
        )

    example = None
    if (
        pivot
        and pivot_plan
        and pivot_plan["carry"]
        and after
        and pivot["previous_carry"] != pivot_plan["carry"]
    ):
        example = {
            "trigger": pivot,
            "replan": pivot_plan,
            "hp_4_5": after["hp"],
            "board_4_5": after["board"],
        }
    return comparable, stuck, example


def condition_report(folder: Path, arm: str, study: dict, components: set[str]) -> dict:
    metrics = summarize(folder, study["seeds"], components)
    expected = study["conditions"].get(arm, {"config_sha": study["s2_config_sha"]})
    durations, costs, attempt_costs = [], [], []
    game_results = {}
    listed = tomllib.loads((ROOT / "prompts/meta_comps.toml").read_text())["comp"]
    listed_carries = {row["carry"] for row in listed}
    carry_comparable = carry_stuck = 0
    pivot_example = None
    for seed in study["seeds"]:
        path = folder / str(seed) / "result.json"
        if not path.is_file():
            continue
        result = json.loads(path.read_text(encoding="utf-8"))
        if (
            result["arm"] != arm
            or result["seed"] != seed
            or result["prompts_sha"] != study["prompts_sha"]
            or any(result.get(key) != val for key, val in expected.items())
        ):
            raise ValueError(f"run provenance does not match the study: {path}")
        game_results[seed] = result
        role_cost = result["summary"].get("cost_usd")
        cost = (
            sum(role_cost.values())
            if role_cost is not None
            and all(value is not None for value in role_cost.values())
            else None
        )
        if cost is not None:
            attempt_costs.append(cost)
        if result["status"] != "ok":
            continue
        start = datetime.fromisoformat(result["started_at"])
        end = datetime.fromisoformat(result["ended_at"])
        durations.append((end - start).total_seconds())
        if arm != S2:
            comparable, stuck, example = trace_evidence(
                path.with_name("trace.jsonl"), listed_carries
            )
            carry_comparable += comparable
            carry_stuck += stuck
            if pivot_example is None and example:
                pivot_example = {
                    "seed": seed,
                    "placement": result["placement"],
                    **example,
                }
        if cost is not None:
            costs.append(cost)
    metrics["placement_ci95"] = bootstrap_ci(
        list(metrics["placements_by_seed"].values())
    )
    metrics["mean_wall_seconds"] = mean(durations) if durations else None
    metrics["total_game_wall_seconds"] = sum(durations)
    metrics["priced_games"] = len(costs)
    metrics["mean_total_cost_usd"] = mean(costs) if costs else None
    metrics["max_total_cost_usd"] = max(costs) if costs else None
    metrics["mean_attempt_cost_usd"] = mean(attempt_costs) if attempt_costs else None
    n = len(study["seeds"])
    unobserved = n - metrics["games"]
    observed_sum = sum(metrics["placements_by_seed"].values())
    metrics["all_seed_placement_bounds"] = [
        (observed_sum + unobserved * placement) / n for placement in (1, 8)
    ]
    metrics["per_game_results"] = game_results
    metrics["persistent_unupgraded_listed_carry"] = {
        "games": carry_stuck,
        "comparable_games": carry_comparable,
    }
    metrics["first_pivot_example"] = pivot_example
    return metrics


def collect(run: Path) -> dict:
    study = json.loads((run / "study.json").read_text(encoding="utf-8"))
    items = json.loads((ROOT / "data/items.json").read_text(encoding="utf-8"))
    components = {row["display_name"] for row in items if row["is_component"]}
    arms = {
        arm: condition_report(run / f"arm_{arm}", arm, study, components)
        for arm in (*study["conditions"], S2)
    }
    comparisons = [
        (arm, anchor)
        for arm in arms
        for anchor in (FULL, S2)
        if arm != anchor and (arm, anchor) != (S2, FULL)
    ] + list(EXTRA_CONTRASTS)
    contrasts = {
        f"{arm} - {anchor}": paired(
            arms[arm]["placements_by_seed"], arms[anchor]["placements_by_seed"]
        )
        for arm, anchor in comparisons
    }
    full = arms[FULL]
    completed = all(arm["games"] == len(study["seeds"]) for arm in arms.values())
    full_coverage = full["games"] == len(study["seeds"])
    status_path = run / "run-status.json"
    scripted_replays = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted((run / "s2-retry" / "arm_s2").glob("*/result.json"))
    ]
    return {
        "study": study,
        "run_status": json.loads(status_path.read_text())
        if status_path.is_file()
        else None,
        "completed": completed,
        "arms": arms,
        "contrasts": contrasts,
        "scripted_diagnostic_replays": scripted_replays,
        "k_full_target": {
            "placement_met": full["mean_placement"] <= study["placement_target"]
            if full_coverage
            else None,
            "placement_met_if_all_unobserved_place_eighth": (
                full["all_seed_placement_bounds"][1] <= study["placement_target"]
            ),
            "mean_cost_met": full["mean_total_cost_usd"]
            <= study["cost_per_game_target_usd"]
            if full_coverage and full["priced_games"] == full["games"]
            else None,
            "every_game_cost_met": full["max_total_cost_usd"]
            <= study["cost_per_game_target_usd"]
            if full_coverage and full["priced_games"] == full["games"]
            else None,
        },
    }


def number(value, digits=2):
    return "—" if value is None else f"{value:.{digits}f}"


def interval(bounds):
    low, high = bounds
    return "—" if low is None else f"[{low:.2f}, {high:.2f}]"


def rate(value):
    return "—" if value is None else f"{value:.0%}"


def markdown(report: dict) -> str:
    lines = [
        "# Held-out planner sheet ablation",
        "",
        f"Paired on the first {len(report['study']['seeds'])} fixed held-out seeds.",
        "Lower placement is better. A negative difference favors the row's first condition.",
        "Intervals use 10,000 percentile bootstrap resamples. Each contrast resamples paired seed differences.",
        "",
    ]
    if not report["completed"]:
        lines += [
            "Some games are missing or failed. Each contrast uses the available pairs.",
            "",
        ]
    lines += [
        "| Condition | Finished | Mean placement (95% CI) | Top four | Fielded 2-star carry at 4-5 | Mean wall min | Total $ per game |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, a in report["arms"].items():
        carry = (
            f"{a['carry_hits_4_5']}/{a['carry_eligible_games_4_5']}"
            if a["carry_eligible_games_4_5"]
            else "—"
        )
        elapsed = (
            a["mean_wall_seconds"] / 60 if a["mean_wall_seconds"] is not None else None
        )
        finished = f"{a['games']}/{len(report['study']['seeds'])}"
        lines.append(
            f"| {name.upper()} | {finished} | {number(a['mean_placement'])} {interval(a['placement_ci95'])} "
            f"| {rate(a['top4_rate'])} | {carry} | {number(elapsed)} | {number(a['mean_total_cost_usd'], 3)} |"
        )
    lines += [
        "",
        "## Paired placement differences",
        "",
        "| Contrast | Seeds paired | Difference | 95% CI |",
        "| --- | ---: | ---: | ---: |",
    ]
    for pair, stats in report["contrasts"].items():
        lines.append(
            f"| {pair.upper()} | {stats['games']} | {number(stats['mean_difference'])} | {interval(stats['ci95'])} |"
        )
    lines += [
        "",
        "## Model usage",
        "",
        "Mean per finished game. Input includes cached input. Output includes reasoning tokens.",
        "",
        "| Condition | Model | Mean input | Mean output | Mean cost |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for name, a in report["arms"].items():
        for role, counts in a["model_tokens"].items():
            input_tokens = sum(
                counts.get(key, 0)
                for key in ("tokens_in", "tokens_cache_read", "tokens_cache_write")
            )
            cost = a["model_cost_usd"].get(role)
            lines.append(
                f"| {name.upper()} | {dict(planner='Sol', executor='Jev')[role]} "
                f"| {input_tokens / a['games']:,.0f} | {counts['tokens_out'] / a['games']:,.0f} "
                f"| {number(cost / a['games'] if cost is not None else None, 3)} |"
            )
    lines += ["", "## Planned comp distribution", ""]
    for name, arm in report["arms"].items():
        if arm["comp_distribution"]:
            comps = ", ".join(
                f"{comp} ({count})" for comp, count in arm["comp_distribution"].items()
            )
            lines.append(f"- **{name.upper()}** — {comps}")
    lines += [
        "",
        "## Persistent unupgraded listed carries",
        "",
        "Count games with a named carry and a board at both checkpoints. A game counts as persistent when the same listed carry remains in the plan and is below two stars across board and bench at both 4-1 and 4-5.",
        "",
    ]
    for name, arm in report["arms"].items():
        stats = arm["persistent_unupgraded_listed_carry"]
        if stats["comparable_games"]:
            lines.append(
                f"- **{name.upper()}** — {stats['games']} of {stats['comparable_games']} comparable games"
            )
    example = report["arms"][FULL]["first_pivot_example"]
    if example:
        trigger, plan = example["trigger"], example["replan"]
        lines += [
            "",
            "## Held-out trace example",
            "",
            f"K-full seed {example['seed']} is the first completed seed with a changed carry after the checkpoint. "
            f"At {trigger['round']}, the checkpoint reported a problem with {trigger['previous_carry']}. "
            f"Sol's plan used {plan['carry']} and was recorded at {plan['round']}. "
            f"At 4-5 the seat had {example['hp_4_5']} HP. Its final placement was {example['placement']}.",
        ]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "run", type=Path, help="Study folder containing study.json and game directories"
    )
    args = parser.parse_args(argv)
    report = collect(args.run)
    for name, content in [
        ("report.json", json.dumps(report, indent=2) + "\n"),
        ("report.md", markdown(report)),
    ]:
        with (args.run / name).open("x", encoding="utf-8") as stream:
            stream.write(content)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

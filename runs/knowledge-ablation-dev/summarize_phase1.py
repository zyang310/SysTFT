"""Rebuild the Phase 1 report from the preserved dev results."""
import hashlib
import json
from pathlib import Path
from statistics import mean

from compare import components, paired, repo, root, status
from scripts.analyze_harness import summarize
from scripts.run import read_seeds
from systft.tracing import prompts_sha
import watch_batch

pilot = (
    "00-control", "01-sim-table", "02-carry-pivot",
    "03-component-pass", "04-level-curve", "05-trim-augments",
)
confirmation = (1011, 1013, 1015, 1017, 1019)
selected_config = repo / "configs/arm_a_knowledge.toml"


def complete(metrics, expected):
    assert metrics["games"] == expected
    assert not metrics["missing_seeds"] and not metrics["failed_seeds"]
    return metrics


def aggregate_seed_results(*cohorts):
    placements = {seed: result for group in cohorts for seed, result in group["placements_by_seed"].items()}
    return {
        "placements_by_seed": dict(sorted(placements.items())),
        "mean_placement": mean(placements.values()),
        "top4_rate": mean(p <= 4 for p in placements.values()),
    }


def main():
    pilots = {name: complete(status(name), 5) for name in pilot}
    a_pilot = pilots[pilot[-1]]
    s_pilot = complete(status("s2-control"), 5)
    a_confirm = complete(summarize(root / "06-confirmation/arm_a", confirmation, components), 5)
    s_confirm = complete(summarize(root / "s2-confirmation/arm_s2", confirmation, components), 5)
    a_all = aggregate_seed_results(a_pilot, a_confirm)
    s_all = aggregate_seed_results(s_pilot, s_confirm)
    a_selected = [json.loads(path.read_text()) for trial in (pilot[-1], "06-confirmation")
                  for path in (root / trial).glob("arm_a/*/result.json")]
    assert len(a_selected) == 10
    prompt_hash = prompts_sha(repo / "prompts")
    config_hash = hashlib.sha256(selected_config.read_bytes()).hexdigest()
    assert {(row["prompts_sha"], row["config_sha"]) for row in a_selected} == {(prompt_hash, config_hash)}
    assert {row["seed"] for row in a_selected} == set(range(1010, 1020))
    heldout = read_seeds(repo / "seeds/heldout.txt")
    all_rows = [json.loads(path.read_text()) for path in root.glob("*/arm_*/*/result.json")]
    assert not {row["seed"] for row in all_rows}.intersection(heldout)
    limit = watch_batch.usage()
    assert not limit and watch_batch.spend < 5
    a_cost = {role: sum(row["summary"]["cost_usd"][role] for row in a_selected) for role in ("planner", "executor")}
    report = {
        "pilot": pilots | {"s2-control": s_pilot},
        "confirmation": {"arm_a": a_confirm, "arm_s2": s_confirm, "paired": paired(a_confirm, s_confirm)},
        "all_dev": {
            "arm_a": a_all | {
                "carry_hits_4_5": a_pilot["carry_hits_4_5"] + a_confirm["carry_hits_4_5"],
                "carry_eligible_games_4_5": a_pilot["carry_eligible_games_4_5"] + a_confirm["carry_eligible_games_4_5"],
                "mean_cost_usd": sum(a_cost.values()) / 10,
                "mean_cost_usd_by_role": {role: total / 10 for role, total in a_cost.items()},
                "mean_wall_minutes": mean((a_pilot["wall_minutes_per_game"], a_confirm["wall_minutes_per_game"])),
            },
            "arm_s2": s_all,
            "paired": paired(a_all, s_all),
        },
        "usage": {"jev_usd": watch_batch.spend, "llm_games": sum(row["arm"] == "a" for row in all_rows)},
        "selected": {"prompts_sha": prompt_hash, "config_sha": config_hash, "config": str(selected_config.relative_to(repo))},
        "heldout_seeds_played": 0,
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

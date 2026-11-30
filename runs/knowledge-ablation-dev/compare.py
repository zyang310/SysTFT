"""Summarize finished games and pair each candidate with its predecessor and controls."""
import json
import sys
from pathlib import Path
from statistics import mean

root = Path(__file__).resolve().parent
repo = root.parents[1]
sys.path.insert(0, str(repo))

from scripts.analyze import bootstrap_ci
from scripts.analyze_harness import summarize

seeds = tuple(map(int, (root / "dev-cohort.txt").read_text().strip().split(",")))
items = json.loads((repo / "data/items.json").read_text())
components = {item["display_name"] for item in items if item["is_component"]}


def status(batch):
    arm = "arm_s2" if batch == "s2-control" else "arm_a"
    return summarize(root / batch / arm, seeds, components)


def paired(candidate, comparison):
    a, b = candidate["placements_by_seed"], comparison["placements_by_seed"]
    differences = {s: a[s] - b[s] for s in sorted(a.keys() & b.keys())}
    return {
        "differences_by_seed": differences,
        "mean_difference": mean(differences.values()) if differences else None,
        "ci95": bootstrap_ci(list(differences.values())),
    }


if __name__ == "__main__":
    batch, *comparisons = sys.argv[1:]
    candidate = status(batch)
    output = {
        "metrics": candidate,
        "contrasts": {name: paired(candidate, status(name)) for name in comparisons},
    }
    print(json.dumps(output, indent=2))

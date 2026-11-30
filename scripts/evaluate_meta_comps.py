"""Benchmark each meta lineup against the simulator's default opponent field."""

import argparse
import json
import logging
import subprocess
import sys
import tomllib
from concurrent.futures import ProcessPoolExecutor, as_completed
from math import sqrt
from pathlib import Path
from statistics import mean, stdev

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.loader import load_all  # noqa: E402
from engine.match import Match  # noqa: E402
from rl.opponents import STANDARD, GreedyPolicy, _fill_board, default_opponent  # noqa: E402

DEV_SEEDS = tuple(range(1010, 1020))
START_ROUND = (3, 2)
DATA = None


class CompPolicy(GreedyPolicy):
    """Prefer comp purchases and field comp units without dropping star tiers."""

    def __init__(self, targets: frozenset[str], carry: str):
        super().__init__(seed=0, econ=STANDARD)
        self.targets = targets
        self.carry = carry
        self.committed = False

    def _targets(self, player, now):
        return self.targets if (now.stage, now.round) >= START_ROUND else frozenset()

    def plan(self, player, context):
        self.committed = (context.round_id.stage, context.round_id.round) >= START_ROUND
        super().plan(player, context)

    def _field_board(self, player):
        if not self.committed:
            super()._field_board(player)
            return

        def strength(unit):
            champion = unit.champion
            return (
                unit.star_level,
                champion.display_name == self.carry,
                champion.id in self.targets,
                champion.cost,
            )

        _fill_board(player, self.rng, key=strength)


def init_worker():
    global DATA
    logging.disable(logging.WARNING)
    DATA = load_all(ROOT / "data")


def play(job):
    comp, seed = job
    try:
        names = {*comp["units"], comp["carry"]}
        lineup = [c for c in DATA.champions.values() if c.display_name in names]
        if missing := names - {c.display_name for c in lineup}:
            raise ValueError(f"unknown simulator champions: {sorted(missing)}")
        targets = frozenset(champion.id for champion in lineup)
        policies = [CompPolicy(targets, comp["carry"])] + [
            default_opponent(seat)
            for seat in range(1, DATA.config.round_structure.players)
        ]
        match = Match(DATA, policies, seed=seed)
        while not match.finished and match.players[0].alive:
            match.play_round()
        placement = match.placements.get(0)
        if placement is None:
            placement = match.run().placement_of(0)
        return {"seed": seed, "placement": placement}
    except (RuntimeError, ValueError) as error:
        return {"seed": seed, "error": str(error)}


def comp_stats(attempts: list[dict]) -> dict:
    placements = [game["placement"] for game in attempts if "placement" in game]
    n = len(placements)
    return {
        "games": n,
        "failed": len(attempts) - n,
        "avg_place": mean(placements) if n else None,
        "placement_se": stdev(placements) / sqrt(n) if n > 1 else None,
        "top4": mean(p <= 4 for p in placements) if n else None,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--comp", action="append", help="Limit the sweep to named comps"
    )
    parser.add_argument(
        "--seeds", nargs="+", type=int, choices=DEV_SEEDS, default=DEV_SEEDS
    )
    args = parser.parse_args(argv)
    seeds = tuple(dict.fromkeys(args.seeds))
    meta = tomllib.loads((ROOT / "prompts" / "meta_comps.toml").read_text())
    comps = {c["name"]: c for c in meta["comp"]}
    if args.comp:
        unknown = set(args.comp) - comps.keys()
        if unknown:
            parser.error(f"unknown comps: {', '.join(sorted(unknown))}")
        comps = {name: comps[name] for name in dict.fromkeys(args.comp)}
    git_sha = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    games = {name: [] for name in comps}
    with ProcessPoolExecutor(max_workers=args.workers, initializer=init_worker) as pool:
        jobs = {
            pool.submit(play, (comp, seed)): name
            for seed in seeds
            for name, comp in comps.items()
        }
        for future in as_completed(jobs):
            name = jobs[future]
            game = future.result()
            games[name].append(game)
            outcome = game.get("placement", game.get("error"))
            print(f"{name}, seed {game['seed']}: {outcome}", flush=True)

    results = {name: comp_stats(attempts) for name, attempts in games.items()}
    output = {
        "git_sha": git_sha,
        "seeds": seeds,
        "policy": "GreedyPolicy, STANDARD economy, comp priority from 3-2",
        "comps": results,
        "attempts": {
            name: sorted(attempts, key=lambda game: game["seed"])
            for name, attempts in games.items()
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as file:
        file.write(json.dumps(output, indent=2) + "\n")
    return int(any(row["games"] == 0 for row in results.values()))


if __name__ == "__main__":
    raise SystemExit(main())

"""Run one or more experiment arms over a seed list.

    python scripts/run.py configs/arm_s.toml seeds/dev.txt --games 20 --workers 4
    python scripts/run.py configs/arm_a.toml configs/arm_b.toml seeds/dev.txt
    python scripts/run.py configs/arm_a_min10.toml 149905 --out runs/mine

The last argument is a seed file, or seed numbers separated by commas.

Each game writes runs/arm_<arm>/<seed>/ with trace.jsonl, result.json and,
for agent arms, ledger.md. Several arm files are interleaved seed by seed, so
every arm sees the same provider load (D-19). A game whose result.json is
already ``ok`` is skipped, so a run can be resumed. Agent arms refuse
seeds/heldout.txt in live mode unless --final is given (D-21).
"""

import argparse
import multiprocessing as mp
import os
import sys
import time
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from systft.tracing import RESULT_FILE, Tracer, result_meta  # noqa: E402

HELDOUT = (REPO_ROOT / "seeds" / "heldout.txt").resolve()


def read_seeds(path: str | Path) -> list[int]:
    seeds = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            seeds.append(int(line))
    return seeds


def seeds_from(arg: str) -> list[int]:
    """A seed file, or seed numbers separated by commas ("149905,1013")."""
    if not Path(arg).is_file() and arg.replace(",", "").strip().isdigit():
        return [int(s) for s in arg.split(",") if s.strip()]
    return read_seeds(arg)


def load_config(path: str | Path) -> dict:
    return tomllib.loads(Path(path).read_text(encoding="utf-8"))


def is_scripted(config: dict) -> bool:
    return "seat" in config


def run_dir(out: Path, config: dict, seed: int) -> Path:
    return out / f"arm_{config['arm']}" / str(seed)


def already_done(path: Path) -> bool:
    import json

    result = path / RESULT_FILE
    if not result.is_file():
        return False
    try:
        return json.loads(result.read_text(encoding="utf-8")).get("status") == "ok"
    except ValueError:
        return False


def play_scripted(env, seed: int, strategy: str, tracer: Tracer) -> tuple[int, int]:
    """TEMPORARY (D-17): play the agent seat with tft_rl's scripted policy.

    Dev 1's adapter has no scripted-seat mode yet, so this reaches into the
    adapter's TFTEnv. Remove it once TftEnvironment offers one
    (dev1-differences.md, item 2).
    """
    from rl.evaluate import scripted_policy
    from rl.opponents import STRATEGIES
    from systft.agents import board_snapshot
    from systft.tracing import TraceEvent

    def board(round_id: str, phase: str) -> None:
        # Start and end of each round (D-54), so arm S games can be viewed.
        state = env.state()
        tracer.emit(
            TraceEvent(
                tracer.game_id,
                round_id,
                "board",
                "executor",
                time.time(),
                None,
                board_snapshot(state, phase),
            )
        )

    raw = env._env
    obs, info = raw.reset(seed=seed)
    policy = scripted_policy(raw, econ=STRATEGIES[strategy.lower()])
    terminated = False
    steps = 0
    round_id, actions = str(raw.match.round_id), 0
    board(round_id, "start")
    while not terminated:
        obs, _, terminated, _, info = raw.step(policy(obs, raw.action_mask()))
        steps += 1
        actions += 1
        now = str(raw.match.round_id) if raw.match else round_id
        if now != round_id or terminated:
            # One event per planning phase: the scripted seat's whole "batch".
            tracer.emit(
                TraceEvent(
                    tracer.game_id,
                    round_id,
                    "action",
                    "executor",
                    time.time(),
                    None,
                    {
                        "status": "applied",
                        "indices": [],
                        "applied": actions,
                        "dropped": [],
                    },
                )
            )
            # The state after the fight: the board that fought, HP after.
            board(round_id, "end")
            round_id, actions = now, 0
            if not terminated:
                board(round_id, "start")
        if steps > 5000:
            raise RuntimeError(f"seed {seed}: scripted game exceeded 5000 steps")
    placement = info.get("placement") or raw.n_players
    return placement, raw.match.rounds_played


def play_agents(
    env, config: dict, seed: int, tracer: Tracer, path: Path
) -> tuple[int, int]:
    from systft.agents import build_agents
    from systft.ledger import Ledger
    from systft.runner import run_game

    ledger = Ledger(cheat_sheet="")  # each agent carries its own sheet (D-15)
    planner, executor = build_agents(config, ledger=ledger, tracer=tracer)
    try:
        result = run_game(
            env, planner, executor, ledger, tracer, seed, game_id=tracer.game_id
        )
    finally:
        ledger.save(path / "ledger.md")
    return result.placement, result.rounds


def play_one(job: tuple[str, int, str]) -> dict:
    """Play one game and write its folder. Never raises: a crash is a failed game."""
    config_path, seed, out = job
    config = load_config(config_path)
    path = run_dir(Path(out), config, seed)
    row = {"arm": config["arm"], "seed": seed, "path": str(path)}
    if already_done(path):
        return {**row, "status": "skipped"}

    import logging

    # The loader repeats its unverified-constants warning in every process.
    logging.getLogger("engine.loader").setLevel(logging.ERROR)
    from systft.env.tft import TftEnvironment

    start = time.perf_counter()
    meta = result_meta(config_path, seed)
    try:
        with Tracer(path, f"{config['arm']}-{seed}", meta) as tracer:
            env = TftEnvironment.from_arm_config(config)
            if is_scripted(config):
                placement, rounds = play_scripted(
                    env, seed, config["seat"]["strategy"], tracer
                )
            else:
                placement, rounds = play_agents(env, config, seed, tracer, path)
            tracer.write_result(
                {"status": "ok", "placement": placement, "rounds_played": rounds}
            )
    except Exception as error:  # the Tracer has already written a failed result
        return {**row, "status": "failed", "error": f"{type(error).__name__}: {error}"}
    return {
        **row,
        "status": "ok",
        "placement": placement,
        "minutes": (time.perf_counter() - start) / 60,
    }


def jobs_for(
    configs: list[str], seeds: list[int], out: str
) -> list[tuple[str, int, str]]:
    # Seed-major order interleaves the arms (D-19).
    return [(config, seed, out) for seed in seeds for config in configs]


def check_heldout(configs: list[str], seed_file: str, final: bool) -> None:
    mode = os.environ.get("SYSTFT_MODEL_MODE") or "live"
    agent_arms = [c for c in configs if not is_scripted(load_config(c))]
    heldout = Path(seed_file).resolve() == HELDOUT or bool(
        set(seeds_from(seed_file)) & set(read_seeds(HELDOUT))
    )
    if heldout and agent_arms and mode == "live" and not final:
        raise SystemExit(
            "refusing to run agent arms on held-out seeds without --final (D-21)"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "paths",
        nargs="+",
        help="arm config files, then a seed file or seeds like 149905,1013",
    )
    parser.add_argument("--games", type=int, default=None, help="first N seeds only")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--out", default=str(REPO_ROOT / "runs"))
    parser.add_argument("--final", action="store_true", help="allow held-out seeds")
    args = parser.parse_args(argv)
    if len(args.paths) < 2:
        parser.error("give at least one arm config and a seed file")
    *configs, seed_file = args.paths
    check_heldout(configs, seed_file, args.final)
    seeds = seeds_from(seed_file)[: args.games]
    jobs = jobs_for(configs, seeds, args.out)

    failed = 0
    if args.workers <= 1:
        rows = map(play_one, jobs)
        pool = None
    else:
        pool = mp.get_context("spawn").Pool(args.workers)
        rows = pool.imap_unordered(play_one, jobs)
    try:
        for row in rows:
            failed += row["status"] == "failed"
            print(_progress(row), flush=True)
    finally:
        if pool is not None:
            pool.close()
            pool.join()
    return 1 if failed else 0


def _progress(row: dict) -> str:
    head = f"arm {row['arm']} seed {row['seed']}: "
    if row["status"] == "ok":
        return head + f"placement {row['placement']} in {row['minutes']:.1f} min"
    if row["status"] == "skipped":
        return head + "already done"
    return head + f"FAILED {row['error']}"


if __name__ == "__main__":
    raise SystemExit(main())

"""Run one or more experiment arms over a seed list.

    python scripts/run.py configs/arm_s.toml seeds/dev.txt --games 20 --workers 4
    python scripts/run.py configs/arm_a.toml configs/arm_b.toml seeds/dev.txt

Each game writes runs/arm_<arm>/<seed>/ with trace.jsonl, result.json and,
for agent arms, ledger.md. Several arm files are interleaved seed by seed, so
every arm sees the same provider load (D-19). A game whose result.json is
already ``ok`` is skipped, so a run can be resumed. Agent arms refuse
seeds/heldout.txt in live mode unless --final is given (D-21).
"""

import argparse
import json
import multiprocessing as mp
import os
import sys
import time
import tomllib
from dataclasses import asdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from systft.tracing import RESULT_FILE, TraceEvent, Tracer, result_meta  # noqa: E402

HELDOUT = (REPO_ROOT / "seeds" / "heldout.txt").resolve()


def read_seeds(path: str | Path) -> list[int]:
    seeds = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            seeds.append(int(line))
    return seeds


def load_config(path: str | Path) -> dict:
    return tomllib.loads(Path(path).read_text(encoding="utf-8"))


def is_scripted(config: dict) -> bool:
    return (
        config.get("agent_strategy", config.get("seat", {}).get("strategy")) is not None
    )


def run_dir(out: Path, config: dict, seed: int) -> Path:
    return out / f"arm_{config['arm']}" / str(seed)


def already_done(path: Path) -> bool:
    result = path / RESULT_FILE
    if not result.is_file():
        return False
    try:
        record = json.loads(result.read_text(encoding="utf-8"))
        return isinstance(record, dict) and record.get("status") == "ok"
    except ValueError:
        return False


def play_scripted(env, seed: int, tracer: Tracer, path: Path) -> tuple[int, int]:
    """Play the scripted seat through the same adapter used by the model arms."""
    from systft.agents import round_line
    from systft.ledger import Ledger

    ledger = Ledger()
    try:
        state = env.reset(seed)
        rounds = 0
        for _ in range(5000):
            index = env.scripted_action()
            result = env.act([index])
            offer = state["pending_offer"]
            if offer:
                payload = {
                    "offer_kind": offer["kind"],
                    "choice": offer["choices"][0]["index"] if result.late else index,
                    "defaulted": result.late,
                    **asdict(result),
                }
            else:
                payload = {
                    "status": "late"
                    if result.late
                    else "denied"
                    if result.illegal
                    else "applied",
                    "indices": [index],
                    **asdict(result),
                }
            tracer.emit(
                TraceEvent(
                    tracer.game_id,
                    state["round"],
                    "pick" if offer else "action",
                    "planner" if offer else "executor",
                    time.time(),
                    state["seconds_left"],
                    payload,
                )
            )
            if offer and result.late:
                tracer.emit(
                    TraceEvent(
                        tracer.game_id,
                        state["round"],
                        "timeout",
                        None,
                        time.time(),
                        state["seconds_left"],
                        {"closed_by_harness": False},
                    )
                )
            next_state = env.state()
            if result.phase_ended:
                rounds += 1
                ledger.append_round(state["round"], round_line(next_state))
            if result.game_over:
                if result.placement is None:
                    raise RuntimeError(
                        f"seed {seed}: scripted game ended without a placement"
                    )
                return result.placement, rounds
            state = next_state
        raise RuntimeError(f"seed {seed}: scripted game exceeded 5000 steps")
    finally:
        ledger.save(path / "ledger.md")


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
                placement, rounds = play_scripted(env, seed, tracer, path)
            else:
                placement, rounds = play_agents(env, config, seed, tracer, path)
            tracer.write_result(
                {"status": "ok", "placement": placement, "rounds_played": rounds}
            )
    except Exception as error:  # the Tracer has already written a failed result
        return {**row, "status": "failed", "error": f"{type(error).__name__}: {error}"}
    summary = json.loads((path / RESULT_FILE).read_text(encoding="utf-8"))["summary"]
    return {
        **row,
        "status": "ok",
        "tokens": summary.get("tokens", {}),
        "placement": placement,
        "minutes": (time.perf_counter() - start) / 60,
    }


def jobs_for(
    configs: list[str], seeds: list[int], out: str
) -> list[tuple[str, int, str]]:
    # Seed-major order interleaves the arms (D-19).
    return [(config, seed, out) for seed in dict.fromkeys(seeds) for config in configs]


def check_heldout(configs: list[str], seed_file: str, final: bool) -> None:
    mode = os.environ.get("SYSTFT_MODEL_MODE") or "live"
    if final or mode == "replay" or all(is_scripted(load_config(c)) for c in configs):
        return
    if set(read_seeds(seed_file)).intersection(read_seeds(HELDOUT)):
        raise SystemExit(
            "refusing to run agent arms on seeds/heldout.txt without --final (D-21)"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="+", help="arm config files, then a seed file")
    parser.add_argument("--games", type=int, default=None, help="first N seeds only")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--out", default=str(REPO_ROOT / "runs"))
    parser.add_argument("--final", action="store_true", help="allow held-out seeds")
    args = parser.parse_args(argv)
    if len(args.paths) < 2:
        parser.error("give at least one arm config and a seed file")
    *configs, seed_file = args.paths
    if args.workers < 1 or (args.games is not None and args.games < 1):
        parser.error("--workers and --games must be positive")
    arms = [load_config(path)["arm"] for path in configs]
    if len(set(arms)) != len(arms):
        parser.error("give one config per arm so each job has its own output folder")
    check_heldout(configs, seed_file, args.final)
    seeds = read_seeds(seed_file)[: args.games]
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
        usage = ", ".join(
            f"{role} {counts['tokens_in'] + counts['tokens_cache_read'] + counts['tokens_cache_write']} in/{counts['tokens_out']} out"
            for role, counts in row["tokens"].items()
        )
        return (
            head
            + f"placement {row['placement']} in {row['minutes']:.1f} min, tokens {usage or '0'}"
        )
    if row["status"] == "skipped":
        return head + "already done"
    return head + f"FAILED {row['error']}"


if __name__ == "__main__":
    raise SystemExit(main())

"""Run one or more experiment arms over a seed list.

    python scripts/run.py configs/arm_s.toml seeds/dev.txt --games 20 --workers 4
    python scripts/run.py configs/arm_a.toml configs/arm_b.toml seeds/dev.txt
    python scripts/run.py configs/arm_a.toml 149905,1013 --workers 2 --out runs/mine

The last argument is a seed file, or seed numbers separated by commas.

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
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from systft.tracing import RESULT_FILE, Tracer, result_meta  # noqa: E402
from systft.triggers import TriggerSchedule  # noqa: E402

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


def seat_configs(config: dict, config_path: str | Path) -> list[tuple[Path, dict]]:
    seats = config["seats"]
    if not isinstance(seats, list) or not 1 <= len(seats) <= 8:
        raise ValueError("a lobby needs 1 to 8 seats")
    configs = []
    for name in seats:
        path = Path(config_path).parent / name
        if not path.is_file():
            path = REPO_ROOT / "configs" / f"arm_{name}.toml"
        arm = load_config(path)
        if "seats" in arm:
            raise ValueError("a lobby seat must name an arm")
        configs.append((path, arm))
    if any(arm.get("clock") != configs[0][1].get("clock") for _, arm in configs):
        raise ValueError("lobby seat clocks must match")
    return configs


def run_dir(out: Path, config: dict, seed: int) -> Path:
    return out / f"arm_{config['arm']}" / str(seed)


def already_done(path: Path) -> bool:
    result = path / "lobby.json"
    if not result.is_file():
        result = path / RESULT_FILE
    if not result.is_file():
        return False
    try:
        return json.loads(result.read_text(encoding="utf-8")).get("status") == "ok"
    except ValueError:
        return False


def play_scripted(env, seed: int, tracer: Tracer) -> tuple[int, int]:
    """Play the seat with the adapter's scripted strategy (D-17)."""
    from systft.runner import run_scripted

    result = run_scripted(env, tracer, seed, game_id=tracer.game_id)
    return result.placement, result.rounds


def play_agents(
    env, config: dict, seed: int, tracer: Tracer, path: Path
) -> tuple[int, int]:
    from systft import agents, runner
    from systft.ledger import Ledger

    ledger = Ledger(cheat_sheet="")  # each agent carries its own sheet (D-15)
    planner, executor = agents.build_agents(config, ledger=ledger, tracer=tracer)
    settings = agents.AgentSettings.from_config(config)
    try:
        result = runner.run_game(
            env,
            planner,
            executor,
            ledger,
            tracer,
            seed,
            game_id=tracer.game_id,
            triggers=TriggerSchedule(replan_missing_carry=settings.replan_missing_carry),
            hold_for_plan=settings.hold_for_plan,
        )
    finally:
        ledger.save(path / "ledger.md")
    return result.placement, result.rounds


def play_lobby(config: dict, config_path: str, seed: int, path: Path) -> list[int]:
    from systft.env.multi import Lobby
    from systft.runner import run_lobby_seats

    configs = seat_configs(config, config_path)
    lobby = Lobby.from_arm_config({**configs[0][1], "agent_seats": range(len(configs))})
    rows = []
    metadata = {arm_path: result_meta(arm_path, seed) for arm_path in dict(configs)}
    for seat, (_, arm) in enumerate(configs):
        if is_scripted(arm):
            settings = arm["seat"]
            lobby.views[seat].use_strategy(
                settings["strategy"], settings.get("policy", "scripted")
            )
        rows.append(
            {"seat": seat, "arm": arm["arm"], "status": "failed", "placement": None}
        )

    def play(seat: int) -> None:
        arm_path, arm = configs[seat]
        folder = path / f"seat{seat}"
        game_id = f"{config['arm']}-{seed}-seat{seat}"
        meta = {**metadata[arm_path], "seat": seat}
        with Tracer(folder, game_id, meta) as tracer:
            env = lobby.views[seat]
            if is_scripted(arm):
                placement, rounds = play_scripted(env, seed, tracer)
            else:
                placement, rounds = play_agents(env, arm, seed, tracer, folder)
            tracer.write_result(
                {"status": "ok", "placement": placement, "rounds_played": rounds}
            )
        rows[seat].update(status="ok", placement=placement)

    path.mkdir(parents=True, exist_ok=True)
    try:
        run_lobby_seats(lobby, seed, play)
    finally:
        status = "ok" if all(row["status"] == "ok" for row in rows) else "failed"
        summary = {"arm": config["arm"], "seed": seed, "status": status, "seats": rows}
        temp = path / "lobby.json.tmp"
        temp.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        temp.replace(path / "lobby.json")
    return [row["placement"] for row in rows]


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
    try:
        if "seats" in config:
            placements = play_lobby(config, config_path, seed, path)
            return {
                **row,
                "status": "ok",
                "placements": placements,
                "minutes": (time.perf_counter() - start) / 60,
            }
        meta = result_meta(config_path, seed)
        with Tracer(path, f"{config['arm']}-{seed}", meta) as tracer:
            env = TftEnvironment.from_arm_config(config)
            if is_scripted(config):
                placement, rounds = play_scripted(env, seed, tracer)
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
    agent_arms = []
    for path in configs:
        config = load_config(path)
        arms = seat_configs(config, path) if "seats" in config else [(path, config)]
        agent_arms.extend(arm for _, arm in arms if not is_scripted(arm))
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
        if "placements" in row:
            return head + f"placements {row['placements']} in {row['minutes']:.1f} min"
        return head + f"placement {row['placement']} in {row['minutes']:.1f} min"
    if row["status"] == "skipped":
        return head + "already done"
    return head + f"FAILED {row['error']}"


if __name__ == "__main__":
    raise SystemExit(main())

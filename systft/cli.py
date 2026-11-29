"""Short commands for playing and reading games: ``uv run systft ...`` (or ``python3 -m systft ...``).

    uv run systft play s 149905          # scripted baseline, free
    uv run systft play a 149905          # Sol plans, Jev acts
    uv run systft play a10 149905,1013   # arm A with 10-second rounds
    uv run systft play a 149905 --again  # play a seed that already has a game
    uv run systft show a 149905          # round by round
    uv run systft show a 149905 --rounds 3-1 3-2
    uv run systft view a 149905 --open   # browser replay: board, bench, shop, HP
    uv run systft inspect a 149905       # timing, cost, round endings
    uv run systft list                   # every game played this way

Games go to runs/play/<arm>/. These wrap scripts/run.py, scripts/show_game.py
and scripts/inspect_game.py, which still work on their own (for example on a
seed file, or on runs/ folders from other experiments).
"""

import argparse
import importlib.util
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PLAY_ROOT = REPO_ROOT / "runs" / "play"
ARMS = {
    "s": "configs/arm_s.toml",
    "a": "configs/arm_a.toml",
    "a10": "configs/arm_a_min10.toml",
    "ah": "configs/arm_a_hold.toml",
    "b": "configs/arm_b.toml",
    "c": "configs/arm_c.toml",
}


def _script(name: str):
    spec = importlib.util.spec_from_file_location(
        f"systft_cli_{name}", REPO_ROOT / "scripts" / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def prog() -> str:
    """How this was started, for help and hints: uv's script or -m."""
    return (
        "uv run systft" if Path(sys.argv[0]).name == "systft" else "python3 -m systft"
    )


def config_for(arm: str) -> Path:
    """An arm's short name, or a path to any arm config."""
    if arm in ARMS:
        return REPO_ROOT / ARMS[arm]
    path = Path(arm)
    if path.is_file():
        return path.resolve()
    raise SystemExit(
        f"unknown arm {arm!r}: use one of {', '.join(ARMS)} or a config path"
    )


def arm_name(arm: str) -> str:
    return arm if arm in ARMS else Path(arm).stem


def game_dir(arm: str, seed: str | None) -> Path:
    """A game's folder: ``ARM SEED`` under runs/play, or a folder path."""
    if seed is None:
        path = Path(arm)
        if (path / "trace.jsonl").is_file():
            return path
        raise SystemExit(f"no game at {arm}: give ARM SEED or a game folder")
    matches = sorted((PLAY_ROOT / arm_name(arm)).glob(f"arm_*/{seed}"))
    if not matches:
        raise SystemExit(
            f"no game for arm {arm} seed {seed}: run `{prog()} play {arm} {seed}`"
        )
    return matches[0]


def set_aside(folder: Path) -> Path:
    """Move an earlier game to <seed>.<n> so the seed can be played again."""
    n = 1
    while folder.with_name(f"{folder.name}.{n}").exists():
        n += 1
    target = folder.with_name(f"{folder.name}.{n}")
    folder.rename(target)
    return target


def play(args) -> int:
    run = _script("run")
    config = config_for(args.arm)
    out = Path(args.out) if args.out else PLAY_ROOT / arm_name(args.arm)
    seeds = run.seeds_from(args.seeds)
    if args.again:
        arm = run.load_config(config)["arm"]
        for seed in seeds:
            folder = run.run_dir(out, {"arm": arm}, seed)
            if folder.exists():
                print(f"earlier game moved to {set_aside(folder)}")
    argv = [str(config), args.seeds, "--workers", str(args.workers), "--out", str(out)]
    code = run.main(argv + (["--final"] if args.final else []))
    if not args.out:
        for seed in seeds:
            print(f"  read it: {prog()} show {args.arm} {seed}")
    return code


def show(args) -> int:
    _script("show_game").show(
        game_dir(args.arm, args.seed), set(args.rounds or []) or None
    )
    return 0


def view(args) -> int:
    argv = [str(game_dir(args.arm, args.seed))]
    return _script("view_game").main(argv + (["--open"] if args.open else []))


def inspect(args) -> int:
    return _script("inspect_game").main([str(game_dir(args.arm, args.seed))])


def list_games(args) -> int:
    rows = []
    for result in sorted(PLAY_ROOT.glob("*/arm_*/*/result.json")):
        data = json.loads(result.read_text())
        cost = sum(
            v or 0 for v in (data.get("summary") or {}).get("cost_usd", {}).values()
        )
        arm = result.parents[2].name
        rows.append(
            (
                arm,
                result.parent.name,
                data.get("status"),
                data.get("placement"),
                data.get("rounds_played"),
                cost,
                (data.get("ended_at") or "")[:16],
            )
        )
    if not rows:
        print(f"no games yet: try `{prog()} play s 149905`")
        return 0
    print(
        f"{'arm':6}{'seed':>8}  {'status':7}{'place':>6}{'rounds':>8}{'cost':>8}  ended (UTC)"
    )
    for arm, seed, status, place, rounds, cost, ended in rows:
        print(
            f"{arm:6}{seed:>8}  {status:7}{place!s:>6}{rounds!s:>8}{cost:>8.2f}  {ended}"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=prog(),
        description="Play and read SysTFT games.",
        epilog=f"Arms: {', '.join(f'{k} ({v})' for k, v in ARMS.items())}.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("play", help="play games: ARM SEEDS")
    p.add_argument("arm", help=f"{', '.join(ARMS)}, or a config path")
    p.add_argument("seeds", help="seed numbers like 149905,1013, or a seed file")
    p.add_argument("--workers", type=int, default=1, help="games at once (default 1)")
    p.add_argument("--again", action="store_true", help="replay seeds already played")
    p.add_argument("--out", help="output folder (default runs/play/ARM)")
    p.add_argument("--final", action="store_true", help="allow held-out seeds")
    p.set_defaults(fn=play)

    for name, fn, text in (
        ("show", show, "round by round: board, shop, actions, plans"),
        ("view", view, "write a browser replay (view.html) of the game"),
        ("inspect", inspect, "timing, cost, latency and round endings"),
    ):
        p = sub.add_parser(name, help=f"{text}: ARM SEED, or a game folder")
        p.add_argument("arm", help="arm short name, or a game folder")
        p.add_argument("seed", nargs="?")
        if name == "show":
            p.add_argument(
                "--rounds", nargs="*", help="only these rounds, e.g. 3-1 3-2"
            )
        if name == "view":
            p.add_argument("--open", action="store_true", help="open it in a browser")
        p.set_defaults(fn=fn)

    sub.add_parser("list", help="every game under runs/play").set_defaults(
        fn=list_games
    )

    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())

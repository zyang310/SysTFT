"""Short commands for playing and reading games: ``uv run systft ...`` (or ``python3 -m systft ...``).

    uv run systft play s 149905          # scripted baseline, free
    uv run systft play a 149905          # Sol plans, Jev acts
    uv run systft play a 149905,1013 --workers 2   # several seeds, 2 at a time
    uv run systft play a 149905 --again  # play a seed that already has a game
    uv run systft play s 149905 --watch  # and follow it live in the browser
    uv run systft show a 149905          # round by round
    uv run systft show a 149905 --rounds 3-1 3-2
    uv run systft view a 149905 --open   # browser replay: board, bench, shop, HP
    uv run systft view a 149905 --live --open  # follow a game another terminal plays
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
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PLAY_ROOT = REPO_ROOT / "runs" / "play"
ARMS = {
    "s": "configs/arm_s.toml",
    "lobby_s": "configs/lobby_s.toml",
    "lobby_a": "configs/lobby_a.toml",
    "a": "configs/arm_a.toml",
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
        if (path / "lobby.json").is_file():
            return path / "seat0"
        raise SystemExit(f"no game at {arm}: give ARM SEED or a game folder")
    matches = sorted((PLAY_ROOT / arm_name(arm)).glob(f"arm_*/{seed}"))
    if not matches:
        raise SystemExit(
            f"no game for arm {arm} seed {seed}: run `{prog()} play {arm} {seed}`"
        )
    folder = matches[0]
    return folder / "seat0" if (folder / "lobby.json").is_file() else folder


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
    viewer = None
    cfg = run.load_config(config)
    game = run.run_dir(out, cfg, seeds[0])
    watched = game / "seat0" if "seats" in cfg else game
    if args.watch and run.already_done(game):
        # play would skip this seed, so there's nothing to follow live.
        print(
            f"seed {seeds[0]} already has a finished game, so there's nothing to "
            f"watch live. Add --again to play it again"
            + (
                f", or replay it with `{prog()} view {args.arm} {seeds[0]} --open`."
                if '"kind": "board"' in (watched / "trace.jsonl").read_text()
                else " (that game has no board snapshots to replay)."
            ),
            flush=True,
        )
    elif args.watch:
        # The first seed's folder; the page waits until the game creates it.
        viewer = _script("view_game")
        server, url = viewer.watch(watched, open_browser=True)
        print(f"watching seed {seeds[0]} at {url}", flush=True)
        if len(seeds) > 1:
            print(f"  (only the first seed; view the others with `{prog()} view`)")
    argv = [str(config), args.seeds, "--workers", str(args.workers), "--out", str(out)]
    code = run.main(argv + (["--final"] if args.final else []))
    if viewer is not None:
        time.sleep(2.5)  # let the page's next poll see the finished game
        server.shutdown()
        if (watched / "trace.jsonl").is_file():
            try:
                print(f"replay: {viewer.render(watched)}")
            except SystemExit as error:
                print(error)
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
    if args.live and args.seed is not None:
        # The game may not have started yet, so name its folder as play will.
        run = _script("run")
        config = run.load_config(config_for(args.arm))
        arm = config["arm"]
        folder = run.run_dir(PLAY_ROOT / arm_name(args.arm), {"arm": arm}, args.seed)
        if "seats" in config:
            folder /= "seat0"
    else:
        folder = game_dir(args.arm, args.seed)
    argv = [str(folder)] + (["--open"] if args.open else [])
    if args.live:
        argv += ["--live", "--port", str(args.port)]
    return _script("view_game").main(argv)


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
    p.add_argument(
        "--watch", action="store_true", help="open a live view of the first seed"
    )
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
            p.add_argument(
                "--live",
                action="store_true",
                help="serve a page that follows a game while it plays",
            )
            p.add_argument("--port", type=int, default=0, help="port for --live")
        p.set_defaults(fn=fn)

    sub.add_parser("list", help="every game under runs/play").set_defaults(
        fn=list_games
    )

    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())

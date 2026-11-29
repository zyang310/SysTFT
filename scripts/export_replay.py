"""Export blinded round-by-round replays of finished games (systft/replay.py).

    python scripts/export_replay.py runs/check/arm_a/1010 runs/check/arm_s/1010 \
        --seed 7 --out blinded/ --key keys/blind-7.json
    python scripts/export_replay.py --key keys/blind-7.json --out blinded/

Each game folder becomes <out>/<id>.txt, with the arm, models, config and costs
hidden. The key file maps each ID to its folder, arm and seed; keep it away
from raters. With --key alone, the replays are written again from that key.
"""

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from systft import replay  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folders", nargs="*", help="game folders with trace.jsonl")
    parser.add_argument("--out", required=True, help="directory for <id>.txt replays")
    parser.add_argument(
        "--key", required=True, help="key file: written, or read if no folders"
    )
    parser.add_argument(
        "--seed", type=int, help="seed for the random IDs (with folders)"
    )
    parser.add_argument(
        "--allow-uneven",
        action="store_true",
        help="export games that record different sections (this can reveal the arm)",
    )
    parser.add_argument(
        "--no-plans",
        action="store_true",
        help="leave out the planner's plans, to blind arm S next to an agent arm",
    )
    args = parser.parse_args(argv)
    if args.folders:
        if args.seed is None:
            parser.error("--seed is required when folders are given")
        if Path(args.key).exists():
            parser.error(f"{args.key} exists; pass --key alone to re-export from it")
        missing = [
            f for f in args.folders if not (Path(f) / replay.RESULT_FILE).is_file()
        ]
        if missing:
            parser.error(f"no result.json in: {', '.join(missing)}")
        key = replay.assign_ids(args.folders, args.seed)
    else:
        key = replay.read_key(args.key)
    try:
        paths = replay.export(
            key,
            args.out,
            allow_uneven=args.allow_uneven,
            include_plans=not args.no_plans,
        )
    except ValueError as error:
        print(f"not exported: {error}", file=sys.stderr)
        return 1
    if args.folders:
        replay.write_key(key, args.key)
    print(f"wrote {len(paths)} replays to {args.out}; key in {args.key}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

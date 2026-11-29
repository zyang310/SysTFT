"""Round-by-round view of one game (D-52): board, shop, actions and plans.

    python scripts/show_game.py runs/check10/arm_a/149905
    python scripts/show_game.py runs/check10/arm_a/149905 --rounds 3-1 4-2

Reads the folder's trace.jsonl. Board snapshots are in games run after
D-52; older games show only their actions.
"""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path


def units(snapshot: dict, key: str) -> str:
    out = []
    for u in snapshot.get(key, []):
        stars = "*" * (u["star"] or 0)
        items = f" [{', '.join(u['items'])}]" if u["items"] else ""
        out.append(f"{u['name']}{stars}{items}")
    return ", ".join(out) or "-"


def show(folder: Path, only: set[str] | None) -> None:
    events = [json.loads(line) for line in (folder / "trace.jsonl").open()]
    result = json.loads((folder / "result.json").read_text())
    order, rounds = [], defaultdict(list)
    for e in events:
        if e["round"] not in rounds:
            order.append(e["round"])
        rounds[e["round"]].append(e)
    print(
        f"{folder}: placement {result.get('placement')}, "
        f"{result.get('rounds_played')} rounds, status {result.get('status')}"
    )
    for round_id in order:
        if only and round_id not in only:
            continue
        evs = rounds[round_id]
        start = next(
            (
                e["payload"]
                for e in evs
                if e["kind"] == "board" and e["payload"]["phase"] == "start"
            ),
            None,
        )
        end = next(
            (
                e["payload"]
                for e in evs
                if e["kind"] == "board" and e["payload"]["phase"] == "end"
            ),
            None,
        )
        print(f"\n== {round_id}")
        if start:
            print(
                f"  start  HP {start['hp']} · Gold {start['gold']} · Level "
                f"{start['level']} · streak {start['streak']}"
            )
            print(f"  shop   {', '.join(s or '(empty)' for s in start['shop'])}")
            print(f"  bench  {units(start, 'bench')}")
            if start["item_bag"]:
                print(f"  items  {', '.join(start['item_bag'])}")
        for e in evs:
            p = e["payload"]
            if e["kind"] == "decision":
                label = p.get("label", f"action {p['action']}")
                # The scripted seat (arm S) records labels with no confidence.
                note = (
                    f"  (confidence {p['confidence']:.2f})"
                    if p.get("confidence") is not None
                    else ""
                )
                print(f"  jev    {label}{note}")
            elif e["kind"] == "pick":
                print(
                    f"  pick   {p.get('kind')} -> {p.get('index')}"
                    f"{' (defaulted)' if p.get('defaulted') else ''}"
                )
            elif e["kind"] == "plan" and p.get("status") == "written":
                plan = p["plan"]
                print(
                    f"  plan   v{p['version']} (asked {p['based_on_round']}): carry "
                    f"{plan['carry']}; targets {', '.join(plan['target_units'])}"
                )
            elif e["kind"] == "trigger" and p.get("skipped"):
                print(f"  sol    skipped ({p.get('reason') or p.get('reasons')})")
        if end:
            print(f"  fought {units(end, 'board')}")
            print(f"  traits {', '.join(end['traits']) or '-'}")
            print(
                f"  after  HP {end['hp']} · Gold {end['gold']} · streak "
                f"{end['streak']} · opponents' HP "
                f"{sorted((o['hp'] for o in end['opponents']), reverse=True)}"
            )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--rounds", nargs="*", help="only these rounds, e.g. 3-1 3-2")
    args = parser.parse_args(argv)
    show(args.folder, set(args.rounds) if args.rounds else None)
    return 0


if __name__ == "__main__":
    sys.exit(main())

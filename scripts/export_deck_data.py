"""Export the numbers and the game-100005 board replay that the slide deck draws.

Reads only committed results and one held-out trace, so the deck never shows a
number that the writeup does not. Writes presentation/deck-data.json; then run
presentation/build_deck.py to inline it.

    python scripts/export_deck_data.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.build_figures import lobby_differences  # noqa: E402

RESULTS = ROOT / "docs" / "results"
TRACE = ROOT / "runs/knowledge-ablation-heldout/arm_k-full/100005/trace.jsonl"
RESULT = TRACE.with_name("result.json")
OUT = ROOT / "presentation" / "deck-data.json"

# The replay window: from the round before the checkpoint to "a few rounds later".
REPLAY_FROM, REPLAY_TO = "3-7", "4-5"
DEV_BASE, DEV_BUILD = "00-control", "05-trim-augments"
ARMS = ["k-full", "k-no-meta", "k-sim-only", "k-min", "k-no-primer", "s2"]


def round_key(label: str) -> tuple[int, int]:
    stage, step = label.split("-")
    return int(stage), int(step)


def dev_summary(arm: dict) -> dict:
    games = arm["games"]
    cost = arm["model_cost_usd"]
    return {
        "placements": list(arm["placements_by_seed"].values()),
        "mean": arm["mean_placement"],
        "cost": (cost["executor"] + cost["planner"]) / games,
        "wall_min": arm["wall_minutes_per_game"],
    }


def listed_team_games(arm: dict) -> list[int]:
    """Games whose plan at 4-5 matched a listed team (anything not 'Other (...)')."""
    dist = arm["comp_distribution"]
    listed = sum(n for name, n in dist.items() if not name.startswith("Other"))
    return [listed, sum(dist.values())]


def heldout_summary(heldout: dict) -> dict:
    arms = {}
    for key in ARMS:
        arm = heldout["arms"][key]
        entry = {
            "mean": arm["mean_placement"],
            "ci": arm["placement_ci95"],
            "n": arm["games"],
            "top4": arm["top4_rate"],
            # Whole-game wall time, the measure the writeup reports (8.8 min).
            "wall_min": arm["mean_wall_seconds"] / 60,
            "cost": arm.get("mean_total_cost_usd") or 0.0,
        }
        if key != "s2":
            usd = arm["model_cost_usd"]
            entry["sol_share"] = usd["planner"] / (usd["planner"] + usd["executor"])
            entry["max_cost"] = arm["max_total_cost_usd"]
            entry["hold_s"] = arm["plan_hold_seconds_per_game"]
            entry["missed"] = arm["missed_target_round_fraction"]
            entry["listed"] = listed_team_games(arm)
            entry["bounds"] = arm["all_seed_placement_bounds"]
        arms[key] = entry
    c = heldout["contrasts"]
    # Each row is one sheet version against the full sheet, named by what it removes.
    removed = {
        "primer": c["k-no-primer - k-full"],
        "popular teams": c["k-sim-only - k-full"],
        "popular teams and simulator table": c["k-no-meta - k-full"],
        "all three": c["k-min - k-full"],
    }
    return {
        "arms": arms,
        "vs_scripted": {
            k: c["k-full - s2"][k] for k in ("games", "mean_difference", "ci95")
        },
        "removed": {
            name: {k: v[k] for k in ("games", "mean_difference", "ci95")}
            for name, v in removed.items()
        },
    }


def lobby_summary(lobby: dict) -> dict:
    full = lobby["conditions"]["k-full"]
    return {
        "diffs": [d for _, d in lobby_differences(lobby["lobbies"])],
        "mean": lobby["placement"]["mean_difference"],
        "ci": lobby["placement"]["ci95"],
        "n": lobby["placement"]["n"],
        "seats": full["seats"],
        "fired": sum(
            1
            for game in lobby["lobbies"]
            if game["status"] == "ok"
            for seat in game["seats"]
            if seat["arm"] == "k-full" and seat.get("checkpoint_triggers", 0)
        ),
    }


def unit(u: dict) -> dict:
    out = {"name": u["name"], "star": u["star"], "items": u["items"]}
    if "hex" in u:
        out["hex"] = u["hex"]
    return out


def replay() -> dict:
    """Board snapshots, the checkpoint trigger and the plan switch, in trace order."""
    lo, hi = round_key(REPLAY_FROM), round_key(REPLAY_TO)
    events, triggers, carry, last = [], [], None, None
    for line in TRACE.read_text().splitlines():
        e = json.loads(line)
        kind, payload = e["kind"], e["payload"]
        if kind == "plan" and payload.get("status") == "written":
            carry = payload["plan"]["carry"]
        if kind == "trigger" and not payload.get("skipped"):
            triggers.append(
                {"round": e["round"], "checkpoint": bool(payload.get("carry_replan"))}
            )
        if not lo <= round_key(e["round"]) <= hi:
            continue
        if kind == "trigger" and payload.get("carry_replan"):
            events.append(
                {
                    "type": "checkpoint",
                    "round": e["round"],
                    "text": payload["carry_replan"],
                }
            )
        elif kind == "plan" and payload.get("status") == "written":
            events.append(
                {
                    "type": "plan",
                    "round": e["round"],
                    "carry": carry,
                    "version": payload["version"],
                }
            )
        elif kind == "board":
            frame = {
                "round": e["round"],
                "hp": payload["hp"],
                "gold": payload["gold"],
                "level": payload["level"],
                "board": [unit(u) for u in payload["board"]],
                "bench": [unit(u) for u in payload["bench"]],
            }
            key = json.dumps({k: frame[k] for k in ("hp", "level", "board", "bench")})
            if key != last:
                events.append({"type": "board", "carry": carry, **frame})
                last = key
    result = json.loads(RESULT.read_text())
    return {
        "seed": result["seed"],
        "placement": result["placement"],
        "rounds_played": result["rounds_played"],
        "triggers": triggers,
        "events": events,
    }


def main() -> None:
    dev = json.loads((RESULTS / "knowledge-dev.json").read_text())["pilot"]
    heldout = json.loads((RESULTS / "knowledge-heldout.json").read_text())
    lobby = json.loads((RESULTS / "lobby-checkpoint.json").read_text())
    data = {
        "dev": {
            "base": dev_summary(dev[DEV_BASE]),
            "build": dev_summary(dev[DEV_BUILD]),
        },
        "heldout": heldout_summary(heldout),
        "lobby": lobby_summary(lobby),
        "replay": replay(),
    }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(data, indent=1))
    n = sum(1 for e in data["replay"]["events"] if e["type"] == "board")
    print(
        f"wrote {OUT.relative_to(ROOT)} ({n} board frames, lobby checkpoint fired {data['lobby']['fired']})"
    )


if __name__ == "__main__":
    main()

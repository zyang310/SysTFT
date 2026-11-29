"""Summarize Arm A traces for dev seeds 1010–1019."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
DEV_SEEDS = range(1010, 1020)


def round_key(label: str) -> tuple[int, int]:
    stage, round_number = label.split("-")
    return int(stage), int(round_number)


_MOVE_TO_BOARD = re.compile(r"Move (.+?\*+) to board")


def placement_counts(events: list[dict]) -> tuple[int, int, int]:
    """Executor decisions, manual Select/Move decisions, and immediate reversals.

    A reversal is Move X to board, then AUTO_PLACE, then Select X, all in one
    round (D-70, D-71).
    """
    decisions = [
        (event["round"], event["payload"].get("label") or "")
        for event in events
        if event["kind"] == "decision" and event.get("agent") == "executor"
    ]
    manual = sum(label.startswith(("Select ", "Move ")) for _, label in decisions)
    reversals = 0
    windows = zip(decisions, decisions[1:], decisions[2:], strict=False)
    for (r1, a), (r2, b), (r3, c) in windows:  # sliding window of three
        move = _MOVE_TO_BOARD.match(a)
        reversals += bool(
            move
            and r1 == r2 == r3
            and b.startswith("AUTO_PLACE")
            and c.startswith(f"Select {move.group(1)}")
        )
    return len(decisions), manual, reversals


def summarize(folder: Path, seeds, components: set[str]) -> dict:
    placements = []
    lag = Counter()
    late = plans = attempts = removers = high_gold = rounds = loose = with_loose = 0
    missed_target = 0
    executor_fallbacks = executor_billing_fallbacks = 0
    all_fallbacks = network_fallbacks = 0
    decisions = manual = reversals = 0
    holds = holds_answered = 0
    hold_seconds = wall_seconds = 0.0
    failed, missing = [], []
    for seed in seeds:
        game = folder / str(seed)
        result_path = game / "result.json"
        if not result_path.is_file():
            missing.append(seed)
            continue
        result = json.loads(result_path.read_text())
        if result["status"] != "ok":
            failed.append(seed)
            continue
        placements.append(result["placement"])
        with (game / "trace.jsonl").open() as trace:
            events = [json.loads(line) for line in trace]
        round_labels = {event["round"] for event in events}
        round_labels.update(
            event["payload"]["recorded_round"]
            for event in events
            if event["kind"] == "plan" and event["payload"].get("status") == "written"
        )
        order = sorted(round_labels, key=round_key)
        ordinal = {label: index for index, label in enumerate(order)}
        counts = placement_counts(events)
        decisions, manual, reversals = (
            decisions + counts[0], manual + counts[1], reversals + counts[2]
        )
        times = [event["t_wall"] for event in events if "t_wall" in event]
        wall_seconds += max(times) - min(times) if times else 0.0
        decision = {}
        for event in events:
            round_id = event["round"]
            kind, payload = event["kind"], event["payload"]
            if kind == "hold":
                holds += 1
                holds_answered += bool(payload["plan_arrived"])
                hold_seconds += payload["seconds"]
            if kind == "model_call" and payload.get("outcome") == "fallback":
                all_fallbacks += 1
                network_fallbacks += "Errno" in payload.get("reason", "")
            if (
                kind == "board"
                and payload["phase"] == "end"
                and round_key(round_id)[0] >= 3
            ):
                rounds += 1
                high_gold += payload["gold"] >= 55
                count = sum(item in components for item in payload["item_bag"])
                loose += count
                with_loose += count >= 2
            elif kind == "plan":
                attempts += 1
                if payload.get("status") != "written":
                    continue
                plans += 1
                late += payload["late"]
                based = payload["based_on_round"]
                recorded = payload["recorded_round"]
                target = payload.get("target_round", based)
                closed = payload.get(
                    "phase_closed", payload["late"] and recorded == based
                )
                lag[ordinal[recorded] - ordinal[based]] += 1
                missed_target += (
                    round_key(recorded) > round_key(target)
                    or recorded == target
                    and closed
                )
            elif kind == "decision":
                decision[round_id] = payload
            elif kind == "model_call" and event.get("agent") == "executor":
                if payload.get("outcome") == "fallback":
                    executor_fallbacks += 1
                    executor_billing_fallbacks += "HTTP 402" in payload.get("reason", "")
            elif kind == "action":
                pick = decision.pop(round_id, {})
                indices = payload.get("indices", [])[: payload.get("applied", 0)]
                if (
                    payload.get("status", "applied") == "applied"
                    and not payload.get("late")
                    and not payload.get("illegal")
                    and pick.get("action") in indices
                    and pick.get("label", "")
                    .casefold()
                    .startswith(
                        ("equip item remover on ", "equip golden item remover on ")
                    )
                ):
                    removers += 1
    games = len(placements)
    return {
        "games": games,
        "missing_seeds": missing,
        "failed_seeds": failed,
        "mean_placement": mean(placements) if games else None,
        "top4_rate": mean(p <= 4 for p in placements) if games else None,
        "stage3_plus_round_end_snapshots": rounds,
        "stage3_plus_rounds_with_55g_or_more": high_gold / rounds if rounds else None,
        "stage3_plus_mean_loose_components": loose / rounds if rounds else None,
        "stage3_plus_rounds_with_2_or_more_components": with_loose / rounds
        if rounds
        else None,
        "item_remover_equips": removers,
        "executor_fallbacks": executor_fallbacks,
        "executor_billing_fallbacks": executor_billing_fallbacks,
        "plans_per_game": plans / games if games else None,
        "plan_attempts_per_game": attempts / games if games else None,
        "late_plan_fraction": late / plans if plans else None,
        "missed_target_round_fraction": missed_target / plans if plans else None,
        "plan_lag_rounds": dict(sorted(lag.items())),
        "all_model_fallbacks": all_fallbacks,
        "network_fallbacks": network_fallbacks,
        "executor_decisions": decisions,
        "manual_placement_decisions": manual,
        "manual_placement_share": manual / decisions if decisions else None,
        "immediate_reversals": reversals,
        "plan_holds": holds,
        "plan_holds_answered": holds_answered,
        "plan_hold_seconds_per_game": round(hold_seconds / games, 3) if games else None,
        "wall_minutes_per_game": round(wall_seconds / 60 / games, 3) if games else None,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "folders", nargs="+", type=Path, help="Run directories containing seed folders"
    )
    parser.add_argument(
        "--seeds", nargs="+", type=int, choices=DEV_SEEDS, default=DEV_SEEDS
    )
    args = parser.parse_args(argv)
    items = json.loads((ROOT / "data" / "items.json").read_text())
    components = {item["display_name"] for item in items if item["is_component"]}
    print(
        json.dumps(
            {
                str(folder): summarize(
                    folder, tuple(dict.fromkeys(args.seeds)), components
                )
                for folder in args.folders
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

"""Analyze the checkpoint study, using each completed lobby as one observation."""

import argparse
import json
import sys
import tomllib
from collections import Counter
from datetime import datetime
from io import BytesIO
from math import fsum
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.analyze import bootstrap_ci  # noqa: E402
from scripts.analyze_harness import plan_at, round_key  # noqa: E402
from systft.tracing import PRICING_FILE, TOKEN_FIELDS, call_cost  # noqa: E402

FULL, CONTROL = "k-full", "k-no-checkpoint"
ARMS = (FULL, CONTROL)
ROLES = ("executor", "planner")
PRICES = tomllib.loads(PRICING_FILE.read_text(encoding="utf-8"))["models"]
LISTED_CARRIES = {
    comp["carry"]
    for comp in tomllib.loads((ROOT / "prompts/meta_comps.toml").read_text())["comp"]
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def trace_events(stream):
    """Read flushed events only. Leave a partial final line for the live meter."""
    while line := stream.readline():
        if not line.endswith(b"\n"):
            stream.seek(-len(line), 1)
            break
        yield json.loads(line)


def average(values):
    values = [value for value in values if value is not None]
    return mean(values) if values else None


def usage(events):
    costs = {role: [] for role in ROLES}
    tokens = {role: Counter() for role in ROLES}
    outcomes = {role: Counter() for role in ROLES}
    resolved = {role: set() for role in ROLES}
    for event in events:
        if event["kind"] != "model_call":
            continue
        data = event["payload"]
        role, outcome = data["role"], data["outcome"]
        outcomes[role][outcome] += 1
        if data.get("model_resolved"):
            resolved[role].add(data["model_resolved"])
        if outcome == "fallback":
            continue  # The failed API attempt has its own record.
        costs[role].append(call_cost(data, PRICES))
        tokens[role].update({key: data.get(key, 0) for key in TOKEN_FIELDS})
    return {
        role: {
            "cost_usd": None if None in costs[role] else fsum(costs[role]),
            "tokens": dict(tokens[role]),
            "outcomes": dict(outcomes[role]),
            "resolved_models": sorted(resolved[role]),
        }
        for role in ROLES
    }


def aggregate_usage(seats):
    result = {}
    for role in ROLES:
        rows = [seat["usage"][role] for seat in seats if seat["trace_present"]]
        costs = [row["cost_usd"] for row in rows]
        tokens, outcomes = Counter(), Counter()
        for row in rows:
            tokens.update(row["tokens"])
            outcomes.update(row["outcomes"])
        cost = None if None in costs else fsum(costs)
        result[role] = {
            "seats_with_traces": len(rows),
            "cost_usd": cost,
            "cost_usd_per_seat": cost / len(rows)
            if rows and cost is not None
            else None,
            "tokens": dict(tokens),
            "tokens_per_seat": {
                key: count / len(rows) for key, count in tokens.items()
            },
            "outcomes": dict(outcomes),
            "resolved_models": sorted(
                {m for row in rows for m in row["resolved_models"]}
            ),
        }
    return result


def upgraded(carry, units):
    return any(unit["name"] == carry and (unit.get("star") or 0) >= 2 for unit in units)


def missed_target(plan):
    target, recorded = plan["target_round"], plan["recorded_round"]
    return round_key(recorded) > round_key(target) or (
        recorded == target and plan["phase_closed"]
    )


def mechanisms(events):
    plans, ends, holds = [], {}, Counter()
    targets, queued_same_round = set(), set()
    stage_trigger = pivot = response = opening = opening_carry = None
    hold_seconds = 0.0
    for event in events:
        label, kind, data = event["round"], event["kind"], event["payload"]
        if kind == "board":
            if label == "4-1" and data["phase"] == "start":
                opening = data
            if data["phase"] == "end":
                ends[label] = data
        elif kind == "hold":
            holds[label] += 1
            hold_seconds += data["seconds"]
        elif kind == "trigger":
            reasons, target = data["reasons"], data["target_round"]
            if (
                target == label
                and data["queued"]
                and target in targets
                and "replan" in reasons
            ):
                queued_same_round.add(label)
            targets.add(target)
            if target == "4-1" and "stage_start" in reasons:
                stage_trigger = event
                opening_carry = plans[-1][1].get("carry") if plans else None
                if "carry_pivot" in reasons:
                    pivot = event
        elif kind == "plan" and data["status"] in {"written", "error"}:
            if data["status"] == "written":
                plans.append((data, data["plan"]))
            if stage_trigger and response is None and data["target_round"] == "4-1":
                response = event

    before, after = ends.get("4-1", {}), ends.get("4-5", {})
    old = plan_at(plans, "4-1").get("carry")
    new = plan_at(plans, "4-5").get("carry")
    comparable = bool(before.get("board") and after.get("board") and old and new)
    persistent = None
    if comparable:
        persistent = (
            old == new
            and old in LISTED_CARRIES
            and not any(
                upgraded(old, state["board"] + state["bench"])
                for state in (before, after)
            )
        )
    reply = (
        response["payload"]
        if response and response["payload"]["status"] == "written"
        else {}
    )
    reply_carry = reply.get("plan", {}).get("carry")
    changed_at_4_1 = bool(
        opening_carry
        and reply_carry
        and opening_carry != reply_carry
        and not missed_target(reply)
    )
    double_holds = {label for label in holds if holds[label] >= 2}
    return {
        "opening_carry": opening_carry,
        "opening_board": (
            [unit["name"] for unit in opening["board"]] if opening is not None else None
        ),
        "checkpoint_triggers": sum(
            event["kind"] == "trigger"
            and "carry_pivot" in event["payload"].get("reasons", ())
            for event in events
        ),
        "checkpoint": {
            "trigger": pivot,
            "response": response,
            "response_carry": reply_carry,
            "changed_at_4_1": changed_at_4_1,
        }
        if pivot
        else None,
        "stage_carry_changed_at_4_1": changed_at_4_1,
        "carry_hit_4_5": (
            upgraded(new, after["board"])
            if new and after and (after["board"] or after.get("hp") != 0)
            else None
        ),
        "persistent_unupgraded": persistent,
        "hp_4_2": ends.get("4-2", {}).get("hp"),
        "level_4_2": ends.get("4-2", {}).get("level"),
        "level_4_5": after.get("level"),
        "written_plans": len(plans),
        "plans_missed_target": sum(missed_target(plan) for plan, _ in plans),
        "held_rounds": len(holds),
        "rounds_held_twice": len(double_holds),
        "bug23_rounds": len(double_holds & queued_same_round),
        "hold_seconds": hold_seconds,
    }


def add_contesting(seats):
    for seat in seats:
        carry = seat["opening_carry"]
        peers = [other for other in seats if other is not seat]
        planned = [
            other["seat"]
            for other in peers
            if carry and other["opening_carry"] == carry
        ]
        fielded = [
            other["seat"]
            for other in peers
            if carry and carry in (other["opening_board"] or ())
        ]
        seat["contesting"] = {
            "planned": planned,
            "fielded": fielded,
            "either": len(set(planned + fielded)) if carry else None,
        }


def difference(seats):
    values = [
        average(seat["placement"] for seat in seats if seat["arm"] == arm)
        for arm in ARMS
    ]
    return values[0] - values[1] if None not in values else None


def read_lobby(folder, attempt):
    summary = read_json(folder / "lobby.json")
    seed = summary.get("seed", int(folder.name))
    arm = summary.get("arm", folder.parent.name.removeprefix("arm_"))
    pattern = (FULL, CONTROL) if arm.endswith("_even") else (CONTROL, FULL)
    expected = {index: pattern[index % 2] for index in range(8)}
    rows = {row["seat"]: row for row in summary.get("seats", [])}
    seats, starts, ends, errors = [], [], [], []
    for index, condition in expected.items():
        path = folder / f"seat{index}"
        result = read_json(path / "result.json")
        row = rows.get(index, {})
        trace = path / "trace.jsonl"
        with trace.open("rb") if trace.is_file() else BytesIO() as stream:
            events = list(trace_events(stream))
        if result.get("error"):
            errors.append(result["error"])
        if result.get("started_at") and result.get("ended_at"):
            starts.append(datetime.fromisoformat(result["started_at"]))
            ends.append(datetime.fromisoformat(result["ended_at"]))
        ok = (
            row.get("status") == result.get("status") == "ok"
            and result.get("seed") == seed
            and row.get("arm") == result.get("arm") == condition
            and result.get("seat") == index
            and result.get("placement") == row.get("placement")
            and result.get("clock") == "wall"
            and trace.is_file()
            and (path / "ledger.md").is_file()
        )
        seats.append(
            {
                "seat": index,
                "arm": condition,
                "status": "ok" if ok else "failed",
                "placement": row.get("placement"),
                "error": result.get("error"),
                "trace_present": trace.is_file(),
                "usage": usage(events),
                **mechanisms(events),
            }
        )
    ok = (
        summary.get("status") == "ok"
        and attempt.get("status", "ok") == "ok"
        and set(rows) == set(expected)
        and all(seat["status"] == "ok" for seat in seats)
        and {seat["placement"] for seat in seats} == set(range(1, 9))
        and not any(
            seat["checkpoint_triggers"] for seat in seats if seat["arm"] == CONTROL
        )
    )
    add_contesting(seats)
    return {
        "seed": seed,
        "arm": arm,
        "status": "ok" if ok else "failed",
        "wall_minutes": attempt.get(
            "wall_minutes",
            (max(ends) - min(starts)).total_seconds() / 60 if starts else None,
        ),
        "error": attempt.get("error") or (errors[0] if errors else None),
        "seats": seats,
        "difference": difference(seats) if ok else None,
        "usage": aggregate_usage(seats),
    }


def contrast(values):
    values = [value for value in values if value is not None]
    return {
        "n": len(values),
        "mean_difference": average(values),
        "ci95": bootstrap_ci(values, 10_000),
        "k_full_wins": sum(value < 0 for value in values),
        "k_no_checkpoint_wins": sum(value > 0 for value in values),
        "ties": values.count(0),
    }


def contesting_summary(lobbies):
    groups = {}
    by_lobby = {}
    for label, contested in (("uncontested", False), ("contested", True)):
        by_lobby[label] = {}
        seats_by_arm = {arm: [] for arm in ARMS}
        for lobby in lobbies:
            seats = [
                s
                for s in lobby["seats"]
                if s["contesting"]["either"] is not None
                and (s["contesting"]["either"] > 0) == contested
            ]
            by_lobby[label][lobby["seed"]] = difference(seats)
            for seat in seats:
                seats_by_arm[seat["arm"]].append(seat)
        groups[label] = {
            "placement": contrast(by_lobby[label].values()),
            "conditions": {
                arm: {
                    "seats": len(seats),
                    "mean_placement": average(s["placement"] for s in seats),
                    "mean_other_seats": average(
                        s["contesting"]["either"] for s in seats
                    ),
                    "checkpoint_triggers": sum(s["checkpoint_triggers"] for s in seats),
                }
                for arm, seats in seats_by_arm.items()
            },
        }
    groups["interaction"] = contrast(
        [
            contested - uncontested
            for seed, contested in by_lobby["contested"].items()
            if contested is not None
            and (uncontested := by_lobby["uncontested"][seed]) is not None
        ]
    )
    return groups


def condition_summary(seats, attempted):
    result = {
        "seats": len(seats),
        "mean_placement": average(seat["placement"] for seat in seats),
        "usage": aggregate_usage(attempted),
    }
    for key in (
        "checkpoint_triggers",
        "stage_carry_changed_at_4_1",
        "written_plans",
        "plans_missed_target",
        "held_rounds",
        "rounds_held_twice",
        "bug23_rounds",
        "hold_seconds",
    ):
        result[key] = sum(seat[key] for seat in seats)
    result["checkpoint_changes_at_4_1"] = sum(
        bool(seat["checkpoint"] and seat["checkpoint"]["changed_at_4_1"])
        for seat in seats
    )
    for key in ("carry_hit_4_5", "persistent_unupgraded"):
        values = [seat[key] for seat in seats if seat[key] is not None]
        result[key] = {"count": sum(values), "eligible": len(values)}
    for key in ("hp_4_2", "level_4_2", "level_4_5"):
        result[f"mean_{key}"] = average(seat[key] for seat in seats)
        result[f"n_{key}"] = sum(seat[key] is not None for seat in seats)
    return result


def collect(run):
    status = read_json(run / "run-status.json")
    attempts = {(row["arm"], row["seed"]): row for row in status.get("attempts", [])}
    for folder in run.glob("arm_lobby_checkpoint_*/*"):
        if folder.is_dir() and folder.name.isdigit():
            attempts.setdefault(
                (folder.parent.name.removeprefix("arm_"), int(folder.name)), {}
            )
    lobbies = [
        read_lobby(run / f"arm_{arm}" / str(seed), attempt)
        for (arm, seed), attempt in sorted(
            attempts.items(), key=lambda item: item[0][1]
        )
    ]
    complete = [lobby for lobby in lobbies if lobby["status"] == "ok"]
    completed_seats = [seat for lobby in complete for seat in lobby["seats"]]
    all_seats = [seat for lobby in lobbies for seat in lobby["seats"]]
    examples = [
        {"seed": lobby["seed"], "lobby_arm": lobby["arm"], **seat}
        for lobby in complete
        for seat in lobby["seats"]
        if seat["checkpoint"] and seat["contesting"]["either"]
    ]
    return {
        "study": read_json(run / "study.json"),
        "lobbies": lobbies,
        "placement": contrast(lobby["difference"] for lobby in complete),
        "conditions": {
            arm: condition_summary(
                [seat for seat in completed_seats if seat["arm"] == arm],
                [seat for seat in all_seats if seat["arm"] == arm],
            )
            for arm in ARMS
        },
        "usage": aggregate_usage(all_seats),
        "contesting": contesting_summary(complete),
        "contested_checkpoint_example": max(
            examples,
            key=lambda seat: seat["checkpoint"]["changed_at_4_1"],
            default=None,
        ),
        "run_status": status,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = json.dumps(collect(args.run), indent=2) + "\n"
    if args.output:
        args.output.write_text(report, encoding="utf-8")
    else:
        print(report, end="")


if __name__ == "__main__":
    main()

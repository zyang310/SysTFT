"""Summarize Arm A traces for dev seeds 1010–1019."""

import argparse
import json
import re
import tomllib
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parents[1]
DEV_SEEDS = range(1010, 1020)
CHECKPOINTS = ("4-1", "4-2", "4-5")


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


def ledger_plans(path: Path) -> dict:
    """Recover plan fields for traces that wrote only journal entries."""
    if not path.is_file():
        return {}
    history = path.read_text(encoding="utf-8").partition("\n## Plan history\n")[2]
    plans = {}
    sections = re.split(r"(?m)^Version (\d+) · .*\n", history)[1:]
    for version, block in zip(sections[::2], sections[1::2], strict=True):
        fields = dict(
            re.findall(r"(?m)^- (Carry|Target units|Level targets) · (.+)$", block)
        )
        carry = fields.get("Carry", "None")
        plans[int(version)] = {
            "carry": carry if carry != "None" else None,
            "target_units": fields.get("Target units", "").split(", "),
            "level_targets": {
                label: int(level)
                for label, level in re.findall(
                    r"(\d+-\d+) → (\d+)", fields.get("Level targets", "")
                )
            },
        }
    return plans


def plan_at(plans: list[tuple[dict, dict]], label: str) -> dict:
    now = round_key(label)
    for entry, plan in reversed(plans):
        recorded = round_key(entry["recorded_round"])
        closed = entry.get(
            "phase_closed",
            entry["late"] and entry["recorded_round"] == entry["based_on_round"],
        )
        if recorded < now or recorded == now and not closed:
            return plan
    return {}


def comp_label(plan: dict, lineups: list[dict]) -> str:
    """Identify the closest named lineup by carry and unit overlap."""
    carry = plan.get("carry")
    if not carry:
        return "No planned carry"
    targets = set(plan.get("target_units", ())) - {carry}
    candidates = sorted(
        (
            (len(targets.intersection(comp["units"])), comp["name"])
            for comp in lineups
            if comp["carry"] == carry
        ),
        reverse=True,
    )
    if candidates and candidates[0][0] >= 2:
        overlap, name = candidates[0]
        if len(candidates) == 1 or overlap > candidates[1][0]:
            return name
    return f"Other ({carry})"


def summarize(folder: Path, seeds, components: set[str]) -> dict:
    placements = {}
    checkpoints = {label: defaultdict(list) for label in CHECKPOINTS}
    eligible = hits = pivots = pivot_triggers = 0
    distinct_carries = []
    comps = Counter()
    carry_games = Counter()
    token_totals = defaultdict(Counter)
    costs = defaultdict(list)
    full_plan_latencies, full_plan_inputs = [], []
    lineups = tomllib.loads((ROOT / "prompts/meta_comps.toml").read_text())["comp"]
    lag = Counter()
    late = plans = attempts = removers = high_gold = rounds = loose = with_loose = 0
    missed_target = 0
    executor_fallbacks = executor_billing_fallbacks = 0
    all_fallbacks = network_fallbacks = 0
    decisions = manual = reversals = component_equips = 0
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
        placements[seed] = result["placement"]
        usage = result.get("summary", {})
        for role, tokens in usage.get("tokens", {}).items():
            token_totals[role].update(tokens)
        for role, cost in usage.get("cost_usd", {}).items():
            costs[role].append(cost)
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
            decisions + counts[0],
            manual + counts[1],
            reversals + counts[2],
        )
        times = [event["t_wall"] for event in events if "t_wall" in event]
        wall_seconds += max(times) - min(times) if times else 0.0
        decision = {}
        written = []
        legacy = None
        boards = {}
        for event in events:
            round_id = event["round"]
            kind, payload = event["kind"], event["payload"]
            if kind == "hold":
                holds += 1
                holds_answered += bool(payload["plan_arrived"])
                hold_seconds += payload["seconds"]
            if kind == "trigger" and "carry_pivot" in payload.get("reasons", ()):
                pivot_triggers += 1
            if kind == "model_call" and payload.get("outcome") == "fallback":
                all_fallbacks += 1
                network_fallbacks += "Errno" in payload.get("reason", "")
            if (
                kind == "model_call"
                and payload.get("schema_name") == "plan"
                and event.get("agent") == "planner"
                and payload["outcome"] == "ok"
            ):
                full_plan_latencies.append(payload["latency_s"])
                full_plan_inputs.append(
                    sum(
                        payload.get(k, 0)
                        for k in (
                            "tokens_in",
                            "tokens_cache_read",
                            "tokens_cache_write",
                        )
                    )
                )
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
                boards[round_id] = payload
            elif kind == "plan":
                attempts += 1
                if payload.get("status") != "written":
                    continue
                plans += 1
                late += payload["late"]
                plan = payload.get("plan")
                if plan is None:
                    if legacy is None:
                        legacy = ledger_plans(game / "ledger.md")
                    plan = legacy.get(payload.get("version"))
                if plan is not None:
                    written.append((payload, plan))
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
                    executor_billing_fallbacks += "HTTP 402" in payload.get(
                        "reason", ""
                    )
            elif kind == "action":
                pick = decision.pop(round_id, {})
                indices = payload.get("indices", [])[: payload.get("applied", 0)]
                if (
                    payload.get("status", "applied") == "applied"
                    and not payload.get("late")
                    and not payload.get("illegal")
                    and pick.get("action") in indices
                ):
                    label = pick.get("label", "").casefold()
                    removers += label.startswith(
                        ("equip item remover on ", "equip golden item remover on ")
                    )
                    component_equips += pick.get("reason") == "loose_component"

        if written:
            carries = [plan["carry"] for _, plan in written if plan.get("carry")]
            unique = set(carries)
            carry_games.update(unique)
            distinct_carries.append(len(unique))
            pivots += sum(a != b for a, b in zip(carries, carries[1:], strict=False))
            comp_round = min(
                max(boards, key=round_key, default="4-5"), "4-5", key=round_key
            )
            comps[comp_label(plan_at(written, comp_round), lineups)] += 1
        for label in CHECKPOINTS:
            if label not in boards:
                continue
            state = boards[label]
            board = state.get("board", [])
            plan = plan_at(written, label)
            checkpoint = checkpoints[label]
            checkpoint["snapshots"].append(1)
            for field in ("level", "hp"):
                if state.get(field) is not None:
                    checkpoint[field].append(state[field])
            targets = plan.get("level_targets", {})
            arrived = [r for r in targets if round_key(r) <= round_key(label)]
            if arrived:
                checkpoint["planned_level"].append(targets[max(arrived, key=round_key)])
            # Elimination clears the board, so the post-fight loadout is missing.
            if not board and state.get("hp") == 0:
                continue
            checkpoint["items_on_board"].append(
                sum(len(u.get("items", ())) for u in board)
            )
            checkpoint["loose_components"].append(
                sum(i in components for i in state["item_bag"])
            )
            if label == "4-5" and (carry := plan.get("carry")):
                eligible += 1
                hits += any(
                    unit["name"] == carry and (unit.get("star") or 0) >= 2
                    for unit in board
                )
    games = len(placements)
    round_metrics = {}
    for label, counts in checkpoints.items():
        round_metrics[label] = {
            "snapshots": len(counts["snapshots"]),
            **{
                f"mean_{key}": mean(counts[key]) if counts[key] else None
                for key in (
                    "level",
                    "hp",
                    "planned_level",
                    "items_on_board",
                    "loose_components",
                )
            },
        }
    return {
        "games": games,
        "missing_seeds": missing,
        "failed_seeds": failed,
        "mean_placement": mean(placements.values()) if games else None,
        "placements_by_seed": placements,
        "top4_rate": mean(p <= 4 for p in placements.values()) if games else None,
        "carry_hits_4_5": hits,
        "carry_eligible_games_4_5": eligible,
        "carry_hit_rate_4_5": hits / eligible if eligible else None,
        "pivot_count": pivots,
        "pivot_triggers": pivot_triggers,
        "mean_distinct_carries": mean(distinct_carries) if distinct_carries else None,
        "games_by_ever_planned_carry": dict(sorted(carry_games.items())),
        "comp_distribution": dict(comps.most_common()),
        "round_metrics": round_metrics,
        "stage3_plus_round_end_snapshots": rounds,
        "stage3_plus_rounds_with_55g_or_more": high_gold / rounds if rounds else None,
        "stage3_plus_mean_loose_components": loose / rounds if rounds else None,
        "stage3_plus_rounds_with_2_or_more_components": with_loose / rounds
        if rounds
        else None,
        "item_remover_equips": removers,
        "forced_component_equips": component_equips,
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
        "model_tokens": token_totals,
        "model_cost_usd": {
            role: round(sum(values), 8) if None not in values else None
            for role, values in costs.items()
        },
        "full_plan_calls_tagged": len(full_plan_latencies),
        "full_plan_median_latency_s": median(full_plan_latencies)
        if full_plan_latencies
        else None,
        "full_plan_mean_input_tokens": mean(full_plan_inputs)
        if full_plan_inputs
        else None,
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

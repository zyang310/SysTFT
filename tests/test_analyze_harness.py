"""scripts/analyze_harness.py: placement, timing and executor-behaviour counts."""

import importlib.util
import json
from pathlib import Path

from scripts.analyze_knowledge import paired

REPO_ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "analyze_harness", REPO_ROOT / "scripts" / "analyze_harness.py"
)
analyze_harness = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(analyze_harness)


def _event(round_id, kind, payload, agent="executor", t=None):
    event = {"round": round_id, "kind": kind, "agent": agent, "payload": payload}
    return event if t is None else {**event, "t_wall": t}


def _decision(round_id, label, t=None):
    return _event(round_id, "decision", {"action": 0, "label": label}, t=t)


def test_summary_counts_reversals_manual_moves_holds_and_fallbacks(tmp_path):
    game = tmp_path / "1010"
    game.mkdir()
    events = [
        _decision("2-1", "Buy Ashe (1g) from shop slot 0", t=100.0),
        _decision("2-1", "Move LeBlanc* to board (-1,4), swapping with Rakan**"),
        _decision("2-1", "AUTO_PLACE"),
        _decision("2-1", "Select LeBlanc* on bench 5 to move it"),
        _decision("2-2", "Move Ashe* to board (0,4)"),
        _decision("2-2", "AUTO_PLACE — first move fields Rakan* at (1,4)"),
        _decision(
            "2-3", "Select Ashe* on bench 1 to move it"
        ),  # other round: no reversal
        _event("2-2", "hold", {"seconds": 12.5, "plan_arrived": True}, agent="planner"),
        _event("2-3", "hold", {"seconds": 4.0, "plan_arrived": False}, agent="planner"),
        _event(
            "2-3",
            "model_call",
            {"role": "planner", "outcome": "fallback", "reason": "[Errno 8] nodename"},
            agent="planner",
            t=160.0,
        ),
    ]
    (game / "trace.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n")
    (game / "result.json").write_text(json.dumps({"status": "ok", "placement": 3}))

    summary = analyze_harness.summarize(tmp_path, (1010,), set())

    assert summary["executor_decisions"] == 7
    assert summary["manual_placement_decisions"] == 4
    assert summary["immediate_reversals"] == 1
    assert summary["plan_holds"] == 2
    assert summary["plan_holds_answered"] == 1
    assert summary["plan_hold_seconds_per_game"] == 16.5
    assert summary["all_model_fallbacks"] == 1
    assert summary["network_fallbacks"] == 1
    assert summary["wall_minutes_per_game"] == 1.0


def test_summary_matches_the_4_5_end_board_to_the_plan_that_could_act(tmp_path):
    game = tmp_path / "1010"
    game.mkdir()
    events = []
    for version, recorded, carry, targets, closed in [
        (1, "3-2", "Brambleback", ["Krug", "Pebbles"], False),
        (2, "4-1", "Ashe", ["Sivir", "Akali", "Lux"], False),
        (3, "4-2", "Ashe", ["Sivir", "Akali", "Lux"], False),
        (4, "4-5", "Brambleback", ["Krug", "Pebbles"], True),
    ]:
        events.append(
            _event(
                recorded,
                "plan",
                {
                    "status": "written",
                    "version": version,
                    "late": closed,
                    "phase_closed": closed,
                    "based_on_round": recorded,
                    "recorded_round": recorded,
                    "plan": {
                        "carry": carry,
                        "target_units": targets,
                        "level_targets": {"4-2": 8},
                    },
                },
                agent="planner",
            )
        )
    for round_id, level, bag in [
        ("4-1", 7, ["Bow", "Cloak"]),
        ("4-2", 7, []),
        ("4-5", 8, ["Bow", "Remover"]),
    ]:
        events.append(
            _event(
                round_id,
                "board",
                {
                    "phase": "end",
                    "level": level,
                    "hp": 51,
                    "gold": 10,
                    "item_bag": bag,
                    "board": [{"name": "Ashe", "star": 2, "items": ["Shiv", "Cloak"]}],
                },
            )
        )
    (game / "trace.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n")
    (game / "result.json").write_text(json.dumps({"status": "ok", "placement": 3}))

    summary = analyze_harness.summarize(tmp_path, (1010,), {"Bow", "Cloak"})

    assert summary["carry_hit_rate_4_5"] == 1
    assert summary["carry_eligible_games_4_5"] == 1
    assert summary["pivot_count"] == 2
    assert summary["mean_distinct_carries"] == 2
    assert summary["comp_distribution"] == {"Inferno Ashe": 1}
    assert summary["round_metrics"]["4-1"]["mean_loose_components"] == 2
    assert summary["round_metrics"]["4-2"]["mean_level"] == 7
    assert summary["round_metrics"]["4-2"]["mean_planned_level"] == 8
    assert summary["round_metrics"]["4-5"]["mean_level"] == 8
    assert summary["round_metrics"]["4-5"]["mean_items_on_board"] == 2
    assert summary["round_metrics"]["4-5"]["mean_loose_components"] == 1


def test_knowledge_contrast_pairs_by_seed_and_excludes_unmatched_runs():
    trial = {100002: 1, 100001: 4, 100004: 8}
    anchor = {100001: 2, 100003: 5, 100002: 3}

    stats = paired(trial, anchor)

    assert stats["games"] == 2
    assert stats["differences_by_seed"] == {100001: 2, 100002: -2}
    assert stats["mean_difference"] == 0
    assert stats["ci95"] == (-2, 2)

"""scripts/analyze_harness.py: placement, timing and executor-behaviour counts."""

import importlib.util
import json
from pathlib import Path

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
        _decision("2-3", "Select Ashe* on bench 1 to move it"),  # other round: no reversal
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

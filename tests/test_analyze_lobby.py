import json
from pathlib import Path

from scripts.analyze import bootstrap_ci
from scripts.analyze_lobby import collect


def event(kind, label, **payload):
    agent = "executor" if kind == "model_call" else "planner"
    return {"kind": kind, "round": label, "agent": agent, "payload": payload}


def plan(label, carry, *, target=None, recorded=None, closed=False):
    return event(
        "plan",
        label,
        status="written",
        plan={"carry": carry},
        target_round=target or label,
        recorded_round=recorded or label,
        based_on_round=label,
        late=closed,
        phase_closed=closed,
    )


def board(label, name, star, *, phase="end", hp=50, level=8, bench=None):
    return event(
        "board",
        label,
        phase=phase,
        hp=hp,
        level=level,
        board=[{"name": name, "star": star}],
        bench=bench or [],
    )


def model(outcome, **extra):
    return event(
        "model_call",
        "4-1",
        role="executor",
        model="jev-1.14.0",
        outcome=outcome,
        tokens_in=100,
        tokens_out=10,
        tokens_cache_read=5,
        tokens_cache_write=0,
        usd_reported=0.01,
        **extra,
    )


def seat_events(seat, full):
    carry = "Kayle" if seat in (0, 1, 2) else "Ashe"
    field = "Kayle" if seat == 3 else carry
    events = [
        plan("3-1", carry),
        event(
            "trigger",
            "3-7",
            target_round="4-1",
            phase="combat",
            queued=False,
            reasons=["stage_start", "carry_pivot"] if full else ["stage_start"],
            **({"carry_replan": "Carry is only 1-star"} if full else {}),
        ),
        board("4-1", field, 1, phase="start"),
    ]
    if seat == 0:
        events += [
            event(
                "trigger", "4-1", target_round="4-1", queued=True, reasons=["replan"]
            ),
            plan("3-7", "Ashe", target="4-1", recorded="4-1"),
            event("hold", "4-1", seconds=15, plan_arrived=True),
            event("hold", "4-1", seconds=11, plan_arrived=False),
            plan("4-1", "Ashe", target="4-1", recorded="4-2"),
            model("fallback", reason="no parsed answer"),
            model("timeout"),
        ]
    events += [
        model("ok"),
        board("4-1", field, 1),
        board("4-2", field, 1, hp=40 + seat, level=7),
        board(
            "4-5",
            "Ashe" if seat == 0 else field,
            2 if seat == 0 else 1,
            bench=[{"name": "Ashe", "star": 2}] if seat == 4 else [],
        ),
    ]
    return events


def write_lobby(run, seed, placements=None):
    pattern = "even" if seed % 2 == 0 else "odd"
    arm = f"lobby_checkpoint_{pattern}"
    folder = run / f"arm_{arm}" / str(seed)
    seats = []
    for seat in range(8):
        full = seat % 2 == seed % 2
        status = "ok" if placements is not None else "failed"
        row = {
            "seat": seat,
            "arm": "k-full" if full else "k-no-checkpoint",
            "placement": placements[seat] if placements else None,
            "status": status,
        }
        seats.append(row)
        if placements is None and seat != 0:
            continue
        dest = folder / f"seat{seat}"
        dest.mkdir(parents=True)
        result = {
            **row,
            "seed": seed,
            "clock": "wall",
            "started_at": "2026-11-30T18:00:00+00:00",
            "ended_at": "2026-11-30T18:10:00+00:00",
        }
        (dest / "result.json").write_text(json.dumps(result))
        (dest / "ledger.md").write_text("# Ledger\n")
        events = seat_events(seat, full) if placements else [model("ok")]
        (dest / "trace.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    (folder / "lobby.json").write_text(
        json.dumps(
            {
                "arm": arm,
                "seed": seed,
                "status": status,
                "seats": seats,
            }
        )
    )
    return folder


def test_lobby_bootstrap_and_failed_attempt_spend(tmp_path):
    write_lobby(tmp_path, 200000, [1, 5, 2, 6, 3, 7, 4, 8])
    write_lobby(tmp_path, 200001, list(range(1, 9)))
    write_lobby(tmp_path, 200002)
    report = collect(tmp_path)

    assert report["placement"] == {
        "n": 2,
        "mean_difference": -1.5,
        "ci95": bootstrap_ci([-4, 1], 10_000),
        "k_full_wins": 1,
        "k_no_checkpoint_wins": 1,
        "ties": 0,
    }
    assert [lobby["status"] for lobby in report["lobbies"]] == ["ok", "ok", "failed"]
    assert report["lobbies"][0]["wall_minutes"] == 10
    assert report["usage"]["executor"]["cost_usd"] == 0.19
    assert report["usage"]["executor"]["tokens"]["tokens_in"] == 1900
    assert report["usage"]["executor"]["outcomes"]["fallback"] == 2


def test_mechanism_and_contesting_use_opening_snapshot(tmp_path):
    write_lobby(tmp_path, 200000, [1, 5, 2, 6, 3, 7, 4, 8])
    report = collect(tmp_path)
    first, _, _, field_only, upgraded_on_bench, *_ = report["lobbies"][0]["seats"]
    full, control = (report["conditions"][a] for a in ("k-full", "k-no-checkpoint"))

    assert first["contesting"] == {"planned": [1, 2], "fielded": [1, 2, 3], "either": 3}
    assert field_only["opening_carry"] == "Ashe"
    assert first["checkpoint"]["response_carry"] == "Ashe"
    assert first["checkpoint"]["changed_at_4_1"]
    assert field_only["persistent_unupgraded"] is True
    assert upgraded_on_bench["persistent_unupgraded"] is False
    assert first["carry_hit_4_5"] is True
    assert full["checkpoint_triggers"] == 4
    assert control["checkpoint_triggers"] == 0
    assert full["written_plans"] == 6 and full["plans_missed_target"] == 1
    assert full["rounds_held_twice"] == full["bug23_rounds"] == 1
    assert full["hold_seconds"] == 26
    assert full["mean_hp_4_2"] == 43 and full["mean_level_4_2"] == 7
    assert full["mean_level_4_5"] == 8
    assert report["contested_checkpoint_example"]["seat"] == 0
    assert (
        report["contested_checkpoint_example"]["lobby_arm"] == "lobby_checkpoint_even"
    )


def test_invalid_placements_are_excluded(tmp_path):
    write_lobby(tmp_path, 200000, [1, 2, 3, 4, 5, 6, 7, 7])
    report = collect(tmp_path)
    assert report["placement"]["n"] == 0
    assert report["lobbies"][0]["status"] == "failed"


def test_supervisor_abort_excludes_even_a_complete_trace(tmp_path):
    write_lobby(tmp_path, 200000, list(range(1, 9)))
    (tmp_path / "run-status.json").write_text(
        json.dumps(
            {
                "attempts": [
                    {
                        "seed": 200000,
                        "arm": "lobby_checkpoint_even",
                        "status": "failed",
                        "error": "Provider limit",
                    }
                ]
            }
        )
    )
    report = collect(tmp_path)
    assert report["placement"]["n"] == 0
    assert report["lobbies"][0]["difference"] is None
    assert report["usage"]["executor"]["cost_usd"] > 0


def test_configs_isolate_flag_and_rotate_wall_clock():
    from scripts.run import load_config, seat_configs

    configs = Path("configs")
    control = load_config(configs / "lobby/k-no-checkpoint.toml")
    assert control["arm"] == "k-no-checkpoint"
    assert control["agents"]["replan_missing_carry"] is False
    control["arm"] = "k-full"
    control["agents"]["replan_missing_carry"] = True
    assert control == load_config(configs / "knowledge_ablation/k-full.toml")
    for parity, expected in (("even", "KN" * 4), ("odd", "NK" * 4)):
        path = configs / f"lobby/{parity}.toml"
        seats = seat_configs(load_config(path), path)
        assert all(
            "seat" not in arm and arm["clock"]["mode"] == "wall" for _, arm in seats
        )
        assert (
            "".join("K" if arm["arm"] == "k-full" else "N" for _, arm in seats)
            == expected
        )

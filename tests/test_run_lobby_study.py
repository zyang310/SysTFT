import json

import pytest

from scripts import run_lobby_study as study
from scripts.run_lobby_study import Meter, is_provider_limit, remaining_count


def append_event(path, outcome, **payload):
    with path.open("ab") as stream:
        stream.write(
            json.dumps(
                {
                    "kind": "model_call",
                    "agent": "executor",
                    "payload": {
                        "outcome": outcome,
                        "role": "executor",
                        "usd_reported": 0.20,
                        **payload,
                    },
                }
            ).encode()
            + b"\n"
        )


def test_meter_accounts_once_and_stops_on_first_rate_limit(tmp_path):
    path = tmp_path / "arm_lobby_checkpoint_even/200000/seat0/trace.jsonl"
    path.parent.mkdir(parents=True)
    append_event(path, "ok")
    append_event(path, "fallback")
    meter = Meter(tmp_path)
    meter.update()
    meter.update()
    assert meter.jev_usd == 0.20
    assert meter.stop is None

    append_event(path, "retry", reason="rate_limited", usd_reported=0)
    meter.update()
    assert meter.stop and "rate limit" in meter.stop
    assert meter.jev_usd == 0.20


def test_budget_sizes_remaining_lobbies_and_detects_credit_response():
    assert remaining_count(0.5, 0.5) == 12
    assert remaining_count(0.6, 0.6) == 10
    assert remaining_count(0.9, 0.9) == 6
    assert remaining_count(7, 0.6) == 0
    assert is_provider_limit("ModelError: jev-1.14.0: HTTP 402: Insufficient credits")
    assert is_provider_limit("HTTP 429: too many requests")
    assert not is_provider_limit("ReadTimeout: gateway disconnected")


def test_resume_only_launches_unused_seeds(monkeypatch, tmp_path):
    run = tmp_path / "study"
    run.mkdir()
    latest = study.FIRST_SEED + 10
    previous = [
        {"seed": seed, "arm": "unused-in-test", "status": "ok", "jev_usd": 0.5}
        for seed in range(study.FIRST_SEED, latest + 1)
    ]

    def charge(seed):
        trace = run / "arm_lobby_checkpoint_even" / str(seed) / "seat0/trace.jsonl"
        trace.parent.mkdir(parents=True)
        append_event(trace, "ok", usd_reported=0.5)

    for attempt in previous:
        charge(attempt["seed"])
    study.write_json(
        run / "run-status.json",
        {
            "attempts": previous,
            "active_seeds": [],
            "planned_remaining_after_pilot": 12,
            "stop": "Paused after active lobbies at user request",
        },
    )
    launched = []

    class Process:
        def poll(self):
            return 0

    def launch(out, seed):
        launched.append(seed)
        charge(seed)
        return study.LiveLobby(seed, "test", out / str(seed), 0, Process())

    monkeypatch.setattr(study, "check_frozen", lambda: None)
    monkeypatch.setattr(study, "start", launch)
    monkeypatch.setattr(study.time, "sleep", lambda _: None)
    monkeypatch.setattr(
        study,
        "finish",
        lambda lobby, meter: {
            "seed": lobby.seed,
            "status": "ok",
            "jev_usd": 0.5,
        },
    )
    assert study.run_study(run, resume=True) == 0
    assert launched == [latest + 1, latest + 2]
    status = json.loads((run / "run-status.json").read_text())
    assert status["attempts"][: len(previous)] == previous
    assert status["active_seeds"] == []
    assert status["jev_usd"] == 6.5
    with pytest.raises(ValueError, match="paused"):
        study.run_study(run, resume=True)

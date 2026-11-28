"""Tests for the trace and result writer."""

import hashlib
import json
import subprocess
import threading

import pytest

from systft.tracing import (
    REPO_ROOT,
    RESULT_FIELDS,
    TraceEvent,
    Tracer,
    git_sha,
    prompts_sha,
    result_meta,
    summarize,
)


def _event(kind="action", **payload):
    return TraceEvent(
        game_id="g",
        round="2-1",
        kind=kind,
        agent="executor",
        t_wall=0.0,
        seconds_left=30.0,
        payload=payload,
    )


def _lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def _result(run_dir):
    return json.loads((run_dir / "result.json").read_text())


def test_each_event_is_on_disk_before_close(tmp_path):
    with Tracer(tmp_path, "g") as tracer:
        tracer.emit(_event(n=1))
        assert [e["payload"] for e in _lines(tmp_path / "trace.jsonl")] == [{"n": 1}]
        tracer.write_result({"status": "ok"})
    result = _result(tmp_path)
    assert set(result) == set(RESULT_FIELDS)
    assert result["status"] == "ok" and result["game_id"] == "g"
    assert result["error"] is None and result["started_at"] <= result["ended_at"]


def test_two_threads_write_whole_lines(tmp_path):
    with Tracer(tmp_path, "g") as tracer:

        def emit_many(worker):
            for n in range(500):
                tracer.emit(_event(worker=worker, n=n, pad="x" * 2000))

        threads = [threading.Thread(target=emit_many, args=(w,)) for w in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        tracer.write_result({"status": "ok"})

    events = _lines(tmp_path / "trace.jsonl")
    assert len(events) == 1000
    assert len({(e["payload"]["worker"], e["payload"]["n"]) for e in events}) == 1000


def test_exception_writes_failed_result_and_closes(tmp_path):
    with pytest.raises(ValueError, match="boom"):
        with Tracer(tmp_path, "g", meta={"arm": "a", "seed": 1000}) as tracer:
            tracer.emit(_event())
            raise ValueError("boom")

    result = _result(tmp_path)
    assert set(result) == set(RESULT_FIELDS)
    assert (result["arm"], result["seed"]) == ("a", 1000)
    assert (result["status"], result["error"]) == ("failed", "ValueError: boom")
    with pytest.raises(RuntimeError, match="closed"):
        tracer.emit(_event())


def test_exception_after_ok_result_marks_it_failed(tmp_path):
    with pytest.raises(KeyboardInterrupt):
        with Tracer(tmp_path, "g") as tracer:
            tracer.write_result({"status": "ok", "placement": 3})
            raise KeyboardInterrupt

    result = _result(tmp_path)
    assert result["status"] == "failed" and result["placement"] == 3


def test_leaving_without_a_result_is_a_failure(tmp_path):
    with Tracer(tmp_path, "g"):
        pass
    assert _result(tmp_path)["status"] == "failed"


def test_rerun_keeps_the_earlier_files(tmp_path):
    for n in range(3):
        with Tracer(tmp_path, "g") as tracer:
            tracer.emit(_event(n=n))
            tracer.write_result({"status": "ok", "n": n})

    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "result.1.json",
        "result.2.json",
        "result.json",
        "trace.1.jsonl",
        "trace.2.jsonl",
        "trace.jsonl",
    ]
    assert _result(tmp_path)["n"] == 2
    assert _lines(tmp_path / "trace.1.jsonl")[0]["payload"] == {"n": 0}


def test_unknown_status_is_refused(tmp_path):
    with Tracer(tmp_path, "g") as tracer:
        with pytest.raises(ValueError, match="status"):
            tracer.write_result({"status": "done"})
        tracer.write_result({"status": "ok"})


def test_result_meta_reads_the_arm_config():
    config = REPO_ROOT / "configs" / "arm_a.toml"
    meta = result_meta(config, seed=1000)
    assert (meta["arm"], meta["seed"], meta["clock"]) == ("a", 1000, "wall")
    assert meta["planner_model"] == "claude-opus-5-5"
    assert meta["executor_model"] == "claude-haiku-5-5"
    assert meta["config_sha"] == hashlib.sha256(config.read_bytes()).hexdigest()


def test_prompts_sha_changes_only_with_visible_files(tmp_path):
    assert prompts_sha(tmp_path / "missing") is None
    (tmp_path / "sol.md").write_text("one")
    first = prompts_sha(tmp_path)
    (tmp_path / ".DS_Store").write_text("noise")
    assert prompts_sha(tmp_path) == first
    (tmp_path / "sol.md").write_text("two")
    assert prompts_sha(tmp_path) != first


def test_git_sha_marks_a_dirty_tree(tmp_path):
    def git(*args):
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(
            ["git", *identity, "-c", "commit.gpgsign=false", *args],
            cwd=tmp_path,
            check=True,
            capture_output=True,
        )

    git("init")
    git("commit", "--allow-empty", "-m", "first")
    clean = git_sha(tmp_path)
    assert len(clean) == 40
    (tmp_path / "new.txt").write_text("x")
    assert git_sha(tmp_path) == f"{clean}-dirty"


def _call(role, outcome, tokens=(0, 0, 0, 0)):
    names = ("tokens_in", "tokens_out", "tokens_cache_read", "tokens_cache_write")
    payload = {"model": "m", "role": role, "latency_s": 0.1, "outcome": outcome}
    return ("model_call", payload | dict(zip(names, tokens, strict=True)))


def _action(status):
    payload = {"indices": [0], "applied": 1, "dropped": [], "status": status}
    return ("action", payload)


def _plan(version, late):
    return ("plan", {"version": version, "based_on_round": "2-1", "late": late})


def _pick(defaulted):
    return ("pick", {"offer_kind": "augment", "choice": 1, "defaulted": defaulted})


HAND_WRITTEN = [
    ("2-1", *_pick(False)),
    ("2-1", "trigger", {"reason": "augment", "skipped": False}),
    ("2-1", *_call("planner", "ok", (100, 20, 0, 50))),
    ("2-1", *_plan(1, False)),
    ("2-1", *_call("executor", "retry")),
    ("2-1", *_call("executor", "ok", (10, 2, 40, 0))),
    ("2-1", *_action("applied")),
    ("2-1", *_call("executor", "ok", (11, 3, 40, 0))),
    ("2-1", *_action("denied")),
    ("2-2", "trigger", {"reason": "replan", "skipped": True}),
    ("2-2", *_call("executor", "timeout")),
    ("2-2", "timeout", {"closed_by_harness": True}),
    ("2-3", *_call("executor", "fallback")),
    ("2-3", *_action("late")),
    ("2-3", *_plan(2, True)),
    ("2-4", *_pick(True)),
]

EXPECTED_SUMMARY = {
    "tokens": {
        "planner": {
            "tokens_in": 100,
            "tokens_out": 20,
            "tokens_cache_read": 0,
            "tokens_cache_write": 50,
        },
        "executor": {
            "tokens_in": 21,
            "tokens_out": 5,
            "tokens_cache_read": 80,
            "tokens_cache_write": 0,
        },
    },
    "model_calls": {"planner": 1, "executor": 4},
    "retries": 1,
    "fallbacks": 1,
    "steps_per_round": {"2-1": 2, "2-3": 1},
    "timer_cutoffs": 2,
    "picks_defaulted": 1,
    "denied_actions": 1,
    "plan_versions": 2,
    "late_plans": 1,
    "planner_calls_skipped": 1,
}


def test_summary_of_a_hand_written_trace(tmp_path):
    with Tracer(tmp_path, "g") as tracer:
        for round_, kind, payload in HAND_WRITTEN:
            tracer.emit(TraceEvent("g", round_, kind, None, 0.0, None, payload))
        tracer.write_result({"status": "ok"})

    assert summarize(tmp_path / "trace.jsonl") == EXPECTED_SUMMARY
    assert _result(tmp_path)["summary"] == EXPECTED_SUMMARY


@pytest.mark.parametrize("kind", ["action", "no_such_kind"])
def test_bad_event_never_loses_the_result(tmp_path, kind):
    with pytest.raises(ValueError, match="boom"):
        with Tracer(tmp_path, "g") as tracer:
            tracer.emit(_event(kind))  # no payload fields
            raise ValueError("boom")

    result = _result(tmp_path)
    assert result["status"] == "failed" and result["error"] == "ValueError: boom"
    assert "error" in result["summary"]
    with pytest.raises((KeyError, ValueError)):
        summarize(tmp_path / "trace.jsonl")

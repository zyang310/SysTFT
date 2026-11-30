"""scripts/run.py and scripts/analyze.py (Phase 3)."""

import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def _script(name):
    spec = importlib.util.spec_from_file_location(
        name, REPO_ROOT / "scripts" / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run = _script("run")
analyze = _script("analyze")


# --- run.py ----------------------------------------------------------------


def test_seed_files_parse_and_are_disjoint():
    dev = run.read_seeds(REPO_ROOT / "seeds" / "dev.txt")
    heldout = run.read_seeds(REPO_ROOT / "seeds" / "heldout.txt")
    assert dev == list(range(1000, 1020))
    assert heldout == list(range(100000, 100050))


@pytest.mark.parametrize(("config", "held"), [("arm_a.toml", True), ("arm_a_min10.toml", False)])
def test_play_agents_passes_hold_for_plan_to_the_round_loop(
    config, held, tmp_path, monkeypatch
):
    import systft.agents
    import systft.runner

    seen = {}

    def fake_run_game(*args, **kwargs):
        seen.update(kwargs)
        return systft.runner.GameResult("g", 1, 4, 20)

    monkeypatch.setattr(systft.runner, "run_game", fake_run_game)
    monkeypatch.setattr(systft.agents, "build_agents", lambda *a, **k: (None, None))
    tracer = type("T", (), {"game_id": "g"})()
    cfg = run.load_config(REPO_ROOT / "configs" / config)
    assert run.play_agents(None, cfg, 1, tracer, tmp_path) == (4, 20)
    assert seen["hold_for_plan"] is held


def test_jobs_interleave_arms_seed_by_seed():
    jobs = run.jobs_for(["a.toml", "b.toml"], [1, 2], "out")
    assert [(c, s) for c, s, _ in jobs] == [
        ("a.toml", 1),
        ("b.toml", 1),
        ("a.toml", 2),
        ("b.toml", 2),
    ]


def test_heldout_needs_final_for_agent_arms_in_live_mode(monkeypatch):
    heldout = str(REPO_ROOT / "seeds" / "heldout.txt")
    arm_a = str(REPO_ROOT / "configs" / "arm_a.toml")
    arm_s = str(REPO_ROOT / "configs" / "arm_s.toml")
    monkeypatch.setenv("SYSTFT_MODEL_MODE", "live")
    with pytest.raises(SystemExit, match="--final"):
        run.check_heldout([arm_a], heldout, final=False)
    run.check_heldout([arm_a], heldout, final=True)
    run.check_heldout([arm_s], heldout, final=False)  # no model calls
    run.check_heldout([arm_a], str(REPO_ROOT / "seeds" / "dev.txt"), final=False)
    monkeypatch.setenv("SYSTFT_MODEL_MODE", "replay")
    run.check_heldout([arm_a], heldout, final=False)


def test_seeds_can_be_given_as_numbers_and_held_out_ones_are_still_guarded(
    monkeypatch,
):
    assert run.seeds_from("149905") == [149905]
    assert run.seeds_from("149905,1013") == [149905, 1013]
    assert run.seeds_from(str(REPO_ROOT / "seeds" / "dev.txt"))[0] == 1000
    arm_a = str(REPO_ROOT / "configs" / "arm_a.toml")
    monkeypatch.setenv("SYSTFT_MODEL_MODE", "live")
    with pytest.raises(SystemExit, match="--final"):
        run.check_heldout([arm_a], "1013,100007", final=False)
    run.check_heldout([arm_a], "149905", final=False)


def test_a_finished_game_is_skipped(tmp_path):
    config = REPO_ROOT / "configs" / "arm_s.toml"
    done = tmp_path / "arm_s" / "7"
    done.mkdir(parents=True)
    (done / "result.json").write_text(json.dumps({"status": "ok"}))
    assert run.play_one((str(config), 7, str(tmp_path)))["status"] == "skipped"
    (done / "result.json").write_text(json.dumps({"status": "failed"}))
    assert not run.already_done(done)


@pytest.mark.slow
def test_arm_s_plays_two_seeded_games_and_the_report_runs(tmp_path):
    config = str(REPO_ROOT / "configs" / "arm_s.toml")
    rows = [run.play_one((config, seed, str(tmp_path))) for seed in (1000, 1001)]
    assert [row["status"] for row in rows] == ["ok", "ok"]
    for seed in (1000, 1001):
        result = json.loads(
            (tmp_path / "arm_s" / str(seed) / "result.json").read_text()
        )
        assert result["status"] == "ok" and 1 <= result["placement"] <= 8
        assert result["clock"] == "sim" and "error" not in result["summary"]
    assert run.play_one((config, 1000, str(tmp_path)))["status"] == "skipped"

    out = tmp_path / "report"
    assert analyze.main([str(tmp_path / "arm_s"), "--out", str(out)]) == 0
    assert (out / "results.md").is_file() and (out / "arm_s.md").is_file()
    summary = json.loads((out / "summary.json").read_text())
    assert summary["arms"]["s"]["ok"] == 2


# --- analyze.py ------------------------------------------------------------


def test_wilson_and_bootstrap():
    low, high = analyze.wilson(5, 10)
    assert low == pytest.approx(0.2366, abs=1e-3) and high == pytest.approx(
        0.7634, abs=1e-3
    )
    assert analyze.wilson(0, 0) == (None, None)
    values = [1, 2, 3, 4, 5, 6, 7, 8] * 5
    ci = analyze.bootstrap_ci(values)
    assert ci == analyze.bootstrap_ci(values)  # fixed RNG seed
    assert ci[0] < 4.5 < ci[1]
    assert analyze.bootstrap_ci([3]) == (None, None)


def test_sign_flip_and_holm():
    assert analyze.sign_flip_p([1, 1, 1, 1]) == pytest.approx(2 / 16)
    assert analyze.sign_flip_p([0, 0]) == 1.0
    assert analyze.sign_flip_p([]) is None
    adjusted = analyze.holm({"x": 0.01, "y": 0.04, "z": None, "w": 0.03})
    assert adjusted == {
        "x": pytest.approx(0.03),
        "y": pytest.approx(0.06),
        "w": pytest.approx(0.06),
        "z": None,
    }


def _game(folder, arm, seed, placement, status="ok", **extra):
    path = folder / f"arm_{arm}" / str(seed)
    path.mkdir(parents=True)
    result = {
        "arm": arm,
        "seed": seed,
        "status": status,
        "placement": placement,
        "planner_model": "p",
        "executor_model": "e",
        "prompts_sha": extra.pop("prompts_sha", "frozen"),
        "summary": {
            "cost_usd": {"planner": 0.01, "executor": 0.001},
            "tokens": {"planner": {"tokens_in": 100}},
            "steps_per_round": {"2-1": 4, "2-2": 2},
            "timer_cutoffs": 1,
            "denied_actions": 0,
            "plan_versions": 3,
            "fallbacks": 0,
        },
        **extra,
    }
    (path / "result.json").write_text(json.dumps(result))
    event = {
        "kind": "model_call",
        "payload": {"role": "planner", "outcome": "ok", "latency_s": 2.0},
    }
    (path / "trace.jsonl").write_text(json.dumps(event) + "\n")


def test_report_counts_failures_pairs_by_seed_and_flags_unfrozen_prompts(tmp_path):
    for seed, (a, s) in enumerate([(2, 8), (3, 7), (1, 8), (4, 6)]):
        _game(tmp_path, "a", seed, a)
        _game(tmp_path, "s", seed, s)
    _game(tmp_path, "a", 9, None, status="failed")
    _game(tmp_path, "a", 10, 5, prompts_sha="other")
    out = tmp_path / "report"
    analyze.main([str(tmp_path), "--out", str(out), "--frozen-prompts-sha", "frozen"])

    summary = json.loads((out / "summary.json").read_text())
    arm_a = summary["arms"]["a"]
    assert (arm_a["ok"], arm_a["failed"], arm_a["failed_seeds"]) == (5, 1, [9])
    assert arm_a["mean_placement"] == pytest.approx(3.0)
    assert arm_a["seeds_not_frozen"] == [10]
    assert arm_a["cost_per_game_usd"] == pytest.approx(0.011)
    assert arm_a["steps_per_round"] == pytest.approx(3.0)
    assert arm_a["latency_s"]["planner"]["p50"] == 2.0
    (contrast,) = summary["contrasts"]
    assert contrast["contrast"] == "A - S" and contrast["paired_games"] == 4
    assert contrast["mean_difference"] == pytest.approx(-4.75)
    assert contrast["p_holm"] == contrast["p"] == pytest.approx(2 / 16)
    assert "Prompts differ" in (out / "arm_a.md").read_text()


# --- python -m systft ------------------------------------------------------


def test_cli_resolves_arms_and_games_and_sets_old_games_aside(tmp_path, monkeypatch):
    from systft import cli

    assert cli.config_for("a") == REPO_ROOT / "configs" / "arm_a.toml"
    assert "a10" not in cli.ARMS  # D-56 replaced the 10 s hold (D-51)
    with pytest.raises(SystemExit, match="unknown arm"):
        cli.config_for("z")
    monkeypatch.setattr(cli, "PLAY_ROOT", tmp_path)
    game = tmp_path / "a" / "arm_a" / "7"
    game.mkdir(parents=True)
    (game / "trace.jsonl").write_text("")
    assert cli.game_dir("a", "7") == game
    assert cli.game_dir(str(game), None) == game
    with pytest.raises(SystemExit, match="no game"):
        cli.game_dir("b", "7")
    assert cli.set_aside(game).name == "7.1" and not game.exists()


@pytest.mark.slow
def test_cli_plays_a_scripted_game_end_to_end(tmp_path, monkeypatch, capsys):
    from systft import cli

    monkeypatch.setattr(cli, "PLAY_ROOT", tmp_path)
    assert cli.main(["play", "s", "7"]) == 0
    trace = (tmp_path / "s" / "arm_s" / "7" / "trace.jsonl").read_text()
    phases = [
        e["payload"]["phase"]
        for e in map(json.loads, trace.splitlines())
        if e["kind"] == "board"
    ]
    assert phases[:2] == ["start", "end"] and phases.count("start") > 10
    assert cli.main(["play", "s", "7", "--again"]) == 0
    assert cli.main(["list"]) == 0
    out = capsys.readouterr().out
    assert "placement" in out and "7.1" in out


@pytest.mark.slow
def test_two_model_seats_play_one_match_through_play_one(tmp_path, monkeypatch):
    from systft import agents
    from systft.agents import StepDecision
    from systft.ledger import Plan

    class Planner:
        def pick(self, offer, state, ledger):
            return offer.choices[0].index

        def plan(self, state, ledger):
            return Plan(1, "", {}, {}, [], None, [], [], "stub")

    class Executor:
        def step(self, state, legal, ledger):
            return StepDecision([agents.end_planning(legal)])

        def round_line(self, state):
            return f"HP {state['hp']}"

    monkeypatch.setattr(agents, "build_agents", lambda *a, **kw: (Planner(), Executor()))
    config = tmp_path / "duel.toml"
    config.write_text('arm = "duel"\nseats = ["a", "a"]\n')
    job = (str(config), 1001, str(tmp_path))
    row = run.play_one(job)
    assert row["status"] == "ok", row
    assert len(set(row["placements"])) == 2
    folder = Path(row["path"])
    summary = json.loads((folder / "lobby.json").read_text())
    assert summary["status"] == "ok"
    for seat in summary["seats"]:
        seat_dir = folder / f"seat{seat['seat']}"
        assert (seat_dir / "ledger.md").stat().st_size
        result = json.loads((seat_dir / "result.json").read_text())
        assert result["seat"] == seat["seat"] and result["placement"] == seat["placement"]
        events = [json.loads(line) for line in (seat_dir / "trace.jsonl").read_text().splitlines()]
        assert {event["game_id"] for event in events} == {result["game_id"]}
        assert any(e["payload"].get("phase") == "combat" for e in events)
    assert run.play_one(job)["status"] == "skipped"


def test_failed_lobby_keeps_completed_seat_and_retries_whole_match(tmp_path, monkeypatch):
    config = tmp_path / "duel.toml"
    config.write_text('arm = "duel"\nseats = ["s", "s"]\n')
    job = (str(config), 1001, str(tmp_path))

    def scripted(env, seed, tracer):
        if env.seat == 1:
            raise RuntimeError("seat failed")
        return 8, 20

    monkeypatch.setattr(run, "play_scripted", scripted)
    row = run.play_one(job)
    assert row["status"] == "failed"
    folder = Path(row["path"])
    assert json.loads((folder / "seat0/result.json").read_text())["status"] == "ok"
    assert json.loads((folder / "seat1/result.json").read_text())["status"] == "failed"
    assert not run.already_done(folder)
    monkeypatch.setattr(run, "play_scripted", lambda env, seed, tracer: (8 - env.seat, 20))
    assert run.play_one(job)["placements"] == [8, 7]


def test_heldout_guard_resolves_lobby_members(tmp_path, monkeypatch):
    monkeypatch.setenv("SYSTFT_MODEL_MODE", "live")
    config = tmp_path / "duel.toml"
    config.write_text('arm = "duel"\nseats = ["s", "s"]\n')
    run.check_heldout([str(config)], "100007", final=False)
    config.write_text('arm = "duel"\nseats = ["a", "a"]\n')
    with pytest.raises(SystemExit, match="--final"):
        run.check_heldout([str(config)], "100007", final=False)

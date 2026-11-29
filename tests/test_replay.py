"""Blinded replay export (eval/replay-export)."""

import importlib.util
import json
import re
import shutil
from pathlib import Path

import pytest

from systft import replay

REPO_ROOT = Path(__file__).resolve().parents[1]
GAME = REPO_ROOT / "tests" / "fixtures" / "replay_game"

# Everything that names the arm, the models, the config or the run, plus the
# telemetry fields that could tell arms apart.
IDENTIFYING = [
    "a-1010",
    "gpt-6.1-sol",
    "gpt",
    "jev-1.14.0",
    "openai",
    "typesafe",
    "7267ff1bddcd6c157f7a02deaf832d18a44332d0",
    "37e47a24c1a140e0ecd9b20d950a77a33a5b9ae2f649295659eeecfc6489db7e",
    "7ef31495971d77853364083e31b0edac0f54d4a05c2431d786e596064a1f1be2",
    "37e47a24",
    "arm a",
    "arm_a",
    "2026-11-28",
    "1010",
    "latency",
    "token",
    "cost",
    "usd",
    "0.0966",
    "req_abc123",
    "seconds",
    "confidence",
    "0.95",
    "top3",
    "fallback",
    "timeout",
    "default",
    "late",
    "wall",
]


def _script():
    spec = importlib.util.spec_from_file_location(
        "export_replay", REPO_ROOT / "scripts" / "export_replay.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _copy(tmp_path, name="g1", **result_changes):
    folder = tmp_path / name
    shutil.copytree(GAME, folder)
    if result_changes:
        path = folder / "result.json"
        result = json.loads(path.read_text())
        path.write_text(json.dumps({**result, **result_changes}))
    return folder


def test_no_identifying_string_survives():
    text = replay.render_game(GAME, "deadbeef").text.casefold()
    for needle in IDENTIFYING:
        assert needle.casefold() not in text, needle
    for word in ("sol", "jev"):
        assert not re.search(rf"\b{word}\b", text), word
    assert "solar is a trait" in text  # whole words only: Solar is a Set 18 trait


def test_replay_shows_the_game_round_by_round():
    text = replay.render_game(GAME, "deadbeef").text
    assert text.startswith("Replay deadbeef\n")
    assert "Final placement: 6 of 8 · Rounds played: 3" in text
    assert (
        text.index("== Round 1-2 ==")
        < text.index("== Round 2-1 ==")
        < text.index("== Round 2-2 ==")
    )
    assert "  Shop: Kobuko (1), sold, Yorick (1)" in text
    assert "  Bench: Kobuko 1★ [B.F. Sword]" in text
    assert "  1. Buy Kobuko (1g) from shop slot 0" in text
    assert "  2. Level up (4g) (not applied)" in text
    assert "The augment pick was made." in text
    # A plan is shown in the round the executor first had it.
    round_22 = text.split("== Round 2-2 ==")[1]
    assert "Planner's plan (version 1, based on 2-1):" in round_22
    assert "  Carry: Aphelios" in round_22
    assert "[redacted]" in round_22
    # A round with no end board falls back to its round-log line.
    assert "After the fight: HP 90 · Gold 9 · Level 4 · loss streak 2" in text
    assert "an action with no label recorded" in text


def test_ids_are_random_but_deterministic_for_a_seed(tmp_path):
    folders = [str(_copy(tmp_path, f"g{i}")) for i in range(5)]
    key = replay.assign_ids(folders, seed=7)
    assert sorted(key.values()) == sorted(folders)
    assert all(re.fullmatch(r"[0-9a-f]{8}", rid) for rid in key)
    assert key == replay.assign_ids(reversed(folders), seed=7)  # order-free
    assert key != replay.assign_ids(folders, seed=8)
    # IDs aren't handed out in folder order.
    assert [key[rid] for rid in sorted(key)] != sorted(folders)


def test_export_is_deterministic_and_the_key_is_separate(tmp_path):
    folders = [str(_copy(tmp_path, f"g{i}")) for i in range(3)]
    key = replay.assign_ids(folders, seed=3)
    first = replay.export(key, tmp_path / "out1")
    again = replay.export(key, tmp_path / "out2")
    assert [p.name for p in first] == [p.name for p in again]
    assert all(
        a.read_bytes() == b.read_bytes() for a, b in zip(first, again, strict=True)
    )
    assert {p.stem for p in first} == set(key)

    key_file = tmp_path / "keys" / "key.json"
    replay.write_key(key, key_file)
    assert replay.read_key(key_file) == key
    rows = json.loads(key_file.read_text())
    assert {row["arm"] for row in rows.values()} == {"a"}
    assert not (tmp_path / "out1" / "key.json").exists()
    for path in first:
        assert str(tmp_path) not in path.read_text()


def test_games_recording_different_sections_are_refused(tmp_path):
    full = _copy(tmp_path, "full")
    bare = _copy(tmp_path, "bare", arm="s")
    (bare / "trace.jsonl").write_text("")  # a scripted seat records no boards
    key = replay.assign_ids([full, bare], seed=1)
    with pytest.raises(ValueError, match="reveal the arm"):
        replay.export(key, tmp_path / "out")
    assert not (tmp_path / "out").exists()
    assert len(replay.export(key, tmp_path / "out", allow_uneven=True)) == 2


def test_a_leak_from_the_result_is_caught_even_in_engine_text(tmp_path):
    folder = _copy(tmp_path, executor_model="Kobuko")  # a name the replay must show
    with pytest.raises(ValueError, match="survived blinding"):
        replay.render_game(folder, "deadbeef")


def test_script_writes_replays_and_key_then_reexports_from_the_key(tmp_path, capsys):
    script = _script()
    folders = [str(_copy(tmp_path, f"g{i}")) for i in range(2)]
    key = tmp_path / "key.json"
    out = tmp_path / "blind"
    assert (
        script.main([*folders, "--seed", "5", "--out", str(out), "--key", str(key)])
        == 0
    )
    first = {p.name: p.read_bytes() for p in out.iterdir()}
    assert len(first) == 2 and key.is_file()
    shutil.rmtree(out)
    assert script.main(["--key", str(key), "--out", str(out)]) == 0
    assert {p.name: p.read_bytes() for p in out.iterdir()} == first
    with pytest.raises(SystemExit):  # never overwrite a key
        script.main([*folders, "--seed", "5", "--out", str(out), "--key", str(key)])


def _scripted_seat_game(tmp_path, name="s"):
    """A game shaped like arm S: the seat picks with actions, and has no plans."""
    folder = _copy(tmp_path, name, arm="s", planner_model=None, executor_model=None)
    events = [json.loads(line) for line in (folder / "trace.jsonl").open()]
    kept = [e for e in events if e["kind"] in ("board", "decision", "action")]
    pick = dict(kept[1], payload={"action": 5, "label": "Pick augment Item Extraction"})
    act = dict(kept[2], payload={**kept[2]["payload"], "indices": [5]})
    for e in (pick, act):
        e["round"] = "2-1"
    (folder / "trace.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in [*kept, pick, act])
    )
    return folder


def test_arm_s_can_be_blinded_next_to_an_agent_arm_without_plans(tmp_path):
    agent = _copy(tmp_path, "a")
    scripted = _scripted_seat_game(tmp_path)
    key = replay.assign_ids([agent, scripted], seed=2)
    with pytest.raises(ValueError, match="reveal the arm"):
        replay.export(key, tmp_path / "with_plans")
    paths = replay.export(key, tmp_path / "out", include_plans=False)
    texts = [path.read_text() for path in paths]
    for text in texts:
        assert "The augment pick was made." in text
        assert "Pick augment" not in text and "Planner's plan" not in text
    sections = {
        replay.render_game(f, "x", include_plans=False).sections for f in key.values()
    }
    assert len(sections) == 1

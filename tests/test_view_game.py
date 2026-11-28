"""scripts/view_game.py (D-53): the browser replay page of one game."""

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "view_game.py"
spec = importlib.util.spec_from_file_location("view_game", SCRIPT)
view_game = importlib.util.module_from_spec(spec)
spec.loader.exec_module(view_game)


def snapshot(phase: str, hp: int) -> dict:
    return {
        "phase": phase,
        "hp": hp,
        "gold": 4,
        "level": 3,
        "xp_to_next_level": 2,
        "streak": 1,
        "board": [{"name": "Xayah", "star": 1, "items": ["</script>"], "hex": [-2, 4]}],
        "bench": [{"name": "Alistar", "star": 2, "items": []}],
        "shop": ["Varus (1)", None],
        "item_bag": [],
        "traits": [],
        "opponents": [{"seat": 1, "hp": 90, "level": 3}],
    }


def event(round_id: str, kind: str, payload: dict) -> str:
    return json.dumps(
        {"game_id": "a-1", "round": round_id, "kind": kind, "payload": payload}
    )


def write_game(folder: Path, lines: list[str]) -> None:
    (folder / "trace.jsonl").write_text("\n".join(lines) + "\n")
    (folder / "result.json").write_text(
        json.dumps({"game_id": "a-1", "arm": "a", "seed": 1, "placement": 3})
    )


def test_the_page_embeds_each_round_and_escapes_script_tags(tmp_path):
    write_game(
        tmp_path,
        [
            event("1-2", "board", snapshot("start", 100)),
            event(
                "1-2",
                "decision",
                {"action": 3, "label": "Buy Varus", "confidence": 0.9},
            ),
            event("1-2", "board", snapshot("end", 98)),
            event("1-3", "model_call", {"tokens_in": 1}),
        ],
    )
    page = view_game.render(tmp_path).read_text()
    blob = page.split('id="game">', 1)[1].split("</script>", 1)[0]
    data = json.loads(blob)
    assert [r["round"] for r in data["rounds"]] == ["1-2"]  # 1-3 has no snapshot
    (round_,) = data["rounds"]
    assert round_["start"]["hp"] == 100 and round_["end"]["hp"] == 98
    assert round_["log"] == [{"who": "jev", "text": "Buy Varus", "note": "0.90"}]
    assert data["costs"]["Xayah"] >= 1


def test_a_game_without_board_snapshots_is_refused(tmp_path):
    write_game(tmp_path, [event("1-2", "action", {"action": 1})])
    with pytest.raises(SystemExit, match="no board snapshots"):
        view_game.render(tmp_path)

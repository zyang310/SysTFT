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


def test_the_latest_step_snapshot_is_the_rounds_now_board(tmp_path):
    write_game(
        tmp_path,
        [
            event("1-2", "board", snapshot("start", 100)),
            event("1-2", "board", {**snapshot("step", 100), "gold": 2}),
            event("1-2", "board", {**snapshot("step", 100), "gold": 0}),
        ],
    )
    (round_,) = view_game.game_data(tmp_path)["rounds"]
    assert round_["now"]["gold"] == 0 and round_["end"] is None


def test_augments_taken_are_named_and_carried_forward(tmp_path):
    offer = {
        "kind": "augment",
        "choices": [
            {"index": 7, "name": "Latent Forge", "description": "forge"},
            {"index": 8, "name": "Cybernetic", "description": "cyber"},
        ],
    }
    write_game(
        tmp_path,
        [
            event("2-1", "board", snapshot("start", 100)),
            event("2-1", "offer", offer),
            event("2-1", "pick", {"offer_kind": "augment", "choice": 8}),
            event("2-2", "board", snapshot("start", 90)),
            # The scripted seat (arm S) names its pick in the decision label.
            event("3-2", "board", snapshot("start", 80)),
            event("3-2", "decision", {"action": 4, "label": "Pick augment Ascension"}),
        ],
    )
    rounds = view_game.game_data(tmp_path)["rounds"]
    names = [[a["name"] for a in r["augments"]] for r in rounds]
    assert names == [["Cybernetic"], ["Cybernetic"], ["Cybernetic", "Ascension"]]
    assert rounds[0]["augments"][0]["description"] == "cyber"
    assert rounds[0]["log"][0]["text"] == "picked augment Cybernetic"


def test_a_game_still_being_played_reads_as_running(tmp_path):
    (tmp_path / "trace.jsonl").write_text(
        event("1-2", "board", snapshot("start", 100)) + "\n" + '{"game_id": "a-1", "ro'
    )
    data = view_game.game_data(tmp_path)
    assert data["result"]["status"] == "running" and data["title"] == "a-1"
    assert len(data["rounds"]) == 1  # the half-written line waits for the next read
    assert view_game.game_data(tmp_path / "not-started")["rounds"] == []
    assert "const LIVE = true;" in view_game.page(data, live=True)
    assert "const LIVE = false;" in view_game.page(data)


def test_the_live_server_sends_only_what_changed(tmp_path):
    from urllib.request import urlopen

    folder = tmp_path / "game"  # not created yet: the game hasn't started
    server, url = view_game.watch(folder)
    try:

        def get(path):
            with urlopen(url + path) as res:
                return res.status, res.read().decode()

        status, body = get("data?v=")
        first = json.loads(body)
        assert status == 200 and first["rounds"] == []
        assert first["result"]["status"] == "running"
        assert get(f"data?v={first['v']}") == (204, "")

        folder.mkdir()
        trace = folder / "trace.jsonl"
        trace.write_text(event("1-2", "board", snapshot("start", 100)) + "\n")
        status, body = get(f"data?v={first['v']}")
        second = json.loads(body)
        assert status == 200 and [r["round"] for r in second["rounds"]] == ["1-2"]

        (folder / "result.json").write_text(
            json.dumps({"game_id": "a-1", "status": "ok", "placement": 2})
        )
        third = json.loads(get(f"data?v={second['v']}")[1])
        assert third["result"]["status"] == "ok" and third["result"]["placement"] == 2

        status, body = get("")
        assert status == 200 and "const LIVE = true;" in body
    finally:
        server.shutdown()


def write_lobby(lobby: Path, finished: bool = True) -> None:
    """A two-seat lobby game (D-75): seat0 and seat1 folders, then lobby.json."""
    for seat, hp in ((0, 100), (1, 80)):
        folder = lobby / f"seat{seat}"
        folder.mkdir(parents=True)
        (folder / "trace.jsonl").write_text(
            event("1-2", "board", snapshot("start", hp)) + "\n"
        )
        if finished:
            (folder / "result.json").write_text(
                json.dumps(
                    {
                        "game_id": f"l-1-seat{seat}",
                        "arm": "a",
                        "seed": 1,
                        "placement": seat + 1,
                        "seat": seat,
                    }
                )
            )
    if finished:
        (lobby / "lobby.json").write_text(
            json.dumps(
                {
                    "status": "ok",
                    "seats": [
                        {"seat": 0, "arm": "a", "placement": 1},
                        {"seat": 1, "arm": "s", "placement": 2},
                    ],
                }
            )
        )


def test_a_lobby_is_one_page_with_every_seat(tmp_path):
    lobby = tmp_path / "arm_lobby_a" / "7"
    write_lobby(lobby)
    data = view_game.view_data(lobby / "seat1")  # opens on the seat given
    assert data["first"] == 1 and data["status"] == "ok"
    assert data["title"] == "lobby_a seed 7"
    assert [(s["seat"], s["arm"], s["placement"]) for s in data["seats"]] == [
        (0, "a", 1),
        (1, "s", 2),
    ]
    assert data["seats"][1]["game"]["rounds"][0]["start"]["hp"] == 80
    assert view_game.view_data(lobby)["first"] == 0
    page = view_game.render(lobby).read_text()
    assert page.count('"seat": ') >= 2 and (lobby / "view.html").is_file()


def test_a_lobby_still_being_played_names_seats_by_the_lobby(tmp_path):
    lobby = tmp_path / "arm_lobby_a" / "7"
    write_lobby(lobby, finished=False)
    data = view_game.view_data(lobby / "seat0")
    assert data["status"] == "running"
    result = data["seats"][0]["game"]["result"]
    # Not "seat0" and "7", which the seat folder's names would give.
    assert result["seed"] == "7" and result["arm"] == "?"
    before = view_game.version(lobby / "seat0")
    (lobby / "seat1" / "trace.jsonl").write_text("")  # a seat's trace changed
    assert view_game.version(lobby) != before


def test_hover_cards_get_unit_traits_and_augment_descriptions():
    info = view_game.reference()
    assert info["unit_traits"]["Akali"] == ["Inferno", "Adaptor", "Ravager"]
    assert info["trait_breakpoints"]["Adaptor"] == [2, 3, 4]
    assert info["augments"]["Big Grab Bag"] == "Gold augment. Gain 2 gold now."
    # Two Dummify variants give their dummy different HP, so both are listed.
    assert len(info["augments"]["Dummify"]) == 2

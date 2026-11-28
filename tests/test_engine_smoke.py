"""Checks that the engine copied from tft_rl runs Set 18 from this repo's data/."""

import json
import random
from pathlib import Path

import pytest

from engine.loader import DEFAULT_DATA_DIR, load_all
from engine.match import Match
from rl.env import TFTEnv
from rl.opponents import build_seats

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def data():
    return load_all()


def test_default_data_dir_is_this_repo_set18():
    assert DEFAULT_DATA_DIR == REPO / "data"
    version = json.loads((DEFAULT_DATA_DIR / "VERSION.json").read_text())
    assert version["set"] == 18


def test_data_files_are_real_files_not_links():
    # tft_rl's data/set18/config.json is a symlink to ../config.json; a copied
    # link points outside this repo and breaks loading.
    assert [p.name for p in DEFAULT_DATA_DIR.iterdir() if p.is_symlink()] == []


def test_set18_content_loads(data):
    # Counts observed from tft_rl commit bf0ddd3's data/set18.
    assert len(data.champions) == 75
    assert len(data.traits) == 35


def test_env_accepts_legal_actions(data):
    env = TFTEnv(data, seed=3)
    env.reset(seed=3)
    rng = random.Random(3)
    for _ in range(50):
        _, _, terminated, truncated, _ = env.step(env.sample_legal_action(rng))
        if terminated or truncated:
            break
    assert env.player.hp > 0 or terminated


@pytest.mark.slow
def test_full_scripted_game_finishes_with_valid_placements(data):
    result = Match(data, build_seats(8, seed=1), seed=1).run()
    assert sorted(result.placements.values()) == list(range(1, 9))
    assert result.winner is not None

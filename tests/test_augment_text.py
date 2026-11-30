"""systft/augment_text.py (D-75): augment descriptions from engine parameters."""

import logging
import re

import pytest

from engine.loader import load_all
from systft.augment_text import describe


@pytest.fixture(scope="module")
def data():
    logging.getLogger("engine.loader").setLevel(logging.ERROR)
    return load_all()


def text(data, augment_id: str) -> str:
    return describe(data.augments[augment_id], data)


def test_every_augment_gets_a_readable_description(data):
    for augment in data.augments.values():
        line = describe(augment, data)
        assert line.startswith(f"{augment.tier.title()} augment. ")
        assert len(line) > len(f"{augment.tier.title()} augment. ")
        # No raw ids, hashed params or Python reprs.
        assert not re.search(r"DA_|TFT\d|\{|None|mappingproxy", line), (
            augment.id,
            line,
        )


def test_instant_gold_names_only_what_the_engine_pays(data):
    # Birthday Present carries hashed params the engine ignores.
    birthday = next(
        a
        for a in data.augments.values()
        if a.display_name == "Birthday Present" and len(a.params) > 1
    )
    assert describe(birthday, data).endswith("augment. Gain 1 gold now.")


def test_a_delayed_one_time_grant_says_when_it_pays(data):
    assert text(data, "DA_ChampDeliveryPlusPlus").endswith(
        "At the 6th round start after picking: 3× a random 4-cost champion."
    )


def test_combat_rules_lifecycle_and_unmodelled_effects(data):
    assert "if it stands in your back row" in text(data, "DA_GlassCannon_Gold")
    dummify = text(data, "TFT_Augment_Dummify")
    assert "Removes every unit you own now" in dummify
    assert "1000 HP per stage plus 60% of your army's total HP" in dummify
    assert "isn't modelled" in text(data, "TFT_Augment_BlazingSoul")
    assert "Gives Xayah and Rakan" in text(data, "DA_18_FaeTraitAugment")


def test_no_augment_gives_a_percentage_stat_of_100_percent_or_more(data):
    # BUGS.md #24: whole-number damage amp (35 for +35%) multiplied damage 36x.
    percent = {
        "health_multiplier",
        "attack_damage_pct",
        "attack_speed_pct",
        "crit_chance",
        "crit_damage",
        "damage_amp",
        "durability",
        "omnivamp",
    }
    too_big = [
        (augment.id, key, value)
        for augment in data.augments.values()
        for key, value in augment.params.items()
        if key in percent and isinstance(value, (int, float)) and value >= 1
    ]
    assert too_big == []
    assert "+35% damage amp" in text(data, "TFT9_Augment_Commander_Ascension")

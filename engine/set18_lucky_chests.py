"""Owned Lucky Item Chest offers derived from the pinned recommendation tables."""

import random
from dataclasses import dataclass


@dataclass(frozen=True)
class LuckyChestOffer:
    chest_id: str
    champion_id: str
    options: tuple[str, ...]


def choices_for(data, chest_id, champion_id):
    catalog = data.native_lucky_chests
    if catalog is None or chest_id not in catalog["Chests"]:
        raise ValueError("Lucky Item Chest requires a bound native program")
    champion = data.champions.get(champion_id)
    if champion is None:
        raise ValueError("Lucky Item Chest requires a source-bound champion")
    groups = catalog["ChampionTables"]
    table = groups.get(champion_id, groups.get(champion.pool_id))
    if table is None:
        raise ValueError("Lucky Item Chest has no authored recommendations for this champion")
    options = tuple(catalog["Tables"][table])
    spec = catalog["Chests"][chest_id]
    if spec["Radiant"]:
        variants = {item.radiant_version_of: item.id for item in data.items.values() if item.radiant_version_of is not None}
        if not set(options) <= variants.keys():
            raise ValueError("Lucky Item Chest Radiant upgrade binding is incomplete")
        options = tuple(variants[key] for key in options)
    if len(set(options)) != len(options) or len(options) < spec["Count"] or not set(options) <= data.items.keys():
        raise ValueError("Lucky Item Chest requires a complete unique item pool")
    return options


def validate_offer(data, offer):
    if offer is None:
        return
    if (type(offer) is not LuckyChestOffer or type(offer.options) is not tuple
            or type(offer.chest_id) is not str or type(offer.champion_id) is not str
            or any(type(value) is not str for value in offer.options)):
        raise ValueError("Lucky Item Chest offer must be an owned value record")
    possible = choices_for(data, offer.chest_id, offer.champion_id)
    count = data.native_lucky_chests["Chests"][offer.chest_id]["Count"]
    if len(offer.options) != count or len(set(offer.options)) != count or not set(offer.options) <= set(possible):
        raise ValueError("Lucky Item Chest offer contradicts its recommendation table")


def parse_observed_offer(data, value):
    if value is None:
        return None
    if (type(value) is not dict or set(value) != {"chest_id", "champion_id", "options"}
            or type(value["options"]) not in (list, tuple)):
        raise ValueError("Lucky Item Chest observation fields differ")
    offer = LuckyChestOffer(value["chest_id"], value["champion_id"], tuple(value["options"]))
    validate_offer(data, offer)
    return offer


def plan_offer(player, chest, champion_id):
    if player.lucky_chest_offer is not None:
        raise ValueError("a Lucky Item Chest offer is already pending")
    if player.native_artifact_ledger is None or not player.native_artifact_ledger.known:
        raise ValueError("Lucky Item Chest requires known owned inventory")
    available = choices_for(player.data, chest.id, champion_id)
    count = player.data.native_lucky_chests["Chests"][chest.id]["Count"]
    operation = len(player.native_artifact_ledger.operations)
    rng = random.Random(f"set18-lucky-chest:{player.avatar_seed}:{player.player_id}:{operation}")
    return LuckyChestOffer(chest.id, champion_id, tuple(rng.sample(available, count)))

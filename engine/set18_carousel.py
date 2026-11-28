"""Seeded carousel contents from the pinned stage configuration."""

from collections import Counter

from engine.schema import RealmOffering


def _weighted(rng, pairs):
    names, weights = zip(*pairs, strict=True)
    return rng.choices(names, weights=weights, k=1)[0]


def _layout(rng, catalog, stage):
    identity = _weighted(rng, catalog["Stages"][stage])
    return catalog["Layouts"][identity]


def _champion_id(pool, rng, row, used):
    for spec in row["Choices"]:
        exclude = set(spec["Excluded"])
        if row["Unique"]:
            exclude.update(used)
        options = [identity for identity in pool.available_in_tier(spec["Tier"]) if identity not in exclude]
        if options:
            if pool.config.shop_draw_weighting == "by_copies":
                return rng.choices(options, weights=[pool.remaining(identity) for identity in options], k=1)[0]
            return rng.choice(options)
    return None


def _matches_tag(tags, wanted):
    return any(tag == wanted or tag.startswith(f"{wanted}.") for tag in tags)


def _item_ids(items, tags, row, round_key, used):
    exclude = {identity for rule in row.get("RoundExclusions", ()) if round_key >= tuple(rule["From"])
               for identity in rule["Items"]}
    if row["Unique"]:
        exclude.update(used)
    if "Item" in row:
        return [row["Item"]] if row["Item"] in items and row["Item"] not in exclude else []
    components = [Counter(recipe) for recipe in row["Components"]]
    return [identity for identity, native_tags in tags.items()
            if identity not in exclude
            and all(_matches_tag(native_tags, tag) for tag in row["Required"])
            and not any(_matches_tag(native_tags, tag) for tag in row["Excluded"])
            and all(recipe <= Counter(items[identity].recipe) for recipe in components)]


def generate(data, pool, round_id, rng):
    spec = data.native_schedule["Carousel"]
    stage = str(round_id.stage)
    if (fallback := spec.get("FallbackStages")) is None:
        # Older imported schedules lack a captured fallback.
        stage = str(min(round_id.stage, max(map(int, spec["CountOdds"]))))
        fallback = dict.fromkeys(("CountOdds", "Champions", "Items"), stage)
    count = _weighted(rng, spec["CountOdds"].get(stage) or spec["CountOdds"][fallback["CountOdds"]])
    champion_stage = stage if stage in spec["Champions"]["Stages"] else fallback["Champions"]
    item_stage = stage if stage in spec["Items"]["Stages"] else fallback["Items"]
    champions = _layout(rng, spec["Champions"], champion_stage)
    items = _layout(rng, spec["Items"], item_stage)
    round_key = (round_id.stage, round_id.round)
    item_tags = ({key.rsplit(".", 1)[-1]: tags for key, tags in data.loot_rules.native_item_tags.items()
                  if key.rsplit(".", 1)[-1] in data.items} if data.loot_rules else {})
    used_champions = set()
    used_items = set()
    offerings = []
    try:
        for champion_row, item_row in zip(champions[:count], items[:count], strict=True):
            identity = _champion_id(pool, rng, champion_row, used_champions)
            if identity is None:
                continue
            candidates = _item_ids(data.items, item_tags, item_row, round_key, used_items)
            item = rng.choice(candidates) if candidates else None
            pool.take(identity)
            offerings.append(RealmOffering(identity, item))
            used_champions.add(identity)
            if item is not None:
                used_items.add(item)
    except Exception:
        for offering in offerings:
            pool.return_to_pool(offering.champion_id)
        raise
    return offerings

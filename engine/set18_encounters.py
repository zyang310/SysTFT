"""Opening encounter selection and owner-side effects for the native schedule."""

from engine.economy import RoundId
from engine.items import emblem_trait_id


def choose(entries, rng):
    return rng.choices(entries, weights=[entry["Weight"] for entry in entries], k=1)[0]


def _starter(match, player, tier, copies, seen):
    candidates = [identity for identity in match.pool.available_in_tier(tier)
                  if identity not in seen and match.pool.remaining(identity) >= copies]
    if not candidates:
        return
    identity = match.rng.choice(candidates)
    for _ in range(copies):
        player.grant_champion(identity, match.pool)
    seen.add(identity)


def _grant_anvils(match, player, program):
    from engine.native_loot_match import grant_anvil

    catalog = match.data.native_loot_anvils or {}
    key = next((key for key in catalog if key.endswith(f".{program['Item']}")), None)
    if key is None:
        return
    for _ in range(program["Count"]):
        grant_anvil(player, key, match.rng, lambda owner, offered, rng: match._pick_component(owner, offered, anvil=True, rng=rng))


def _grant_emblems(match, player, count):
    # The native target rules draw an origin, a class and one further emblem.
    groups = [[], []]
    for item in sorted(match.data.items.values(), key=lambda row: row.id):
        trait = emblem_trait_id(item)
        if trait is not None and player.can_add_item(item.id):
            groups[int(match.data.traits[trait].category == "class")].append((item.id, trait))
    choices = []
    for group in (*groups, [*groups[0], *groups[1]]):
        available = [(item, trait) for item, trait in group if trait not in choices and player.can_add_item(item)]
        if available and len(choices) < count:
            item, trait = match.rng.choice(available)
            player.add_item(item)
            choices.append(trait)


def start(match, program):
    kind = program["Kind"]
    for player in match.living_players:
        count = program["Count"] if kind == "starters" else 1
        tier = program["Tier"] if kind == "starters" else 1
        copies = 3 if kind == "upgrade_starter" and program["Level"] == 2 else 1
        seen = set()
        for _ in range(count):
            _starter(match, player, tier, copies, seen)
        if kind == "anvils":
            _grant_anvils(match, player, program)
        elif kind == "emblems":
            _grant_emblems(match, player, program["Count"])
        elif kind == "cheaper_levels":
            player.encounter_xp_delta = program["Delta"]


def round_start(match):
    if match.opening_encounter is None:
        return
    program = match.opening_encounter["Program"]
    kind = program["Kind"]
    current = match.round_id
    if (current.stage > 1 and current.round == 1
            and kind in ("gold_subscription", "reroll_subscription")
            and current not in match._encounter_reward_rounds):
        match._encounter_reward_rounds.add(current)
        if kind == "gold_subscription":
            scale, weights = zip(*program["Odds"], strict=True)
            gold = int(current.stage * match.rng.choices(scale, weights=weights, k=1)[0])
            for player in match.living_players:
                player.gold += gold
        else:
            for player in match.living_players:
                player.free_rerolls += current.stage + program["Extra"]
    if kind == "final_showdown" and len(match.living_players) == 2 and not match._encounter_showdown_paid:
        match._encounter_showdown_paid = True
        for player in match.living_players:
            player.gold += program["Gold"]


def augment_tier(match, normal):
    if normal is None or match.opening_encounter is None:
        return normal
    program = match.opening_encounter["Program"]
    if program["Kind"] != "augment_tier":
        return normal
    rounds = tuple(RoundId(*round_) for round_ in match.config.augments.rounds)
    selection = program["Rounds"]
    if selection == "all" or match.round_id == rounds[0 if selection == "first" else -1]:
        return program["Tier"]
    return normal

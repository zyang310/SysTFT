"""Native Blossom commerce and earned Wisp offers."""

from dataclasses import dataclass

UPGRADED_PARENTS = {
    "DA_18_YordleSpirit_Upgrade": "DA_18_YordleSpirit",
    "DA_18_BackrowStar_Upgrade": "DA_18_BackrowStar",
    "DA_Barrier18_Upgrade": "DA_Barrier18",
    "DA_18_LightningStrike_Upgrade": "DA_18_LightningStrike",
    "DA_18_Tremors_Upgrade": "DA_18_Tremors",
    "DA_ManaRichSoil18_Upgrade": "DA_ManaRichSoil18",
    "DA_18_LightningStorm_Upgrade": "DA_18_LightningStorm",
    "DA_Ironwood18_Upgrade": "DA_Ironwood18",
    "DA_StandAlone18_Upgrade": "DA_StandAlone18",
    "DA_PetrifyShields18_Upgrade": "DA_PetrifyShields18",
    "DA_IronCore18_Upgrade": "DA_IronCore18",
    "DA_Downpour18_Upgrade": "DA_Downpour18",
    "DA_18_KillingFrenzy_Upgrade": "DA_18_KillingFrenzy",
    "DA_Cutpurse18_Upgrade": "DA_Cutpurse18",
    "DA_Combust18_Upgrade": "DA_Combust18",
    "DA_TreetopArchers_Upgrade": "DA_TreetopArchers",
    "DA_FlashFire18_Upgrade": "DA_FlashFire18",
    "DA_StartingTown18_Upgrade": "DA_StartingTown18",
    "DA_BorderVillage18_Upgrade": "DA_BorderVillage18",
    "DA_MiddlePath18_Upgrade": "DA_MiddlePath18",
    "DA_SearchParty18_Upgrade": "DA_SearchParty18",
    "DA_Smurfing18_Upgrade": "DA_Smurfing18",
    "DA_TrophyHunter18_Upgrade": "DA_TrophyHunter18",
}
PRISMATIC_PARENTS = {
    "DA_Barrier18_Prismatic": "DA_Barrier18",
    "DA_18_Tremors_Prismatic": "DA_18_Tremors",
    "DA_18_LightningStorm_Prismatic": "DA_18_LightningStorm",
    "DA_StandAlone18_Prismatic": "DA_StandAlone18",
    "DA_Downpour18_Prismatic": "DA_Downpour18",
    "DA_Combust18_Prismatic": "DA_Combust18",
    "DA_TreetopArchers_Prismatic": "DA_TreetopArchers",
}

PRISMATIC_STANDALONE = {
    "DA_18_Counterspell_Prismatic": "wisp_combat_counterspell",
    "DA_18_Hummingbird_Prismatic": "wisp_combat_hummingbird",
    "DA_18_TatteredArmor_Prismatic": "wisp_combat_tattered_armor",
    "DA_18_UltraAscension_Prismatic": "wisp_combat_ultra_ascension",
    "DA_Blaze18_Prismatic": "wisp_combat_blaze",
    "DA_CloneCompanion18_Prismatic": "wisp_combat_clone_companion",
    "DA_GiantsAura18_Prismatic": "wisp_combat_giants_aura",
    "DA_Hireling18_Prismatic": "wisp_combat_hireling",
    "DA_Hugify18_Prismatic": "wisp_combat_hugify",
    "DA_LateBloomer18_Prismatic": "wisp_combat_late_bloomer",
    "DA_PhantomArmor18_Prismatic": "wisp_combat_phantom_armor",
    "DA_Truce18_Prismatic": "wisp_combat_truce",
    "DA_Lucky718_Prismatic": "wisp_instant_rerolls",
}


def validate_definition(data, definition):
    from engine.wisps import _require

    if definition.variant == "base":
        _require(
            definition.id not in UPGRADED_PARENTS
            and definition.id not in PRISMATIC_PARENTS
            and definition.id not in PRISMATIC_STANDALONE,
            "upgraded Wisp cannot alias a base identity",
        )
        return
    if definition.variant == "prismatic":
        if definition.id in PRISMATIC_STANDALONE:
            _require(definition.effect_id == PRISMATIC_STANDALONE[definition.id],
                     "unsupported prismatic Wisp program")
            return
        parent = data.wisps.get(PRISMATIC_PARENTS.get(definition.id))
        _require(
            parent is not None and parent.variant == "base"
            and parent.effect_id == definition.effect_id and parent.params.keys() == definition.params.keys(),
            "unsupported prismatic Wisp identity/parent/source",
        )
        return
    parent = data.wisps.get(UPGRADED_PARENTS.get(definition.id))
    _require(
        definition.variant == "upgraded"
        and parent is not None
        and parent.variant == "base"
        and parent.effect_id == definition.effect_id
        and (parent.params == definition.params
             or (definition.effect_id.startswith("wisp_combat_")
                 and parent.params.keys() == definition.params.keys())
             or (definition.id == "DA_FlashFire18_Upgrade"
                 and set(definition.params) == {"FireSlots"})),
        "unsupported upgraded Wisp identity/parent/source",
    )


def enabled(data):
    return any(d.variant == "upgraded" for d in getattr(data, "wisps", {}).values())


@dataclass(frozen=True)
class CommerceQuote:
    tier: int | None
    limit: int
    refund_gold: int
    upgraded_context: bool


def blossom_breakpoint(player):
    from engine.traits import active_traits

    return active_traits(player.board_units, player.data).get("DA_18_Blossom")


def live_commerce(player):
    from engine.wisps import _require

    trait = player.data.traits.get("DA_18_Blossom")
    natural_count = player.trait_progress.get("blossom_natural_tier")
    active = (trait.active_breakpoint(int(natural_count)) if natural_count is not None and trait
              else blossom_breakpoint(player))
    if active is None:
        return CommerceQuote(None, 1, 0, False)
    p = active.params
    authored = p.get("BlossomNative")
    if authored is not None and authored["Prismatic"] and natural_count is not None:
        return CommerceQuote(active.count, authored["PurchaseLimit"], authored["RefundGold"], True)
    if authored is not None:
        _require(authored["Count"] == active.count and not authored["Prismatic"], "unsupported Blossom overflow")
    _require(not p.get("UnsupportedWispOverflow"), "unsupported Blossom overflow")
    _require(p.get("UpgradeWispContext") == 1, "unknown active Blossom modifiers")
    limit = p.get("MaxWispPurchasesPerRound")
    _require(
        type(limit) in (int, float) and limit in (1, 2),
        "unsupported Blossom purchase selector",
    )
    refund = p.get("GoldPerCharmPurchased", 0)
    _require(
        type(refund) in (int, float) and refund >= 0 and int(refund) == refund,
        "invalid Blossom refund source",
    )
    if authored is not None:
        _require(authored["PurchaseLimit"] == limit and authored["RefundGold"] == refund,
                 "Blossom commerce sources disagree")
    return CommerceQuote(active.count, int(limit), int(refund), True)


def native_shop_rules(data):
    trait = data.traits.get("DA_18_Blossom")
    return trait.breakpoints[0].params.get("BlossomShopNative") if trait and trait.breakpoints else None


def natural_offer(player, round_id, *, is_pvp):
    """Draw one supported charm on an eligible new shop revision."""
    import random

    from engine.wisps import KnownBaseWispOffer

    trait = player.data.traits.get("DA_18_Blossom")
    rules = native_shop_rules(player.data)
    current = (round_id.stage, round_id.round)
    if not is_pvp or rules is None or current < tuple(rules["StartRound"]):
        return None
    state = player.wisp_state
    if state.offer is not None:
        return state.offer
    if not state.context_known or not state.history_known or state.round_id != current:
        return None
    progress = player.trait_progress
    progress.setdefault("blossom_natural_tier", 0)
    quote = live_commerce(player)
    if state.purchases_used >= quote.limit:
        return None
    revision = player.shop.revision
    last_revision = int(progress.get("blossom_wisp_last_revision", revision - 1))
    if last_revision >= revision:
        return None
    progress["blossom_wisp_last_revision"] = revision
    active = trait.active_breakpoint(quote.tier) if quote.tier is not None else None
    cadence = 2 if active is None else active.params["BlossomNative"]["ShopsPerWisp"]
    refreshes = int(progress.get("blossom_wisp_refreshes", 0)) + revision - last_revision
    progress["blossom_wisp_refreshes"] = refreshes
    if refreshes < cadence:
        return None
    phases = {2: ("Early", "EarlyMid"), 3: ("EarlyMid", "Mid", "MidLate"),
              4: ("MidLate",), 5: ("Late",)}.get(round_id.stage, ("VeryLate",))
    stage_tags = {f"Charm.Round.{phase}" for phase in phases}
    prefix = "Charm.Round."
    wanted = wisp_variant(player, quote)
    candidates = []
    for item in player.data.wisps.values():
        if item.variant != wanted or item.price_gold > player.gold or item.id in state.purchase_definitions:
            continue
        tags = rules["ShopTags"].get(item.id, ())
        if any(tag.startswith(prefix) for tag in tags) and not stage_tags.intersection(tags):
            continue
        candidates.append(item)
    if not candidates:
        return None
    rng = random.Random(f"blossom:{player.avatar_seed}:{player.player_id}:{revision}")
    count = rng.choices(range(len(rules["OfferCountOdds"])), weights=rules["OfferCountOdds"])[0]
    progress["blossom_wisp_refreshes"] = 0
    if not count:
        return None
    chosen = rng.choice(sorted(candidates, key=lambda item: item.id))
    return KnownBaseWispOffer(chosen.id, chosen.variant, current, revision,
                              f"blossom:{player.player_id}:{revision}")


def record_blossom_combat(player):
    if native_shop_rules(player.data) is not None:
        active = blossom_breakpoint(player)
        player.trait_progress["blossom_natural_tier"] = float(active.count if active else 0)


def wisp_variant(player, quote):
    if not quote.upgraded_context:
        return "base"
    trait = player.data.traits.get("DA_18_Blossom")
    active = trait.active_breakpoint(quote.tier) if trait and quote.tier is not None else None
    native = active.params.get("BlossomNative", {}) if active else {}
    if native.get("Prismatic") and any(row.variant == "prismatic" for row in player.data.wisps.values()):
        return "prismatic"
    return "upgraded"


def validate_current_context(player, state, offer=None):
    from engine.wisps import _require

    quote = live_commerce(player)
    offer = state.offer if offer is None else offer
    if quote.upgraded_context:
        wanted = wisp_variant(player, quote)
        _require(
            offer is None or offer.variant == wanted,
            f"live Blossom requires a source-bound {wanted} Wisp",
        )
        _require(
            state.blossom_context_known and not state.base_no_modifiers_known,
            "active Blossom requires known live commerce context",
        )
    else:
        _require(
            state.base_no_modifiers_known and not state.blossom_context_known,
            "unknown/applicable Wisp modifiers",
        )
    offer = state.offer if offer is None else offer
    if offer is not None and offer.variant in {"upgraded", "prismatic"}:
        _require(
            quote.upgraded_context and state.upgrade_eligible is True,
            "upgraded Wisp requires known eligible live Blossom context",
        )
    return quote


def policy_facts(player):
    """Inactive known facts only. Active offers retain fixed-policy rejection."""
    from engine.wisps import _require

    s = player.wisp_state
    _require(s.context_known and s.history_known, "unknown Wisp commerce history")
    _require(
        s.purchases_used != 2 or all(x is not None for x in s.purchase_definitions),
        "unknown two-purchase source history cannot project",
    )
    vocabulary = {
        k: (i + 1) / (len(player.data.wisps) + 1)
        for i, k in enumerate(sorted(player.data.wisps))
    }
    ids = [0 if k is None else vocabulary[k] for k in s.purchase_definitions]
    return (
        s.purchases_used / 2,
        float(s.base_no_modifiers_known),
        float(s.blossom_context_known),
        float(s.upgrade_eligible is not None),
        float(s.upgrade_eligible is True),
        float(len(s.purchase_definitions) == s.purchases_used),
        *(ids + [0] * (2 - len(ids))),
    )


def seed_fact(player):
    if not enabled(player.data):
        return ()
    s = player.wisp_state
    if (
        s.context_known
        and s.history_known
        and s.purchases_used == 0
        and s.base_no_modifiers_known
        and not s.blossom_context_known
        and s.upgrade_eligible is None
        and s.offer is None
    ):
        return ()
    return (
        s.context_known,
        s.history_known,
        s.purchases_used,
        s.base_no_modifiers_known,
        s.blossom_context_known,
        s.upgrade_eligible,
        s.purchase_definitions,
        None if s.offer is None else (s.offer.definition_id, s.offer.variant),
    )


def validate_history_count(data, state):
    from engine.wisps import _require

    _require(
        type(state.purchases_used) is int
        and state.purchases_used in ((0, 1, 2) if enabled(data) else (0, 1)),
        "unsupported Wisp purchase history",
    )


def validate_fixed_facts(player):
    if not enabled(player.data):
        return
    from engine.wisps import _require, validate_wisp_state

    s = player.wisp_state
    validate_wisp_state(
        player.data, s, shop_revision=player.shop.revision, slots=player.shop.slots
    )
    actual_natural = s.offer is not None and s.offer is getattr(player, "_natural_wisp_offer", None)
    _require(
        s.context_known
        and s.history_known
        and ((s.offer is None and s.hidden_reservation == "none")
             or (actual_natural and s.hidden_reservation == "known"))
        and (s.base_no_modifiers_known or s.blossom_context_known),
        "active or unknown Wisp commerce outside fixed-policy projection",
    )
    policy_facts(player)


def paid_history_supported(data, state):
    """Do not widen historical source-absent/base-only owned-fact admission."""
    return type(state.purchases_used) is int and (
        state.purchases_used == 1 or (state.purchases_used == 2 and enabled(data))
    )

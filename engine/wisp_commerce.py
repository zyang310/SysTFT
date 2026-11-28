"""Qualified externally known upgrade commerce; no offers or eligibility generation."""

from dataclasses import dataclass

UPGRADED_PARENTS = {
    "DA_StartingTown18_Upgrade": "DA_StartingTown18",
    "DA_BorderVillage18_Upgrade": "DA_BorderVillage18",
    "DA_MiddlePath18_Upgrade": "DA_MiddlePath18",
    "DA_SearchParty18_Upgrade": "DA_SearchParty18",
    "DA_Smurfing18_Upgrade": "DA_Smurfing18",
    "DA_TrophyHunter18_Upgrade": "DA_TrophyHunter18",
}


def validate_definition(data, definition):
    from engine.wisps import _require

    if definition.variant == "base":
        _require(
            definition.id not in UPGRADED_PARENTS,
            "upgraded Wisp cannot alias a base identity",
        )
        return
    parent = data.wisps.get(UPGRADED_PARENTS.get(definition.id))
    _require(
        definition.variant == "upgraded"
        and parent is not None
        and parent.variant == "base"
        and parent.effect_id == definition.effect_id
        and parent.params == definition.params,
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


def live_commerce(player):
    from engine.traits import active_traits
    from engine.wisps import _require

    active = active_traits(player.board_units, player.data).get("DA_18_Blossom")
    if active is None:
        return CommerceQuote(None, 1, 0, False)
    p = active.params
    authored = p.get("BlossomNative")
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


def validate_current_context(player, state, offer=None):
    from engine.wisps import _require

    quote = live_commerce(player)
    offer = state.offer if offer is None else offer
    if quote.upgraded_context:
        _require(
            offer is None or offer.variant == "upgraded",
            "live Blossom requires a source-bound upgraded Wisp",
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
    if offer is not None and offer.variant == "upgraded":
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
    _require(
        s.context_known
        and s.history_known
        and s.offer is None
        and s.hidden_reservation == "none"
        and (s.base_no_modifiers_known or s.blossom_context_known),
        "active or unknown Wisp commerce outside fixed-policy projection",
    )
    policy_facts(player)


def paid_history_supported(data, state):
    """Do not widen historical source-absent/base-only owned-fact admission."""
    return type(state.purchases_used) is int and (
        state.purchases_used == 1 or (state.purchases_used == 2 and enabled(data))
    )

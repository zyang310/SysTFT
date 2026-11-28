"""Typed reserved shop offers and the bounded Search Party owned fact."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType

from engine.wisp_commerce import paid_history_supported


def _require(ok, message):
    if not ok:
        from engine.wisps import WispError

        raise WispError(message)


def _round(value):
    from engine.wisps import _round as normalize

    return normalize(value)


def _int(value, name, minimum=1):
    try:
        valid = type(value) in (int, float) and value == int(value) and value >= minimum
    except (OverflowError, ValueError):
        valid = False
    _require(valid, f"invalid {name}")
    return int(value)


@dataclass(frozen=True)
class ShopOffer:
    champion_id: str
    star_level: int = 1


@dataclass(frozen=True)
class UnknownShopOffer:
    champion_id: str | None = None


@dataclass(frozen=True)
class ShopGuarantee:
    definition_id: str
    purchase_round: tuple[int, int]
    offer_token: str
    purchase_revision: int

    def __post_init__(self):
        object.__setattr__(self, "purchase_round", _round(self.purchase_round))


@dataclass(frozen=True)
class ShopGuaranteeState:
    history_known: bool
    pending: ShopGuarantee | None


@dataclass(frozen=True)
class StarredShopCapability:
    definition_id: str
    target_cost_tier: int
    star_level: int


@dataclass(frozen=True)
class GuaranteeCapability:
    definition_id: str
    target_cost_tier: int


@dataclass(frozen=True)
class ShopOfferCapabilities:
    starred: object
    guarantees: object

    @property
    def enabled(self):
        return bool(self.starred or self.guarantees)

    @property
    def starred_enabled(self):
        return bool(self.starred)

    @property
    def guarantee_enabled(self):
        return bool(self.guarantees)

    @property
    def max_offer_star(self):
        return max((v.star_level for v in self.starred.values()), default=1)

    @property
    def guarantee_target_tier(self):
        values = {v.target_cost_tier for v in self.guarantees.values()}
        _require(len(values) <= 1, "ambiguous Search Party target tier")
        return next(iter(values), None)


def compile_shop_offer_capabilities(data):
    stars, guarantees = {}, {}
    for ident, definition in getattr(data, "wisps", {}).items():
        if definition.effect_id not in (
            "wisp_starred_fixed_tier_shop",
            "wisp_search_party",
        ):
            continue
        _require(
            ident == definition.id,
            "invalid shop Wisp definition",
        )
        from engine.wisp_commerce import validate_definition

        validate_definition(data, definition)
        tier = _int(definition.params.get("TargetCostTier"), "TargetCostTier")
        _require(tier in data.config.pool_sizes, "unsupported shop target tier")
        if definition.effect_id == "wisp_starred_fixed_tier_shop":
            star = _int(definition.params.get("OfferStarLevel"), "OfferStarLevel")
            _require(star == 2, "unsupported authored shop star")
            stars[ident] = StarredShopCapability(ident, tier, star)
        else:
            guarantees[ident] = GuaranteeCapability(ident, tier)
    result = ShopOfferCapabilities(
        MappingProxyType(stars), MappingProxyType(guarantees)
    )
    _ = result.guarantee_target_tier
    return result


def offer_copies(offer):
    _require(
        isinstance(offer, ShopOffer)
        and type(offer.star_level) is int
        and offer.star_level in (1, 2),
        "unknown or unsupported shop offer",
    )
    return 3 ** (offer.star_level - 1)


def offer_price(data, offer):
    return data.champions[offer.champion_id].cost * offer_copies(offer)


def validate_shop_offers(data, offers, *, slots=None):
    caps = compile_shop_offer_capabilities(data)
    if caps.enabled:
        _require(len(offers) == data.config.shop_slots, "invalid typed shop width")
    for offer in offers:
        if offer is None:
            continue
        _require(
            type(offer) in (ShopOffer, UnknownShopOffer), "invalid typed shop offer"
        )
        cid = offer.champion_id
        _require(
            cid is None
            and isinstance(offer, UnknownShopOffer)
            or type(cid) is str
            and cid in data.champions,
            "invalid shop champion",
        )
        if isinstance(offer, ShopOffer):
            offer_copies(offer)
            _require(
                offer.star_level == 1 or caps.starred_enabled,
                "starred shop capability absent",
            )
    if slots is not None:
        _require(
            tuple(slots) == tuple(None if x is None else x.champion_id for x in offers),
            "shop IDs and typed offers differ",
        )


def fresh_shop_guarantee_state(data):
    return ShopGuaranteeState(True, None)


def unknown_shop_guarantee_state(data):
    return ShopGuaranteeState(
        not compile_shop_offer_capabilities(data).guarantee_enabled, None
    )


def validate_shop_guarantee_state(data, state, *, round_id=None):
    _require(
        type(state) is ShopGuaranteeState and type(state.history_known) is bool,
        "invalid shop guarantee state",
    )
    _require(
        state.history_known or state.pending is None,
        "unknown guarantee cannot contain pending fact",
    )
    if state.pending is not None:
        p = state.pending
        _require(
            type(p) is ShopGuarantee
            and type(p.definition_id) is str
            and p.definition_id in compile_shop_offer_capabilities(data).guarantees,
            "unsupported shop guarantee",
        )
        _round(p.purchase_round)
        _require(
            type(p.offer_token) is str and bool(p.offer_token),
            "invalid guarantee token",
        )
        _require(
            type(p.purchase_revision) is int and p.purchase_revision >= 0,
            "invalid guarantee revision",
        )
        if round_id is not None:
            _require(
                p.purchase_round == _round(round_id), "shop guarantee is not current"
            )
    return state


def shop_offer_state_to_primitive(data, offers, guarantee_state):
    validate_shop_offers(data, offers)
    validate_shop_guarantee_state(data, guarantee_state)
    rows = [
        None
        if x is None
        else {"champion_id": x.champion_id, "star_level": x.star_level}
        if isinstance(x, ShopOffer)
        else {"champion_id": x.champion_id, "unknown": True}
        for x in offers
    ]
    p = guarantee_state.pending
    pending = (
        None
        if p is None
        else {
            "definition_id": p.definition_id,
            "purchase_round": list(p.purchase_round),
            "offer_token": p.offer_token,
            "purchase_revision": p.purchase_revision,
        }
    )
    return {
        "offers": rows,
        "guarantee": {
            "history_known": guarantee_state.history_known,
            "pending": pending,
        },
    }


def shop_offer_state_from_primitive(data, raw, *, slots, wisp_state):
    caps = compile_shop_offer_capabilities(data)
    if raw is None:
        offers = (
            tuple(UnknownShopOffer(cid) for cid in slots)
            if caps.enabled
            else tuple(None if cid is None else ShopOffer(cid) for cid in slots)
        )
        return offers, unknown_shop_guarantee_state(data)
    _require(
        type(raw) is dict and set(raw) == {"offers", "guarantee"},
        "invalid shop offer envelope",
    )
    _require(type(raw["offers"]) is list, "invalid shop offer rows")
    offers = []
    for row in raw["offers"]:
        if row is None:
            offers.append(None)
        elif type(row) is dict and set(row) == {"champion_id", "star_level"}:
            offers.append(ShopOffer(row["champion_id"], row["star_level"]))
        elif (
            type(row) is dict
            and set(row) == {"champion_id", "unknown"}
            and row["unknown"] is True
        ):
            offers.append(UnknownShopOffer(row["champion_id"]))
        else:
            _require(False, "invalid shop offer row")
    g = raw["guarantee"]
    _require(
        type(g) is dict and set(g) == {"history_known", "pending"},
        "invalid shop guarantee envelope",
    )
    p = g["pending"]
    if p is not None:
        _require(
            type(p) is dict
            and set(p)
            == {"definition_id", "purchase_round", "offer_token", "purchase_revision"},
            "invalid pending shop guarantee",
        )
        p = ShopGuarantee(**p)
    state = ShopGuaranteeState(g["history_known"], p)
    validate_shop_offers(data, offers, slots=slots)
    validate_shop_guarantee_state(data, state)
    if (
        getattr(wisp_state, "offer", None) is not None
        or getattr(wisp_state, "hidden_reservation", None) == "unknown"
    ):
        _require(
            isinstance(offers[-1], UnknownShopOffer) and offers[-1].champion_id is None,
            "hidden shop metadata must be redacted",
        )
    return tuple(offers), state


def public_shop_offer_state(data, offers, guarantee_state, *, wisp_state):
    public = list(offers)
    if (
        getattr(wisp_state, "offer", None) is not None
        or getattr(wisp_state, "hidden_reservation", None) == "unknown"
    ):
        public[-1] = UnknownShopOffer(None)
    ids = tuple(None if x is None else x.champion_id for x in public)
    return ids, shop_offer_state_to_primitive(data, public, guarantee_state)


def validate_shop_offer_policy_projection(player, round_id):
    caps = compile_shop_offer_capabilities(player.data)
    if not caps.enabled:
        return
    _round(round_id)
    validate_shop_offers(player.data, player.shop.offers)
    _require(
        not any(isinstance(x, UnknownShopOffer) for x in player.shop.offers),
        "unknown shop offer metadata",
    )
    validate_shop_guarantee_state(
        player.data, player.shop_guarantee_state, round_id=round_id
    )
    _require(
        player.shop_guarantee_state.history_known, "unknown shop guarantee history"
    )


def expire_shop_guarantee(player, round_id, reason):
    state = player.shop_guarantee_state
    validate_shop_guarantee_state(player.data, state)
    if state.pending is not None and state.pending.purchase_round <= _round(round_id):
        player.shop_guarantee_state = ShopGuaranteeState(state.history_known, None)


@dataclass(frozen=True)
class SearchPartyReceipt:
    definition_id: str
    purchase_key: tuple
    round_id: tuple[int, int]
    revision_before: int
    revision_after: int
    target_cost_tier: int
    reason: str
    slot_index: int | None
    replacement_offer: ShopOffer | None


def publish_search_party_receipt(receipt):
    """Observation-only seam; committers ignore its return value."""


@dataclass(frozen=True)
class SearchPartyTransform:
    offers: tuple
    pool: tuple
    rng: tuple
    receipt: SearchPartyReceipt | None


def prepare_search_party_transform(
    data,
    offers,
    pool,
    rng,
    guarantee_state,
    *,
    native_trait=None,
    revision_before=0,
    revision_after=None,
):
    import random

    validate_shop_offers(data, offers)
    validate_shop_guarantee_state(data, guarantee_state)
    _require(
        not any(isinstance(x, UnknownShopOffer) for x in offers),
        "unknown offer cannot be transformed",
    )
    p = guarantee_state.pending
    detached, local = pool.detached(), random.Random()
    local.setstate(rng.getstate())
    if p is None:
        return SearchPartyTransform(
            tuple(offers),
            tuple(sorted(detached.snapshot().items())),
            local.getstate(),
            None,
        )
    tier = (
        compile_shop_offer_capabilities(data)
        .guarantees[p.definition_id]
        .target_cost_tier
    )
    final, index, replacement = list(offers), None, None
    if any(
        x is not None and data.champions[x.champion_id].cost == tier for x in offers
    ):
        reason = "already_satisfied"
    else:
        index = len(final) - 1
        old = final[index]
        if old is not None:
            detached.return_to_pool(old.champion_id, offer_copies(old))
        replacement = detached.draw_offer(tier, local, native_trait=native_trait)
        if replacement is None:
            detached = pool.detached()
            local.setstate(rng.getstate())
            reason = "scarce"
        else:
            final[index], reason = replacement, "forced"
    key = (p.definition_id, p.purchase_round, p.offer_token, p.purchase_revision)
    receipt = SearchPartyReceipt(
        p.definition_id,
        key,
        p.purchase_round,
        revision_before,
        revision_before + 1 if revision_after is None else revision_after,
        tier,
        reason,
        index,
        replacement,
    )
    return SearchPartyTransform(
        tuple(final),
        tuple(sorted(detached.snapshot().items())),
        local.getstate(),
        receipt,
    )


def validate_owned_shop_offer_facts(player):
    """Validate reconstructed owned facts without allocation or authorization."""
    if not compile_shop_offer_capabilities(player.data).enabled:
        return
    state = player.shop.guarantee_state
    validate_shop_guarantee_state(player.data, state)
    validate_shop_offers(player.data, player.shop.offers)
    p = state.pending
    if p is None:
        return
    _require(
        p.purchase_revision < player.shop.revision,
        "guarantee purchase revision is not consumed",
    )
    wisp = player.wisp_state
    if wisp.history_known and wisp.round_id == p.purchase_round:
        _require(paid_history_supported(player.data, wisp), "guarantee contradicts unused Wisp purchase")
    reward = getattr(player, "wisp_combat_state", None)
    if reward is not None and reward.pending is not None:
        _require(
            reward.pending.purchase_round != p.purchase_round
            or (wisp.history_known and wisp.round_id == p.purchase_round and wisp.purchases_used == 2),
            "two earned baseline Wisp purchases in one round",
        )


def validate_shop_refresh_facts(shop):
    """A low-level refresh needs independent current-round earned facts."""
    if not compile_shop_offer_capabilities(shop.data).guarantee_enabled:
        return
    state = shop.guarantee_state
    validate_shop_guarantee_state(shop.data, state)
    _require(state.history_known, "unknown guarantee history cannot refresh")
    if state.pending is None:
        return
    _require(
        shop.wisp_state.round_id is not None,
        "active guarantee refresh lacks actual round context",
    )
    validate_shop_guarantee_state(shop.data, state, round_id=shop.wisp_state.round_id)
    _require(
        state.pending.purchase_revision < shop.revision,
        "guarantee purchase revision is not consumed",
    )
    if shop.wisp_state.history_known:
        _require(
            paid_history_supported(shop.data, shop.wisp_state),
            "guarantee contradicts unused Wisp purchase",
        )

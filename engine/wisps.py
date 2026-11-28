"""Supplied base-Wisp transactions and ephemeral planning authority (161.47).

The catalog describes two transactions, never a natural offer generator.
Public immutable facts cannot manufacture a live owner planning witness.
"""

from __future__ import annotations

import random
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, fields, is_dataclass, replace
from types import MappingProxyType


class WispError(ValueError):
    """Unsupported, unknown, stale or unauthenticated Wisp operation."""


def _require(value, message):
    if not value:
        raise WispError(message)


def _integer(value, name, minimum=0):
    _require(type(value) is int and value >= minimum, f"invalid {name}")
    return value


def _round(value):
    pair = (value.stage, value.round) if hasattr(value, "stage") else value
    _require(isinstance(pair, (list, tuple)) and len(pair) == 2, "invalid Wisp round")
    return tuple(_integer(v, "Wisp round", 1) for v in pair)


@dataclass(frozen=True)
class KnownBaseWispOffer:
    definition_id: str
    variant: str
    round_id: tuple[int, int]
    shop_revision: int
    token: str

    def __post_init__(self):
        object.__setattr__(self, "round_id", _round(self.round_id))


@dataclass(frozen=True)
class WispOwnerState:
    context_known: bool
    history_known: bool
    round_id: tuple[int, int] | None
    purchases_used: int | None
    base_no_modifiers_known: bool
    offer: KnownBaseWispOffer | None
    hidden_reservation: str
    upgrade_eligible: bool | None = None
    blossom_context_known: bool = False
    purchase_definitions: tuple[str | None, ...] = ()

    def __post_init__(self):
        _require(isinstance(self.purchase_definitions, (tuple, list)), "invalid Wisp purchase definitions")
        object.__setattr__(self, "purchase_definitions", tuple(self.purchase_definitions))
        if self.round_id is not None:
            object.__setattr__(self, "round_id", _round(self.round_id))


@dataclass(frozen=True)
class WispCapability:
    definition_id: str
    variant: str
    price_gold: int
    target_cost_tier: int | None
    effect_id: str = "wisp_fixed_tier_shop"
    fire_slots: int | None = None


def compile_wisp_capabilities(data):
    from engine.wisp_rewards import _number, compile_wisp_reward_capabilities

    rewards = compile_wisp_reward_capabilities(data)
    result = {}
    for ident, definition in getattr(data, "wisps", {}).items():
        _require(
            ident == definition.id,
            "unsupported Wisp definition",
        )
        from engine.wisp_commerce import validate_definition

        validate_definition(data, definition)
        price = definition.price_gold
        _require(type(price) is int and price >= 0
                 and (price > 0 or definition.variant == "upgraded"), "invalid Wisp price")
        tier = fire = None
        if definition.effect_id == "wisp_fixed_tier_shop":
            tier = _number(
                definition.params.get("TargetCostTier"), "tier", integral=True
            )
            _require(tier in data.config.pool_sizes, "unsupported Wisp cost tier")
        elif definition.effect_id == "wisp_inferno_shop":
            fire = _number(
                definition.params.get("FireSlots"), "FireSlots", integral=True
            )
        elif definition.effect_id in (
            "wisp_starred_fixed_tier_shop",
            "wisp_search_party",
        ):
            from engine.shop_offers import compile_shop_offer_capabilities

            caps = compile_shop_offer_capabilities(data)
            cap = caps.starred.get(ident) or caps.guarantees.get(ident)
            _require(cap is not None, "unsupported typed shop Wisp")
            tier = cap.target_cost_tier
        elif (
            definition.effect_id
            in __import__("engine.wisp_ownership", fromlist=["_RULES"])._RULES
        ):
            from engine.wisp_ownership import compile_wisp_ownership_capabilities

            _require(
                ident in compile_wisp_ownership_capabilities(data).definitions,
                "unsupported ownership Wisp",
            )
        elif definition.effect_id == "wisp_instant_rerolls":
            _require(definition.id == "DA_Lucky718_Prismatic" and set(definition.params) == {"Rerolls"},
                     "unsupported instant reroll Wisp")
            _number(definition.params["Rerolls"], "Rerolls", integral=True)
        elif str(definition.effect_id).startswith("wisp_combat_"):
            from engine.wisp_effects import compile_wisp_effect_capabilities

            _require(
                ident in compile_wisp_effect_capabilities(data),
                "unsupported combat Wisp definition",
            )
        else:
            _require(ident in rewards, "unsupported Wisp definition")
        result[ident] = WispCapability(
            ident, definition.variant, price, tier, definition.effect_id, fire
        )
    return MappingProxyType(result)


def fresh_wisp_state(data):
    return WispOwnerState(True, True, None, 0, True, None, "none")


def unknown_wisp_state(data):
    return WispOwnerState(False, False, None, None, False, None, "unknown")


def validate_wisp_state(data, state, *, shop_revision=None, slots=None):
    _require(
        isinstance(state, WispOwnerState), "Wisp facts must be immutable WispOwnerState"
    )
    _require(
        all(
            type(v) is bool
            for v in (
                state.context_known,
                state.history_known,
                state.base_no_modifiers_known,
                state.blossom_context_known,
            )
        ),
        "invalid Wisp knowledge flag",
    )
    _require(state.upgrade_eligible is None or type(state.upgrade_eligible) is bool,
             "invalid upgraded eligibility knowledge")
    _require(len(state.purchase_definitions) <= (state.purchases_used or 0)
             and all(x is None or x in getattr(data, "wisps", {}) for x in state.purchase_definitions),
             "invalid Wisp purchase definition history")
    if state.purchases_used == 2:
        _require(len(state.purchase_definitions) == 2, "two-purchase source history must be explicit")
    if state.round_id is not None:
        _round(state.round_id)
    if state.history_known:
        from engine.wisp_commerce import validate_history_count

        validate_history_count(data, state)
    else:
        _require(
            state.purchases_used is None,
            "unknown Wisp history cannot invent unused allowance",
        )
    _require(
        state.hidden_reservation in ("none", "known", "unknown"),
        "invalid hidden Wisp reservation knowledge",
    )
    if shop_revision is not None:
        _integer(shop_revision, "shop revision")
    if slots is not None and getattr(data, "wisps", {}):
        _require(
            len(slots) == data.config.shop_slots
            and all(cid is None or cid in data.champions for cid in slots),
            "invalid Wisp shop slots",
        )
    if state.offer is not None:
        offer = state.offer
        _require(isinstance(offer, KnownBaseWispOffer), "invalid supplied Wisp offer")
        capability = compile_wisp_capabilities(data).get(offer.definition_id)
        _require(
            capability is not None and capability.variant == offer.variant,
            "unsupported supplied Wisp variant/definition",
        )
        _require(
            state.context_known and state.round_id == offer.round_id,
            "Wisp offer round/context differs",
        )
        _require(
            isinstance(offer.token, str) and bool(offer.token.strip()),
            "Wisp offer token absent",
        )
        _integer(offer.shop_revision, "offer revision")
        _require(
            shop_revision is None or offer.shop_revision == shop_revision,
            "stale Wisp shop revision",
        )
        _require(
            state.hidden_reservation in ("known", "unknown"),
            "active Wisp requires reservation knowledge",
        )
    elif state.context_known:
        _require(
            state.hidden_reservation == "none",
            "inactive known Wisp context has hidden reservation",
        )


def wisp_state_to_primitive(data, state):
    validate_wisp_state(data, state)
    offer = (
        None
        if state.offer is None
        else {f.name: getattr(state.offer, f.name) for f in fields(state.offer)}
    )
    if offer is not None:
        offer["round_id"] = list(offer["round_id"])
    return dict(
        context_known=state.context_known,
        history_known=state.history_known,
        round_id=None if state.round_id is None else list(state.round_id),
        purchases_used=state.purchases_used,
        base_no_modifiers_known=state.base_no_modifiers_known,
        offer=offer,
        hidden_reservation=state.hidden_reservation,
        upgrade_eligible=state.upgrade_eligible,
        blossom_context_known=state.blossom_context_known,
        purchase_definitions=list(state.purchase_definitions),
    )


def wisp_state_from_primitive(data, raw):
    legacy_fields = {f.name for f in fields(WispOwnerState)} - {"upgrade_eligible", "blossom_context_known", "purchase_definitions"}
    if isinstance(raw, dict) and set(raw) == legacy_fields:
        _require(raw.get("purchases_used") in (None, 0, 1)
                 and (raw.get("offer") is None or (isinstance(raw["offer"], dict) and raw["offer"].get("variant") == "base")),
                 "legacy Wisp fields cannot infer upgraded history")
        raw = {**raw, "upgrade_eligible": None, "blossom_context_known": False, "purchase_definitions": []}
    _require(
        isinstance(raw, dict) and set(raw) == {f.name for f in fields(WispOwnerState)},
        "invalid Wisp state fields",
    )
    values = dict(raw)
    if values["offer"] is not None:
        offer = values["offer"]
        _require(
            isinstance(offer, dict)
            and set(offer) == {f.name for f in fields(KnownBaseWispOffer)},
            "invalid Wisp offer fields",
        )
        values["offer"] = KnownBaseWispOffer(**offer)
    result = WispOwnerState(**values)
    validate_wisp_state(data, result)
    return result


def wisp_observation_to_primitive(data, slots, *, revision, state):
    validate_wisp_state(data, state, shop_revision=revision, slots=slots)
    visible = list(slots)
    if state.offer is not None:
        visible[-1] = None
        state = replace(state, hidden_reservation="unknown")
    return tuple(visible), dict(
        shop_revision=revision, state=wisp_state_to_primitive(data, state)
    )


def wisp_observation_from_primitive(data, raw, *, slots):
    if raw is None:
        return 0, unknown_wisp_state(data)
    _require(
        isinstance(raw, dict) and set(raw) == {"shop_revision", "state"},
        "invalid public Wisp envelope",
    )
    revision = _integer(raw["shop_revision"], "shop revision")
    state = wisp_state_from_primitive(data, raw["state"])
    validate_wisp_state(data, state, shop_revision=revision, slots=slots)
    if state.offer is not None:
        _require(
            state.hidden_reservation == "unknown" and slots[-1] is None,
            "public Wisp must redact private reservation",
        )
    return revision, state


def validate_wisp_policy_projection(player, round_id):
    if not getattr(player.data, "wisps", {}):
        return
    from engine.wisp_commerce import validate_fixed_facts

    validate_fixed_facts(player)
    current = _round(round_id)
    state = player.wisp_state
    validate_wisp_state(
        player.data, state, shop_revision=player.shop.revision, slots=player.shop.slots
    )
    actual_natural = state.offer is not None and state.offer is getattr(player, "_natural_wisp_offer", None)
    _require(
        state.context_known
        and state.history_known
        and (state.base_no_modifiers_known or state.blossom_context_known)
        and ((state.offer is None and state.hidden_reservation == "none")
             or (actual_natural and state.hidden_reservation == "known")),
        "active or unknown Wisp context is outside fixed-policy projection",
    )
    _require(
        state.round_id is None or state.round_id <= current,
        "Wisp facts are in a future round",
    )


def before_shop_refresh(shop):
    """Pure admission before any detached resource return/draw."""
    if shop.data is None or not getattr(shop.data, "wisps", {}):
        return
    validate_wisp_state(
        shop.data, shop.wisp_state, shop_revision=shop.revision, slots=shop.slots
    )
    _require(
        shop.wisp_state.context_known
        and shop.wisp_state.hidden_reservation != "unknown",
        "unknown hidden Wisp reservation cannot be released/refreshed",
    )


def refreshed_wisp_state(state):
    return replace(state, offer=None, hidden_reservation="none")


def _frozen(value):
    if isinstance(value, dict) or isinstance(value, MappingProxyType):
        return tuple(sorted((k, _frozen(v)) for k, v in value.items()))
    if isinstance(value, (tuple, list)):
        return tuple(_frozen(v) for v in value)
    if is_dataclass(value):
        return (
            type(value),
            tuple((f.name, _frozen(getattr(value, f.name))) for f in fields(value)),
        )
    return value


def owned_modifier_fingerprint(player):
    from engine.board_transitions import ProjectedUnit
    from engine.rival import compile_rival_capability
    from engine.wisp_rewards import compile_wisp_reward_capabilities

    paid_history = (
        (player.wisp_combat_state,)
        if compile_wisp_reward_capabilities(player.data)
        else ()
    )
    from engine.shop_offers import compile_shop_offer_capabilities

    shop_history = (
        ((player.shop.offers, player.shop.guarantee_state),)
        if compile_shop_offer_capabilities(player.data).enabled
        else ()
    )
    history = (
        (player.rival_progress,)
        if compile_rival_capability(player.data) is not None
        else ()
    )
    from engine.wisp_effects import compile_wisp_effect_capabilities

    combat_effects = (
        (player.wisp_effect_state,)
        if compile_wisp_effect_capabilities(player.data)
        else ()
    )
    from engine.wisp_ownership import private_ownership_identity

    ownership = private_ownership_identity(player)
    from engine.teemo_policy import owned_fingerprint

    native_teemo = owned_fingerprint(player)
    from engine.native_context import owned_inventory_identity

    native_inventory = owned_inventory_identity(player)
    return (
        (
            player.hp,
            player.gold,
            player.level,
            player.xp,
            player.free_rerolls,
            tuple(
                (h, ProjectedUnit.of(u, ownership=bool(ownership)))
                for h, u in sorted(player.board.items())
            ),
            tuple(
                ProjectedUnit.of(u, ownership=bool(ownership))
                if u is not None
                else None
                for u in player.bench
            ),
            tuple(player.item_bag),
            tuple(player.augments),
            _frozen(player.augment_progress),
            _frozen(player.trait_progress),
            player.augment_round,
            player.shop_trait_state,
            tuple(player.augment_offer),
            tuple(player.realm_offer),
            player.taken_offering,
            player.streak_count,
            player.streak_type,
        )
        + history
        + paid_history
        + shop_history
        + combat_effects
        + ownership
        + native_teemo
        + native_inventory
    )


@dataclass(frozen=True)
class VerifiedWispPlanningContext:
    owner_identity: int
    round_id: tuple[int, int]
    shop_revision: int
    offer_token: str
    phase_generation: object
    restore_epoch: object
    modifier_fingerprint: tuple
    authority: object
    commerce_fingerprint: tuple = ()


class WispPlanningAuthority:
    """Private live windows; never serialized or modified by prepare/can."""

    def __init__(self, scope="controlled", round_provider=None):
        self.scope = scope
        self._round_provider = round_provider
        self._windows = {}
        self._contexts = {}
        self._consumed = set()
        self._purchase_counts = {}
        self._heads_consumed = set()

    def open(self, player, round_id):
        current = _round(round_id)
        _require(
            self._round_provider is None or _round(self._round_provider()) == current,
            "planning driver round differs",
        )
        _require(player.alive, "dead owner cannot open Wisp planning")
        old = self._windows.get(id(player))
        if old is not None:
            _require(old[0] == current, "another Wisp planning round is open")
            return
        state = player.wisp_state
        validate_wisp_state(
            player.data,
            state,
            shop_revision=player.shop.revision,
            slots=player.shop.slots,
        )
        _require(
            state.round_id is None or state.round_id <= current, "future Wisp history"
        )
        if state.context_known and state.history_known:
            used = state.purchases_used if state.round_id == current else 0
            used = max(used, self._purchase_counts.get((id(player), current), 0))
            new_round = state.round_id != current
            player.wisp_state = replace(
                state, round_id=current, purchases_used=used,
                offer=None if new_round else state.offer,
                hidden_reservation="none" if new_round else state.hidden_reservation,
                upgrade_eligible=None if new_round else state.upgrade_eligible,
                blossom_context_known=False if new_round else state.blossom_context_known,
                base_no_modifiers_known=True if new_round else state.base_no_modifiers_known,
                purchase_definitions=() if new_round else state.purchase_definitions)
        self._windows[id(player)] = (current, object())

    def install_offer(self, player, offer, *, base_no_modifiers_known=False,
                      upgrade_eligible=None, blossom_context_known=False):
        window = self._windows.get(id(player))
        _require(
            window is not None and player.alive, "no actual owner Wisp planning window"
        )
        _require(
            self._round_provider is None or _round(self._round_provider()) == window[0],
            "stale actual planning round",
        )
        _require(type(base_no_modifiers_known) is bool
                 and type(blossom_context_known) is bool
                 and (upgrade_eligible is None or type(upgrade_eligible) is bool),
                 "invalid supplied Wisp commerce knowledge")
        state = player.wisp_state
        _require(
            state.context_known
            and state.history_known
            and type(state.purchases_used) is int and state.purchases_used in (0, 1, 2)
            and state.hidden_reservation != "unknown",
            "unknown current Wisp history/reservation",
        )
        _require(
            isinstance(offer, KnownBaseWispOffer)
            and offer.round_id == window[0]
            and offer.shop_revision == player.shop.revision,
            "stale/future supplied Wisp offer",
        )
        from engine.wisp_commerce import enabled

        _require(not enabled(player.data)
                 or state.purchases_used >= self._purchase_counts.get((id(player), window[0]), 0),
                 "Wisp history contradicts consumed count")
        state = replace(
            state,
            round_id=window[0],
            base_no_modifiers_known=base_no_modifiers_known,
            upgrade_eligible=upgrade_eligible,
            blossom_context_known=blossom_context_known,
            offer=offer,
            hidden_reservation="known",
        )
        validate_wisp_state(
            player.data,
            state,
            shop_revision=player.shop.revision,
            slots=player.shop.slots,
        )
        from engine.wisp_commerce import validate_current_context

        validate_current_context(player, state)
        _require((id(player), window[0], offer.token) not in self._heads_consumed,
                 "consumed Wisp head token")
        player.wisp_state = state
        return self.reattest(player, base_no_modifiers_known=base_no_modifiers_known,
                             upgrade_eligible=upgrade_eligible,
                             blossom_context_known=blossom_context_known)

    def reattest(self, player, *, base_no_modifiers_known=False,
                 upgrade_eligible=None, blossom_context_known=False):
        window = self._windows.get(id(player))
        _require(
            window is not None and player.alive, "no actual owner Wisp planning window"
        )
        _require(
            self._round_provider is None or _round(self._round_provider()) == window[0],
            "stale actual planning round",
        )
        _require(
            player.wisp_state.offer is not None,
            "no supplied Wisp attestation",
        )
        from engine.wisp_commerce import enabled

        _require(not enabled(player.data)
                 or player.wisp_state.purchases_used >= self._purchase_counts.get((id(player), window[0]), 0),
                 "Wisp history contradicts consumed count")
        state = replace(player.wisp_state, base_no_modifiers_known=base_no_modifiers_known,
                        upgrade_eligible=upgrade_eligible,
                        blossom_context_known=blossom_context_known)
        state = replace(state, purchases_used=max(state.purchases_used, self._purchase_counts.get((id(player), window[0]), 0)))
        from engine.wisp_commerce import validate_current_context

        validate_current_context(player, state)
        validate_wisp_state(
            player.data,
            state,
            shop_revision=player.shop.revision,
            slots=player.shop.slots,
        )
        player.wisp_state = state
        context = VerifiedWispPlanningContext(
            id(player),
            window[0],
            player.shop.revision,
            state.offer.token,
            window[1],
            player.shop._restore_epoch,
            owned_modifier_fingerprint(player),
            self,
            _commerce_fingerprint(player),
        )
        self._contexts[id(player)] = context
        return context

    def context(self, player):
        context = self._contexts.get(id(player))
        _require(context is not None, "no live Wisp context")
        self.validate(player, context)
        return context

    def validate(self, player, context):
        _require(
            isinstance(context, VerifiedWispPlanningContext)
            and context.authority is self
            and self._contexts.get(id(player)) is context
            and context.owner_identity == id(player),
            "unauthenticated Wisp planning context",
        )
        window = self._windows.get(id(player))
        _require(
            window is not None
            and window == (context.round_id, context.phase_generation),
            "closed/stale Wisp planning phase",
        )
        _require(
            self._round_provider is None
            or _round(self._round_provider()) == context.round_id,
            "stale actual planning round",
        )
        _require(
            player.alive
            and player.shop._restore_epoch is context.restore_epoch
            and player.shop.revision == context.shop_revision,
            "stale Wisp owner/shop lifetime",
        )
        state = player.wisp_state
        _require(
            state.offer is not None
            and state.offer.token == context.offer_token
            and state.offer.round_id == context.round_id,
            "stale Wisp offer token/round",
        )
        _require(
            owned_modifier_fingerprint(player) == context.modifier_fingerprint,
            "stale owned Wisp modifier attestation",
        )
        from engine.wisp_commerce import validate_current_context

        quote = validate_current_context(player, state)
        _require(context.commerce_fingerprint == _commerce_fingerprint(player),
                 "stale Wisp source/head/commerce facts")
        _require(max(state.purchases_used, self._purchase_counts.get((id(player), context.round_id), 0)) < quote.limit,
                 "Wisp round consumed or budget exhausted")
        _require((id(player), context.round_id, context.offer_token) not in self._heads_consumed,
                 "consumed Wisp head token")

    def consume(self, player, context):
        self.validate(player, context)
        self._consumed.add((id(player), context.round_id))
        self._purchase_counts[(id(player), context.round_id)] = player.wisp_state.purchases_used + 1
        self._heads_consumed.add((id(player), context.round_id, context.offer_token))
        self._contexts.pop(id(player), None)

    def revoke(self, player):
        self._windows.pop(id(player), None)
        self._contexts.pop(id(player), None)

    def close(self, player, *, reason="completed"):
        if id(player) not in self._windows:
            return
        before_shop_refresh(player.shop)
        player.wisp_state = refreshed_wisp_state(player.wisp_state)
        self.revoke(player)


@contextmanager
def controlled_wisp_planning(player, round_id):
    authority = WispPlanningAuthority("controlled")
    authority.open(player, round_id)
    try:
        yield authority
    finally:
        authority.close(player)


@dataclass(frozen=True)
class WispPurchaseReceipt:
    owner_id: int
    round_id: tuple[int, int]
    offer_token: str
    definition_id: str
    variant: str
    target_cost_tier: int | None
    price_gold: int
    gold_before: int
    gold_after: int
    revision_before: int
    revision_after: int
    purchases_before: int
    purchases_after: int
    visible_slots_before: tuple[str | None, ...]
    slots_after: tuple[str | None, ...]
    returned_visible_copies: tuple[tuple[str, int], ...]
    hidden_reservation_returned: bool
    reserved_new_copies: tuple[tuple[str, int], ...]
    empty_slots: int
    authority_scope: str
    fire_slot_receipts: tuple = ()
    blossom_refund_gold: int = 0
    commerce_limit: int = 1
    blossom_tier: int | None = None
    qualified_scarcity_convention: str = (
        "charge_and_consume_attempt_without_tier_fallback"
    )


_PLAN_KEY = object()


class _PreparedPayload:
    __slots__ = (
        "_payload",
        "_context",
        "_actual_slots",
        "_actual_receipt",
        "_actual_offers",
        "_guarantee_receipt",
        "_ownership_plan",
        "_ownership_snapshot",
    )

    def __init__(
        self,
        payload,
        context,
        key,
        *,
        actual_slots=None,
        actual_receipt=None,
        actual_offers=None,
        guarantee_receipt=None,
        ownership_plan=None,
    ):
        _require(key is _PLAN_KEY, "prepared payload is internal authority")
        object.__setattr__(self, "_payload", payload)
        object.__setattr__(self, "_context", context)
        object.__setattr__(self, "_actual_slots", actual_slots)
        object.__setattr__(self, "_actual_receipt", actual_receipt)
        object.__setattr__(self, "_actual_offers", actual_offers)
        object.__setattr__(self, "_guarantee_receipt", guarantee_receipt)
        object.__setattr__(self, "_ownership_plan", ownership_plan)
        from engine.wisp_ownership import _typed

        object.__setattr__(self, "_ownership_snapshot", _typed(ownership_plan))

    def __setattr__(self, name, value):
        raise AttributeError("prepared Wisp payload is immutable")


@dataclass(frozen=True)
class WispPurchasePlan:
    context: VerifiedWispPlanningContext
    expected: tuple
    new_slots: tuple[str | None, ...]
    new_pool: tuple[tuple[str, int], ...]
    new_rng: tuple
    new_gold: int
    new_state: WispOwnerState
    receipt: WispPurchaseReceipt
    sealed_payload: object
    new_reward_state: object = None
    new_offers: tuple = ()
    new_guarantee: object = None
    new_effect_state: object = None
    new_ownership_state: object = None


def _purchase_fingerprint(player, pool, rng):
    return (
        id(player),
        id(player.data),
        id(pool),
        id(pool.data),
        id(rng),
        tuple(player.shop.slots),
        player.shop.offers,
        player.shop.guarantee_state,
        player.shop.revision,
        player.shop._restore_epoch,
        player.wisp_state,
        tuple(sorted(pool.snapshot().items())),
        rng.getstate(),
        owned_modifier_fingerprint(player),
    )


def _commerce_fingerprint(player):
    from engine.wisp_commerce import live_commerce

    return (_frozen(player.wisp_state), _frozen(player.data.wisps),
            _frozen(player.data.config), live_commerce(player))


def _validate_live_context(player, context):
    _require(
        isinstance(context, VerifiedWispPlanningContext)
        and type(context.authority) is WispPlanningAuthority,
        "authentic Wisp planning authority/context required",
    )
    context.authority.validate(player, context)


def prepare_wisp_purchase(player, pool, rng, context):
    from engine import shop_offers, wisp_effects, wisp_rewards
    from engine.set18_rival_native import TROPHY_EFFECT

    _validate_live_context(player, context)
    state = player.wisp_state
    from engine.wisp_commerce import native_shop_rules, validate_current_context

    quote = validate_current_context(player, state)
    validate_wisp_state(
        player.data, state, shop_revision=player.shop.revision, slots=player.shop.slots
    )
    _require(
        state.context_known
        and state.history_known
        and state.purchases_used < quote.limit
        and (state.base_no_modifiers_known or state.blossom_context_known)
        and state.hidden_reservation == "known",
        "Wisp history/modifier/reservation unsupported",
    )
    if wisp_rewards.compile_wisp_reward_capabilities(player.data):
        wisp_rewards.validate_wisp_reward_combat_projection(player, context.round_id)
        _require(
            player.wisp_combat_state.pending is None or (state.blossom_context_known and state.purchases_used > 0),
            "earned pending already consumed the baseline Wisp purchase",
        )
    shop_offers.validate_shop_offers(player.data, player.shop.offers)
    shop_offers.validate_shop_guarantee_state(
        player.data, player.shop_guarantee_state, round_id=context.round_id
    )
    if shop_offers.compile_shop_offer_capabilities(player.data).guarantee_enabled:
        _require(
            player.shop_guarantee_state.history_known, "unknown Search Party history"
        )
        _require(
            player.shop_guarantee_state.pending is None or (state.blossom_context_known and state.purchases_used > 0),
            "earned Search Party already consumed baseline purchase",
        )
    if wisp_effects.compile_wisp_effect_capabilities(player.data):
        wisp_effects.validate_wisp_effect_combat_projection(player, context.round_id)
        _require(
            player.wisp_effect_state.pending is None or (state.blossom_context_known and state.purchases_used > 0),
            "earned combat Wisp already consumed baseline purchase",
        )
    capability = compile_wisp_capabilities(player.data)[state.offer.definition_id]
    trophy = capability.effect_id == TROPHY_EFFECT
    _require(player.shop_guarantee_state.pending is None
             or capability.effect_id not in ("wisp_search_party", "wisp_starred_fixed_tier_shop"),
             "unconsumed Search Party guarantee excludes another guarantee/starred shop")
    _require(
        pool.data is player.data and player.gold >= capability.price_gold,
        "Wisp pool/price unavailable",
    )
    from engine import wisp_ownership

    wisp_ownership.validate_owned_wisp_ownership_facts(
        player, round_id=context.round_id
    )
    ownership_cap = wisp_ownership.compile_wisp_ownership_capabilities(
        player.data
    ).definitions.get(capability.definition_id)
    ownership_plan = None
    ownership_state = player.wisp_ownership_state
    expected = _purchase_fingerprint(player, pool, rng)
    effect = capability.definition_id in wisp_effects.compile_wisp_effect_capabilities(
        player.data
    )
    instant = capability.effect_id == "wisp_instant_rerolls"
    delayed = (
        instant or ownership_cap is not None
        or effect
        or capability.definition_id
        in wisp_rewards.compile_wisp_reward_capabilities(player.data)
    )
    visible = tuple(player.shop.slots[:-1]) + (None,)
    fire_receipts = ()
    reward_state = player.wisp_combat_state
    effect_state = player.wisp_effect_state
    guarantee_state, guarantee_receipt = player.shop_guarantee_state, None
    actual_offers = player.shop.offers
    party = capability.effect_id == "wisp_search_party"
    if party:
        guarantee_state = shop_offers.ShopGuaranteeState(
            True,
            shop_offers.ShopGuarantee(
                capability.definition_id,
                context.round_id,
                state.offer.token,
                player.shop.revision,
            ),
        )
        transformed = shop_offers.prepare_search_party_transform(
            player.data,
            actual_offers,
            pool,
            rng,
            guarantee_state,
            revision_before=player.shop.revision,
        )
        actual_offers, new_pool, new_rng = (
            transformed.offers,
            transformed.pool,
            transformed.rng,
        )
        actual_slots = tuple(
            None if x is None else x.champion_id for x in actual_offers
        )
        new_slots = actual_slots[:-1] + (None,)
        guarantee_receipt = transformed.receipt
    elif ownership_cap is not None:
        pending = wisp_rewards.PendingWispEffect(
            capability.definition_id,
            context.round_id,
            state.offer.token,
            player.shop.revision,
        )
        ownership_plan = wisp_ownership.prepare_ownership_purchase(
            player, pool, rng, ownership_cap, pending
        )
        ownership_state = ownership_plan.state
        actual_slots = tuple(player.shop.slots)
        new_slots, new_pool, new_rng = visible, ownership_plan.pool, ownership_plan.rng
    elif delayed:
        actual_slots = tuple(player.shop.slots)
        new_slots, new_pool, new_rng = (
            visible,
            tuple(sorted(pool.snapshot().items())),
            rng.getstate(),
        )
        pending = wisp_rewards.PendingWispEffect(
            capability.definition_id,
            context.round_id,
            state.offer.token,
            player.shop.revision,
        )
        if trophy:
            from engine.shop import roll_cost_tier

            detached, detached_rng = pool.detached(), random.Random()
            detached_rng.setstate(rng.getstate())
            hidden = player.shop.offers[-1]
            if hidden is not None:
                detached.return_to_pool(hidden.champion_id, shop_offers.offer_copies(hidden))
            tier = roll_cost_tier(player.config, player.level, detached_rng)
            replacement = detached.draw_offer(tier, detached_rng)
            actual_offers = player.shop.offers[:-1] + (replacement,)
            actual_slots = new_slots = tuple(o.champion_id if o is not None else None for o in actual_offers)
            new_pool, new_rng = tuple(sorted(detached.snapshot().items())), detached_rng.getstate()
            effect_state = replace(effect_state, next_player_combat=effect_state.next_player_combat or pending)
        elif effect and effect_state.pending is not None:
            _require(
                native_shop_rules(player.data) is not None
                and quote.limit == 2 and state.purchases_used == 1
                and state.purchase_definitions == (effect_state.pending.definition_id,)
                and effect_state.bonus_pending is None,
                "second combat Wisp requires an earned Blossom purchase",
            )
            effect_state = replace(effect_state, bonus_pending=pending)
        elif effect:
            effect_state = replace(effect_state, pending=pending)
        elif not instant:
            reward_state = wisp_rewards.WispCombatState(True, pending)
    else:
        prepared = player.shop.prepare_refresh(
            pool,
            rng,
            level=player.level,
            fixed_tier=capability.target_cost_tier,
            offer_star_level=shop_offers.compile_shop_offer_capabilities(player.data)
            .starred[capability.definition_id]
            .star_level
            if capability.effect_id == "wisp_starred_fixed_tier_shop"
            else 1,
            **player._avatar_refresh_options(),
        )
        actual_slots, new_pool, new_rng = (
            prepared.new_slots,
            prepared.new_pool,
            prepared.new_rng,
        )
        actual_offers = prepared.new_offers
        guarantee_receipt = prepared.guarantee_receipt
        if capability.fire_slots is not None:
            from engine.shop_traits import prepare_inferno_transform

            detached, detached_rng = pool.detached(), random.Random()
            detached.replace_snapshot(dict(new_pool))
            detached_rng.setstate(new_rng)
            transform = prepare_inferno_transform(
                player.data,
                actual_slots,
                detached,
                detached_rng,
                capability.fire_slots,
                offers=actual_offers,
            )
            actual_slots, new_pool, new_rng = (
                transform.slots,
                transform.pool,
                transform.rng_state,
            )
            actual_offers = transform.offers
            fire_receipts = transform.draws
        new_slots = actual_slots
    from engine.wisp_commerce import enabled

    history = state.purchase_definitions + (None,) * (state.purchases_used - len(state.purchase_definitions))
    new_state = replace(refreshed_wisp_state(state), purchases_used=state.purchases_used + 1,
                        purchase_definitions=history + (capability.definition_id,) if enabled(player.data) else ())
    receipt = WispPurchaseReceipt(
        player.player_id,
        context.round_id,
        state.offer.token,
        capability.definition_id,
        capability.variant,
        capability.target_cost_tier,
        capability.price_gold,
        player.gold,
        player.gold - capability.price_gold + quote.refund_gold,
        player.shop.revision,
        player.shop.revision + 1,
        state.purchases_used,
        state.purchases_used + 1,
        visible,
        new_slots,
        ()
        if delayed or party
        else tuple(
            sorted(
                Counter(
                    {
                        cid: sum(
                            shop_offers.offer_copies(o)
                            for o in player.shop.offers[:-1]
                            if o is not None and o.champion_id == cid
                        )
                        for cid in player.shop.slots[:-1]
                        if cid is not None
                    }
                ).items()
            )
        ),
        (not delayed or trophy) and not party and player.shop.slots[-1] is not None,
        ((replacement.champion_id, shop_offers.offer_copies(replacement)),) if trophy and replacement is not None else ()
        if delayed or party
        else tuple(
            sorted(
                Counter(
                    {
                        cid: sum(
                            shop_offers.offer_copies(o)
                            for o in actual_offers
                            if o is not None and o.champion_id == cid
                        )
                        for cid in new_slots
                        if cid is not None
                    }
                ).items()
            )
        ),
        sum(c is None for c in new_slots),
        context.authority.scope,
        fire_receipts,
        blossom_refund_gold=quote.refund_gold,
        commerce_limit=quote.limit,
        blossom_tier=quote.tier,
    )
    actual_receipt = replace(
        receipt,
        slots_after=actual_slots,
        empty_slots=sum(c is None for c in actual_slots),
    )
    payload = (
        expected,
        new_slots,
        new_pool,
        new_rng,
        player.gold - capability.price_gold,
        new_state,
        receipt,
        reward_state,
        tuple(
            shop_offers.UnknownShopOffer(None)
            if (delayed or party) and i == len(actual_offers) - 1
            else o
            for i, o in enumerate(actual_offers)
        ),
        guarantee_state,
        effect_state,
        ownership_state,
    )
    sealed = _PreparedPayload(
        payload,
        context,
        _PLAN_KEY,
        actual_slots=actual_slots,
        actual_receipt=actual_receipt,
        actual_offers=actual_offers,
        guarantee_receipt=guarantee_receipt,
        ownership_plan=ownership_plan,
    )
    return WispPurchasePlan(
        context,
        *payload[:7],
        sealed,
        reward_state,
        payload[8],
        guarantee_state,
        effect_state,
        ownership_state,
    )


def grant_blossom_gold(player, amount):
    """Actual resource operation; amount was validated and quoted before effects."""
    player.gold += amount


def publish_receipt(receipt):
    """Successful consumed purchases only; observer return cannot affect execution."""


def commit_wisp_purchase(player, pool, rng, plan):
    _require(isinstance(plan, WispPurchasePlan), "prepared Wisp plan required")
    context = plan.context
    _validate_live_context(player, context)
    _require(
        _purchase_fingerprint(player, pool, rng) == plan.expected,
        "stale Wisp purchase plan",
    )
    payload = (
        plan.expected,
        plan.new_slots,
        plan.new_pool,
        plan.new_rng,
        plan.new_gold,
        plan.new_state,
        plan.receipt,
        plan.new_reward_state,
        plan.new_offers,
        plan.new_guarantee,
        plan.new_effect_state,
        plan.new_ownership_state,
    )
    _require(
        isinstance(plan.sealed_payload, _PreparedPayload)
        and plan.sealed_payload._context is context
        and payload == plan.sealed_payload._payload,
        "changed prepared Wisp payload",
    )
    # All validation and potentially failing detached snapshot/RNG work precedes mutation.
    detached = pool.detached()
    detached.replace_snapshot(dict(plan.new_pool))
    probe_rng = random.Random()
    probe_rng.setstate(plan.new_rng)
    actual_slots = plan.sealed_payload._actual_slots
    actual_receipt = plan.sealed_payload._actual_receipt
    validate_wisp_state(
        player.data,
        plan.new_state,
        shop_revision=player.shop.revision + 1,
        slots=actual_slots,
    )
    from engine.wisp_rewards import validate_wisp_combat_state

    validate_wisp_combat_state(player.data, plan.new_reward_state)
    from engine import shop_offers

    shop_offers.validate_shop_offers(
        player.data, plan.sealed_payload._actual_offers, slots=actual_slots
    )
    shop_offers.validate_shop_guarantee_state(player.data, plan.new_guarantee)
    from engine import wisp_effects

    wisp_effects.validate_wisp_effect_state(player.data, plan.new_effect_state)
    from engine import board_transitions, wisp_ownership

    wisp_ownership.validate_wisp_ownership_state(player.data, plan.new_ownership_state)
    ownership_plan = plan.sealed_payload._ownership_plan
    _require(
        wisp_ownership._typed(ownership_plan)
        == plan.sealed_payload._ownership_snapshot,
        "changed nested ownership purchase payload",
    )
    prepared_fresh = None
    if ownership_plan is not None:
        _require(
            ownership_plan.state == plan.new_ownership_state
            and ownership_plan.pool == plan.new_pool
            and ownership_plan.rng == plan.new_rng,
            "changed ownership purchase payload",
        )
        if ownership_plan.owned_plan is not None:
            prepared_fresh = board_transitions.prepare_owned_transition_install(
                player, ownership_plan.owned_plan
            )
    context.authority.consume(player, context)
    ownership_outbox = ()
    if ownership_plan is not None and ownership_plan.owned_plan is not None:
        _, ownership_outbox = board_transitions.install_owned_transition(
            player, ownership_plan.owned_plan, prepared_fresh=prepared_fresh,
            committed_gold=plan.new_gold
        )
    else:
        player.gold = plan.new_gold
    pool._remaining = detached.snapshot()
    rng.setstate(probe_rng.getstate())
    player.shop._offers = plan.sealed_payload._actual_offers
    player.shop.guarantee_state = plan.new_guarantee
    player.shop.revision += 1
    player.shop.wisp_state = plan.new_state
    player.wisp_combat_state = plan.new_reward_state
    player.wisp_effect_state = plan.new_effect_state
    player.wisp_ownership_state = plan.new_ownership_state
    if actual_receipt.blossom_refund_gold:
        grant_blossom_gold(player, actual_receipt.blossom_refund_gold)
    definition = player.data.wisps[actual_receipt.definition_id]
    if definition.effect_id == "wisp_instant_rerolls":
        player.free_rerolls += int(definition.params["Rerolls"])
    if definition.effect_id == "wisp_combat_phantom_armor":
        for _ in range(int(definition.params["Removers"])):
            if player.can_add_item("DA_Consumable_ItemRemover"):
                player.add_item("DA_Consumable_ItemRemover")
    from engine.augment_programs import apply_wisp_purchase

    apply_wisp_purchase(player, actual_receipt, pool)
    if plan.sealed_payload._guarantee_receipt is not None:
        shop_offers.publish_search_party_receipt(plan.sealed_payload._guarantee_receipt)
    if ownership_plan is not None:
        failures = []
        for publish, value in [
            (board_transitions.drain_owned_transition_outbox, ownership_outbox),
            (wisp_ownership.publish_ownership_receipt, ownership_plan.receipt),
            (publish_receipt, actual_receipt),
        ]:
            try:
                publish(value)
            except Exception as exc:
                failures.append(exc)
        if failures:
            raise failures[0]
    else:
        publish_receipt(actual_receipt)
    return actual_receipt

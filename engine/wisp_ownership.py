"""Supplied ownership Wisps, lossless owned facts and actual settlement (161.52).

The modeled lifetimes/assembly/locks are qualified conventions. Definitions
supply every game magnitude; this module never generates offers or anvil options.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from types import MappingProxyType

from engine.wisp_commerce import paid_history_supported
from engine.wisp_rewards import PendingWispEffect
from engine.wisps import WispError, _round

_RULES = {
    "wisp_temporary_champion": ("UnitTier", "StarLevel"),
    "wisp_random_champion": ("UnitTier",),
    "wisp_starred_champion": ("UnitTier", "StarLevel"),
    "wisp_temporary_items": ("NumBeltsToGrant", "ItemId"),
    "wisp_death_anvil": ("NumDeathsToProc", "AnvilsPerProc", "ChoicesPerAnvil"),
}


def _require(condition, message):
    if not condition:
        raise WispError(message)


def _integer(value, name, minimum=0):
    _require(type(value) is int and value >= minimum, "invalid ownership " + name)
    return value


def _authored(value, name):
    _require(
        type(value) in (int, float)
        and math.isfinite(value)
        and value > 0
        and int(value) == value,
        "invalid ownership authored " + name,
    )
    return int(value)


@dataclass(frozen=True)
class WispOwnershipCapability:
    definition_id: str
    effect_id: str
    price_gold: int
    params: object


@dataclass(frozen=True)
class WispOwnershipCapabilities:
    enabled: bool
    definitions: object
    blood_threshold: int | None
    choices_per_anvil: int | None
    belt_count: int | None


def compile_wisp_ownership_capabilities(data):
    result, aliases = {}, {}
    threshold = choices = belts = None
    for ident, d in getattr(data, "wisps", {}).items():
        if d.effect_id not in _RULES:
            continue
        _require(
            ident == d.id,
            "unsupported ownership identity/variant",
        )
        from engine.wisp_commerce import validate_definition

        validate_definition(data, d)
        _require(
            type(d.price_gold) is int and d.price_gold >= 0, "invalid ownership price"
        )
        _require(
            set(d.params) == set(_RULES[d.effect_id]),
            "ownership authored quantities differ",
        )
        params = {}
        for key in _RULES[d.effect_id]:
            if key == "ItemId":
                item = data.items.get(d.params[key])
                _require(
                    type(d.params[key]) is str
                    and item is not None
                    and item.is_component,
                    "ownership requires canonical component ItemId",
                )
                params[key] = d.params[key]
            else:
                params[key] = _authored(d.params[key], key)
        if "UnitTier" in params:
            _require(
                params["UnitTier"] in data.config.pool_sizes, "invalid ownership tier"
            )
        if "StarLevel" in params:
            from engine.player import MAX_STAR_LEVEL

            _require(params["StarLevel"] <= MAX_STAR_LEVEL, "invalid ownership star")
        signature = tuple(sorted(params.items()))
        _require(
            d.effect_id not in aliases or aliases[d.effect_id] == signature,
            "ownership aliases imply different transitions",
        )
        aliases[d.effect_id] = signature
        result[ident] = WispOwnershipCapability(
            ident, d.effect_id, d.price_gold, MappingProxyType(params)
        )
        if d.effect_id == "wisp_death_anvil":
            threshold, choices = params["NumDeathsToProc"], params["ChoicesPerAnvil"]
        if d.effect_id == "wisp_temporary_items":
            belts = params["NumBeltsToGrant"]
    return WispOwnershipCapabilities(
        bool(result), MappingProxyType(result), threshold, choices, belts
    )


@dataclass(frozen=True)
class TemporaryUnitLease:
    purchase: PendingWispEffect


@dataclass(frozen=True)
class TemporaryItemGrant:
    purchase: PendingWispEffect
    child_indices: tuple[int, ...]
    copy_ordinals: tuple[int, ...]


@dataclass(frozen=True)
class BloodIronContract:
    purchase: PendingWispEffect
    deaths: int


@dataclass(frozen=True)
class EarnedComponentAnvil:
    earned_id: str
    purchase: PendingWispEffect
    earned_round: tuple[int, int]
    options: tuple[str, ...] | None


@dataclass(frozen=True)
class WispOwnershipState:
    history_known: bool
    temporary_purchase: PendingWispEffect | None
    blood_contracts: tuple[BloodIronContract, ...]
    earned_anvils: tuple[EarnedComponentAnvil, ...]
    revision: int


@dataclass(frozen=True)
class TemporaryUnitState:
    history_known: bool
    lease: TemporaryUnitLease | None
    grants: tuple[TemporaryItemGrant, ...]


@dataclass(frozen=True)
class WispOwnershipPolicyFacts:
    known: bool
    blood_remaining_counts: tuple[int, ...]
    earned_anvils: int
    head_open: bool
    head_options: tuple[str, ...] | None


def fresh_wisp_ownership_state(data):
    return WispOwnershipState(True, None, (), (), 0)


def unknown_wisp_ownership_state(data):
    return WispOwnershipState(
        not compile_wisp_ownership_capabilities(data).enabled, None, (), (), 0
    )


def _purchase(data, purchase, *, effect_ids=None, round_id=None):
    _require(type(purchase) is PendingWispEffect, "invalid ownership purchase")
    _require(
        type(purchase.definition_id) is str
        and type(purchase.offer_token) is str
        and bool(purchase.offer_token),
        "invalid ownership purchase identity",
    )
    _integer(purchase.purchase_revision, "purchase revision")
    _require(
        type(purchase.purchase_round) is tuple
        and purchase.purchase_round == _round(purchase.purchase_round),
        "invalid ownership purchase round",
    )
    cap = compile_wisp_ownership_capabilities(data).definitions.get(
        purchase.definition_id
    )
    _require(
        cap is not None and (effect_ids is None or cap.effect_id in effect_ids),
        "wrong ownership purchase family",
    )
    if round_id is not None:
        _require(
            purchase.purchase_round <= _round(round_id), "future ownership purchase"
        )
    return cap


def _purchase_key(p):
    return p.definition_id, p.purchase_round, p.offer_token, p.purchase_revision


def validate_wisp_ownership_state(data, state, *, round_id=None):
    _require(
        type(state) is WispOwnershipState and type(state.history_known) is bool,
        "invalid ownership state",
    )
    _integer(state.revision, "state revision")
    _require(
        type(state.blood_contracts) is tuple and type(state.earned_anvils) is tuple,
        "mutable ownership inventory",
    )
    _require(
        state.history_known
        or (
            state.temporary_purchase is None
            and not state.blood_contracts
            and not state.earned_anvils
        ),
        "unknown ownership inventory",
    )
    used = set()
    if state.temporary_purchase is not None:
        p = state.temporary_purchase
        _purchase(
            data,
            p,
            effect_ids=("wisp_temporary_champion", "wisp_temporary_items"),
            round_id=round_id,
        )
        if round_id is not None:
            _require(p.purchase_round == _round(round_id), "stale temporary ownership")
        used.add(_purchase_key(p))
    for c in state.blood_contracts:
        _require(type(c) is BloodIronContract, "invalid Blood contract")
        cap = _purchase(
            data, c.purchase, effect_ids=("wisp_death_anvil",), round_id=round_id
        )
        _integer(c.deaths, "Blood deaths")
        _require(
            c.deaths < cap.params["NumDeathsToProc"],
            "completed Blood contract retained",
        )
        key = _purchase_key(c.purchase)
        _require(key not in used, "duplicate ownership purchase")
        used.add(key)
    ids = set()
    for index, a in enumerate(state.earned_anvils):
        _require(
            type(a) is EarnedComponentAnvil
            and type(a.earned_id) is str
            and bool(a.earned_id),
            "invalid earned anvil",
        )
        cap = _purchase(
            data, a.purchase, effect_ids=("wisp_death_anvil",), round_id=round_id
        )
        _require(
            type(a.earned_round) is tuple
            and a.earned_round == _round(a.earned_round)
            and a.earned_round >= a.purchase.purchase_round,
            "invalid earned anvil round",
        )
        if round_id is not None:
            _require(a.earned_round <= _round(round_id), "future earned anvil")
        key = _purchase_key(a.purchase)
        _require(key not in used and a.earned_id not in ids, "duplicate earned anvil")
        used.add(key)
        ids.add(a.earned_id)
        if a.options is not None:
            _require(
                index == 0
                and type(a.options) is tuple
                and len(a.options) == cap.params["ChoicesPerAnvil"]
                and all(type(i) is str for i in a.options)
                and len(set(a.options)) == len(a.options),
                "invalid anvil options/head",
            )
            _require(
                all(
                    type(i) is str and i in data.items and data.items[i].is_component
                    for i in a.options
                ),
                "anvil options must be canonical components",
            )
    origins = [state.temporary_purchase] if state.temporary_purchase is not None else []
    origins += [c.purchase for c in state.blood_contracts]
    origins += [a.purchase for a in state.earned_anvils]
    rounds = [p.purchase_round for p in origins]
    _require(
        len(rounds) == len(set(rounds)),
        "multiple ownership purchases in one shared round",
    )
    if not compile_wisp_ownership_capabilities(data).enabled:
        _require(
            state.history_known
            and state.temporary_purchase is None
            and not state.blood_contracts
            and not state.earned_anvils,
            "ownership facts without authored capability",
        )


def _pending_to_raw(p):
    return (
        None
        if p is None
        else dict(
            definition_id=p.definition_id,
            purchase_round=list(p.purchase_round),
            offer_token=p.offer_token,
            purchase_revision=p.purchase_revision,
        )
    )


def _pending_from_raw(raw):
    if raw is None:
        return None
    _require(
        type(raw) is dict
        and set(raw)
        == {"definition_id", "purchase_round", "offer_token", "purchase_revision"},
        "invalid ownership purchase fields",
    )
    return PendingWispEffect(
        raw["definition_id"],
        raw["purchase_round"],
        raw["offer_token"],
        raw["purchase_revision"],
    )


def wisp_ownership_state_to_primitive(data, state):
    validate_wisp_ownership_state(data, state)
    return dict(
        history_known=state.history_known,
        temporary_purchase=_pending_to_raw(state.temporary_purchase),
        blood_contracts=[
            dict(purchase=_pending_to_raw(c.purchase), deaths=c.deaths)
            for c in state.blood_contracts
        ],
        earned_anvils=[
            dict(
                earned_id=a.earned_id,
                purchase=_pending_to_raw(a.purchase),
                earned_round=list(a.earned_round),
                options=None if a.options is None else list(a.options),
            )
            for a in state.earned_anvils
        ],
        revision=state.revision,
    )


def wisp_ownership_state_from_primitive(data, raw):
    if raw is None:
        return unknown_wisp_ownership_state(data)
    _require(
        type(raw) is dict
        and set(raw)
        == {
            "history_known",
            "temporary_purchase",
            "blood_contracts",
            "earned_anvils",
            "revision",
        },
        "invalid ownership state fields",
    )
    _require(
        type(raw["blood_contracts"]) is list and type(raw["earned_anvils"]) is list,
        "invalid ownership inventory fields",
    )
    blood = []
    anvils = []
    for c in raw["blood_contracts"]:
        _require(
            type(c) is dict and set(c) == {"purchase", "deaths"}, "invalid Blood fields"
        )
        blood.append(BloodIronContract(_pending_from_raw(c["purchase"]), c["deaths"]))
    for a in raw["earned_anvils"]:
        _require(
            type(a) is dict
            and set(a) == {"earned_id", "purchase", "earned_round", "options"},
            "invalid anvil fields",
        )
        _require(
            a["options"] is None or type(a["options"]) is list, "invalid options shape"
        )
        anvils.append(
            EarnedComponentAnvil(
                a["earned_id"],
                _pending_from_raw(a["purchase"]),
                _round(a["earned_round"]),
                None if a["options"] is None else tuple(a["options"]),
            )
        )
    state = WispOwnershipState(
        raw["history_known"],
        _pending_from_raw(raw["temporary_purchase"]),
        tuple(blood),
        tuple(anvils),
        raw["revision"],
    )
    validate_wisp_ownership_state(data, state)
    return state


def _unit_state(unit):
    return TemporaryUnitState(
        getattr(unit, "temporary_ownership_known", False),
        getattr(unit, "temporary_unit_lease", None),
        getattr(unit, "temporary_item_grants", ()),
    )


def _validate_temporary_unit(
    data, state, champion_id, star_level, items, item_grants=(), *, canonical=False
):
    _require(
        type(state) is TemporaryUnitState
        and type(state.history_known) is bool
        and type(state.grants) is tuple,
        "invalid temporary unit fields",
    )
    _require(
        state.history_known or (state.lease is None and not state.grants),
        "unknown temporary provenance",
    )
    if state.lease is not None:
        _require(
            type(state.lease) is TemporaryUnitLease, "invalid temporary unit lease"
        )
        cap = _purchase(
            data, state.lease.purchase, effect_ids=("wisp_temporary_champion",)
        )
        champ = data.champions.get(champion_id)
        _require(
            champ is not None
            and champ.cost == cap.params["UnitTier"]
            and type(star_level) is int
            and star_level == cap.params["StarLevel"],
            "temporary champion differs from source",
        )
        _require(not items, "temporary champion cannot own manually equipped items")
    occupied = {i for g in item_grants for i in g.child_indices}
    occupied.update(g.provider_index for g in item_grants)
    children = set()
    for g in state.grants:
        _require(
            type(g) is TemporaryItemGrant
            and type(g.child_indices) is tuple
            and type(g.copy_ordinals) is tuple
            and len(g.child_indices) == len(g.copy_ordinals) > 0,
            "invalid temporary item grant",
        )
        cap = _purchase(data, g.purchase, effect_ids=("wisp_temporary_items",))
        for i, o in zip(g.child_indices, g.copy_ordinals, strict=True):
            _integer(i, "temporary child")
            _integer(o, "temporary ordinal")
            _require(
                i < len(items)
                and i not in children
                and i not in occupied
                and o < cap.params["NumBeltsToGrant"]
                and items[i].id == cap.params["ItemId"],
                "invalid temporary child identity/index",
            )
            children.add(i)
    if canonical and children:
        _require(
            children == set(range(len(items) - len(children), len(items))),
            "noncanonical temporary item suffix",
        )
    return children


def temporary_unit_state_to_primitive(data, unit):
    state = _unit_state(unit)
    _validate_temporary_unit(
        data, state, unit.champion.id, unit.star_level, unit.items, unit.item_grants
    )
    return dict(
        history_known=state.history_known,
        lease=None if state.lease is None else _pending_to_raw(state.lease.purchase),
        grants=[
            dict(
                purchase=_pending_to_raw(g.purchase),
                child_indices=list(g.child_indices),
                copy_ordinals=list(g.copy_ordinals),
            )
            for g in state.grants
        ],
    )


def temporary_unit_state_from_primitive(
    data, raw, *, champion_id, star_level, items, item_grants=()
):
    if raw is None:
        state = TemporaryUnitState(
            not compile_wisp_ownership_capabilities(data).enabled, None, ()
        )
    else:
        _require(
            type(raw) is dict
            and set(raw) == {"history_known", "lease", "grants"}
            and type(raw["grants"]) is list,
            "invalid temporary unit envelope",
        )
        grants = []
        for g in raw["grants"]:
            _require(
                type(g) is dict
                and set(g) == {"purchase", "child_indices", "copy_ordinals"}
                and type(g["child_indices"]) is list
                and type(g["copy_ordinals"]) is list,
                "invalid temporary grant fields",
            )
            grants.append(
                TemporaryItemGrant(
                    _pending_from_raw(g["purchase"]),
                    tuple(g["child_indices"]),
                    tuple(g["copy_ordinals"]),
                )
            )
        lease = (
            None
            if raw["lease"] is None
            else TemporaryUnitLease(_pending_from_raw(raw["lease"]))
        )
        state = TemporaryUnitState(raw["history_known"], lease, tuple(grants))
    _validate_temporary_unit(data, state, champion_id, star_level, items, item_grants)
    return state


def validate_owned_wisp_ownership_facts(owner, *, round_id=None):
    caps = compile_wisp_ownership_capabilities(owner.data)
    if not caps.enabled:
        return
    state = owner.wisp_ownership_state
    validate_wisp_ownership_state(owner.data, state, round_id=round_id)
    leases = []
    ordinals = []
    purchases = []
    for unit in owner.all_units:
        u = _unit_state(unit)
        _validate_temporary_unit(
            owner.data,
            u,
            unit.champion.id,
            unit.star_level,
            unit.items,
            unit.item_grants,
        )
        _require(
            state.history_known
            or not u.history_known
            or (u.lease is None and not u.grants),
            "unknown owner has temporary facts",
        )
        if u.lease:
            leases.append(u.lease)
            purchases.append(u.lease.purchase)
        for g in u.grants:
            ordinals.extend(g.copy_ordinals)
            purchases.append(g.purchase)
    if not state.history_known:
        return
    _require(
        all(_unit_state(u).history_known for u in owner.all_units),
        "unknown owned temporary unit history",
    )
    if state.temporary_purchase is None:
        _require(not leases and not ordinals, "temporary objects lack owned purchase")
    else:
        cap = _purchase(owner.data, state.temporary_purchase)
        _require(
            all(p == state.temporary_purchase for p in purchases),
            "temporary purchase graph differs",
        )
        if cap.effect_id == "wisp_temporary_champion":
            _require(
                len(leases) == 1 and not ordinals, "incomplete temporary champion graph"
            )
        else:
            _require(
                not leases
                and sorted(ordinals) == list(range(cap.params["NumBeltsToGrant"])),
                "incomplete temporary item graph",
            )
    origins = [state.temporary_purchase] if state.temporary_purchase is not None else []
    origins += [c.purchase for c in state.blood_contracts]
    origins += [a.purchase for a in state.earned_anvils]
    current = _round(round_id) if round_id is not None else None
    paid = next((p for p in origins if p.purchase_round == current), None)
    if paid is not None:
        wisp = getattr(owner, "wisp_state", None)
        _require(
            wisp is not None
            and wisp.context_known
            and wisp.history_known
            and wisp.round_id == current
            and paid_history_supported(owner.data, wisp)
            and (wisp.offer is None or wisp.blossom_context_known),
            "current ownership lacks paid round history",
        )
        for name in ("wisp_combat_state", "wisp_effect_state"):
            pending = getattr(getattr(owner, name, None), "pending", None)
            _require(
                pending is None or pending.purchase_round != current
                or wisp.purchases_used == 2,
                "incompatible current ownership and combat purchases",
            )
    validate_counterfactual_temporary_expiry(owner)


_DEFAULT_POLICY_BAG_LIMIT = object()


def validate_wisp_ownership_policy_projection(owner, round_id=None, *, bag_limit=_DEFAULT_POLICY_BAG_LIMIT):
    if not compile_wisp_ownership_capabilities(owner.data).enabled:
        return
    if round_id is None:
        round_id = getattr(getattr(owner, "wisp_state", None), "round_id", None)
    state = owner.wisp_ownership_state
    _require(
        round_id is not None
        or (
            state.temporary_purchase is None
            and not state.blood_contracts
            and not state.earned_anvils
        ),
        "ownership policy requires actual round context",
    )
    validate_owned_wisp_ownership_facts(owner, round_id=round_id)
    _require(
        owner.wisp_ownership_state.history_known, "unknown owned Wisp ownership history"
    )
    if bag_limit is _DEFAULT_POLICY_BAG_LIMIT:
        from engine.native_armory_planning import policy_dimensions

        bag_limit = policy_dimensions(owner.data).bag_slots
    if bag_limit is not None:
        _require(len(owner.item_bag) <= bag_limit, "ownership item bag exceeds fixed view")
    for unit in owner.all_units:
        _require(unit.temporary_ownership_known, "unknown temporary unit history")
        _validate_temporary_unit(
            owner.data,
            _unit_state(unit),
            unit.champion.id,
            unit.star_level,
            unit.items,
            unit.item_grants,
            canonical=True,
        )


def wisp_ownership_policy_facts(owner, round_id=None):
    caps = compile_wisp_ownership_capabilities(owner.data)
    if not caps.enabled:
        return WispOwnershipPolicyFacts(True, (), 0, False, None)
    validate_wisp_ownership_policy_projection(owner, round_id)
    state = owner.wisp_ownership_state
    counts = [0] * (caps.blood_threshold or 0)
    for c in state.blood_contracts:
        counts[caps.blood_threshold - c.deaths - 1] += 1
    head = state.earned_anvils[0] if state.earned_anvils else None
    return WispOwnershipPolicyFacts(
        True,
        tuple(counts),
        len(state.earned_anvils),
        bool(head and head.options is not None),
        None if head is None else head.options,
    )


def temporary_unit_policy_facts(data, unit):
    caps = compile_wisp_ownership_capabilities(data)
    if not caps.enabled:
        return True, False, 0.0
    state = _unit_state(unit)
    _validate_temporary_unit(
        data,
        state,
        unit.champion.id,
        unit.star_level,
        unit.items,
        unit.item_grants,
        canonical=True,
    )
    return (
        state.history_known,
        state.lease is not None,
        sum(len(g.child_indices) for g in state.grants) / (caps.belt_count or 1),
    )


def validate_counterfactual_temporary_expiry(owner):
    if not compile_wisp_ownership_capabilities(owner.data).enabled:
        return
    if not any(
        getattr(u, "temporary_unit_lease", None) is not None
        or getattr(u, "temporary_item_grants", ())
        for u in owner.all_units
    ):
        return
    from types import SimpleNamespace

    from engine.board_transitions import capacity_for_board
    from engine.traits import used_team_slots

    def stripped(u):
        if u is None or getattr(u, "temporary_unit_lease", None) is not None:
            return None
        children = {
            i for g in getattr(u, "temporary_item_grants", ()) for i in g.child_indices
        }
        return SimpleNamespace(
            champion=u.champion,
            items=tuple(item for i, item in enumerate(u.items) if i not in children),
        )

    board = {
        h: stripped(u)
        for h, u in owner.board.items()
        if getattr(u, "temporary_unit_lease", None) is None
    }
    bench = [stripped(u) for u in owner.bench]
    while used_team_slots(board.values()) > capacity_for_board(
        owner,
        board.values(),
        owned_units=[*board.values(), *(u for u in bench if u is not None)],
    ):
        _require(
            any(u is None for u in bench), "temporary expiry has no lossless bench home"
        )
        h = min(board)
        bench[bench.index(None)] = board.pop(h)


@dataclass(frozen=True)
class WispOwnershipReceipt:
    kind: str
    owner_id: int
    round_id: tuple
    purchase: PendingWispEffect | None
    reason: str
    requested: int = 0
    completed: int = 0
    item_id: str | None = None
    champion_id: str | None = None
    star_level: int | None = None
    physical_copies: int = 0
    earned_id: str | None = None


def publish_ownership_receipt(receipt):
    """Dynamic observer; return values are never delivery authority."""


_CHOICE_KEY = object()


class _ChoicePayload:
    __slots__ = ("owner", "expected", "state", "item", "receipt", "signature")

    def __init__(self, owner, expected, state, item, receipt, key):
        _require(
            key is _CHOICE_KEY,
            "anvil choice payload requires internal prepare authority",
        )
        for name, value in [
            ("owner", owner),
            ("expected", expected),
            ("state", state),
            ("item", item),
            ("receipt", receipt),
            ("signature", _typed((expected, state, item.id, receipt))),
        ]:
            object.__setattr__(self, name, value)

    def __setattr__(self, name, value):
        raise AttributeError("prepared anvil choice payload is immutable")


@dataclass(frozen=True)
class ComponentAnvilChoicePlan:
    expected: tuple
    new_state: WispOwnershipState
    item_id: str
    sealed_payload: object


def _owned_fingerprint(owner):
    from engine.board_transitions import _fingerprint

    return _typed(_fingerprint(owner))


def prepare_component_anvil_choice(player, index, *, bag_limit=None):
    from engine.player import IllegalAction

    try:
        validate_owned_wisp_ownership_facts(player)
        _require(player.alive, "dead owner cannot choose anvil")
        _integer(index, "anvil choice")
        state = player.wisp_ownership_state
        _require(state.history_known and bool(state.earned_anvils), "no earned anvil")
        head = state.earned_anvils[0]
        _require(
            head.options is not None and index < len(head.options),
            "unopened or out-of-range anvil choice",
        )
        if bag_limit is not None:
            _integer(bag_limit, "bag limit", 1)
            _require(len(player.item_bag) < bag_limit, "anvil choice exceeds bag view")
        item = player.data.items[head.options[index]]
        if player.data.native_artifacts is not None:
            _require(player.can_add_item(item.id), "anvil choice exceeds native source holder")
        new = replace(
            state, earned_anvils=state.earned_anvils[1:], revision=state.revision + 1
        )
        expected = _owned_fingerprint(player)
        receipt = WispOwnershipReceipt(
            "anvil_choice",
            player.player_id,
            head.earned_round,
            head.purchase,
            "chosen",
            1,
            1,
            item.id,
            earned_id=head.earned_id,
        )
        return ComponentAnvilChoicePlan(
            expected,
            new,
            item.id,
            _ChoicePayload(player, expected, new, item, receipt, _CHOICE_KEY),
        )
    except WispError as exc:
        raise IllegalAction(str(exc)) from exc


def commit_component_anvil_choice(player, plan):
    from engine.player import IllegalAction

    try:
        _require(
            type(plan) is ComponentAnvilChoicePlan
            and type(plan.sealed_payload) is _ChoicePayload,
            "prepared anvil choice required",
        )
        sealed = plan.sealed_payload
        _require(
            sealed.owner is player
            and (plan.expected, plan.new_state, plan.item_id)
            == (sealed.expected, sealed.state, sealed.item.id)
            and _owned_fingerprint(player) == plan.expected
            and _typed((plan.expected, plan.new_state, plan.item_id, sealed.receipt))
            == sealed.signature,
            "stale or changed anvil choice",
        )
        player.add_item(sealed.item.id)
        player.wisp_ownership_state = plan.new_state
        publish_ownership_receipt(sealed.receipt)
        return sealed.item
    except WispError as exc:
        raise IllegalAction(str(exc)) from exc


def supply_component_anvil_options(player, earned_id, options, round_id):
    validate_owned_wisp_ownership_facts(player, round_id=round_id)
    _require(player.alive, "dead owner cannot open anvil")
    state = player.wisp_ownership_state
    _require(
        state.history_known and bool(state.earned_anvils), "no earned unopened anvil"
    )
    head = state.earned_anvils[0]
    _require(
        type(earned_id) is str and head.earned_id == earned_id and head.options is None,
        "foreign or opened anvil",
    )
    _require(type(options) in (list, tuple), "invalid supplied options")
    head = replace(head, options=tuple(options))
    new = replace(
        state,
        earned_anvils=(head, *state.earned_anvils[1:]),
        revision=state.revision + 1,
    )
    validate_wisp_ownership_state(player.data, new, round_id=round_id)
    player.wisp_ownership_state = new
    publish_ownership_receipt(
        WispOwnershipReceipt(
            "anvil_open",
            player.player_id,
            _round(round_id),
            head.purchase,
            "supplied",
            len(head.options),
            len(head.options),
            earned_id=head.earned_id,
        )
    )
    return head


@dataclass(frozen=True)
class OwnershipPurchasePlan:
    state: WispOwnershipState
    owned_plan: object | None
    pool: tuple
    rng: tuple
    receipt: WispOwnershipReceipt


def prepare_ownership_purchase(player, pool, rng, cap, purchase):
    """One detached weighted draw over complete successful owned outcomes."""
    import random

    from engine import board_transitions
    from engine.player import COPIES_TO_UPGRADE, IllegalAction

    validate_owned_wisp_ownership_facts(player, round_id=purchase.purchase_round)
    state = player.wisp_ownership_state
    _require(
        state.history_known and state.temporary_purchase is None,
        "ownership purchase unavailable",
    )
    new = replace(state, revision=state.revision + 1)
    owned = None
    counts = pool.snapshot()
    draw_rng = random.Random()
    draw_rng.setstate(rng.getstate())
    cid = None
    star = None
    copies = 0
    if cap.effect_id in (
        "wisp_temporary_champion",
        "wisp_random_champion",
        "wisp_starred_champion",
    ):
        star = cap.params.get("StarLevel", 1)
        copies = COPIES_TO_UPGRADE ** (star - 1)
        lease = (
            TemporaryUnitLease(purchase)
            if cap.effect_id == "wisp_temporary_champion"
            else None
        )
        plans = {}
        for candidate in sorted(counts):
            champ = player.data.champions[candidate]
            if champ.cost != cap.params["UnitTier"] or counts[candidate] < copies:
                continue
            try:
                plans[candidate] = board_transitions.plan_owned_transition(
                    player,
                    "acquire",
                    champion_id=candidate,
                    star_level=star,
                    temporary_lease=lease,
                )
            except IllegalAction:
                continue
        _require(bool(plans), "no complete pool-backed ownership outcome")
        candidates = sorted(plans)
        cid = (
            draw_rng.choices(candidates, weights=[counts[x] for x in candidates], k=1)[
                0
            ]
            if player.config.shop_draw_weighting == "by_copies"
            else draw_rng.choice(candidates)
        )
        owned = plans[cid]
        counts[cid] -= copies
        if lease is not None:
            new = replace(new, temporary_purchase=purchase)
    elif cap.effect_id == "wisp_temporary_items":
        try:
            owned = board_transitions.plan_owned_transition(
                player, "temporary_items", purchase=purchase
            )
        except IllegalAction as exc:
            raise WispError(str(exc)) from exc
        new = replace(new, temporary_purchase=purchase)
    elif cap.effect_id == "wisp_death_anvil":
        new = replace(
            new,
            blood_contracts=(*state.blood_contracts, BloodIronContract(purchase, 0)),
        )
    else:
        raise WispError("unsupported ownership purchase")
    validate_wisp_ownership_state(player.data, new, round_id=purchase.purchase_round)
    receipt = WispOwnershipReceipt(
        "purchase",
        player.player_id,
        purchase.purchase_round,
        purchase,
        "committed",
        1,
        1,
        champion_id=cid,
        star_level=star,
        physical_copies=copies,
    )
    return OwnershipPurchasePlan(
        new, owned, tuple(sorted(counts.items())), draw_rng.getstate(), receipt
    )


def expire_temporary_ownership(player, pool, round_id, reason="round_complete"):
    if not compile_wisp_ownership_capabilities(player.data).enabled:
        return None
    state = player.wisp_ownership_state
    validate_wisp_ownership_state(player.data, state)
    purchase = state.temporary_purchase
    if purchase is None or purchase.purchase_round > _round(round_id):
        return None
    from engine import board_transitions

    plan = board_transitions.plan_owned_transition(
        player, "expire_temporary", pool=pool, purchase=purchase
    )
    new = replace(state, temporary_purchase=None, revision=state.revision + 1)
    result, outbox = board_transitions.install_owned_transition(player, plan, pool)
    player.wisp_ownership_state = new
    receipt = WispOwnershipReceipt(
        "expiry", player.player_id, _round(round_id), purchase, reason, 1, 1
    )
    board_transitions.drain_owned_transition_outbox(outbox)
    publish_ownership_receipt(receipt)
    return receipt


@dataclass(frozen=True)
class WispOwnershipCombatContext:
    owner_id: int
    side: int
    source_role: str
    state: WispOwnershipState
    signature: tuple


@dataclass(frozen=True)
class WispOwnershipCombatIntent:
    owner_id: int
    round_id: tuple
    kind: str
    state: WispOwnershipState
    owned_temporary_signature: tuple


@dataclass(frozen=True)
class WispOwnershipDeathFact:
    victim_uid: int
    side: int
    death_ordinal: int
    occurred_at: float


@dataclass(frozen=True)
class WispOwnershipCombatFact:
    owner_id: int
    side: int
    source_role: str
    state: WispOwnershipState
    signature: tuple
    deaths: tuple[WispOwnershipDeathFact, ...]


def _combat_signature(units):
    return tuple(
        (u.uid, u.champion.id, u.star_level, u.team, u.is_summon) for u in units
    )


def _temporary_signature(player):
    return tuple(
        (
            u.uid,
            u.temporary_ownership_known,
            u.temporary_unit_lease,
            u.temporary_item_grants,
            tuple(i.id for i in u.items),
        )
        for u in player.all_units
    )


def validate_wisp_ownership_combat_projection(player, round_id=None):
    if not compile_wisp_ownership_capabilities(player.data).enabled:
        return
    if round_id is None:
        round_id = getattr(getattr(player, "wisp_state", None), "round_id", None)
    validate_owned_wisp_ownership_facts(player, round_id=round_id)
    _require(
        player.wisp_ownership_state.history_known, "unknown combat ownership history"
    )


def attach_wisp_ownership_context(player, units, *, side=None, source_role="owner"):
    if not compile_wisp_ownership_capabilities(player.data).enabled:
        return units
    from engine.rival import RivalDeployment

    validate_wisp_ownership_combat_projection(player)
    sides = {u.team for u in units}
    side = next(iter(sides), 0) if side is None else side
    _require(
        type(side) is int
        and side in (0, 1)
        and (not sides or sides == {side})
        and source_role in ("owner", "ghost_source"),
        "invalid ownership deployment side/role",
    )
    context = WispOwnershipCombatContext(
        player.player_id,
        side,
        source_role,
        player.wisp_ownership_state,
        _combat_signature(units),
    )
    return RivalDeployment(
        units,
        getattr(units, "rival_context", None),
        wisp_context=getattr(units, "wisp_context", None),
        wisp_effect_context=getattr(units, "wisp_effect_context", None),
        wisp_ownership_context=context,
    )


def capture_wisp_ownership_intent(player, round_id, kind):
    if not compile_wisp_ownership_capabilities(player.data).enabled:
        return None
    validate_wisp_ownership_combat_projection(player, round_id)
    _require(player.alive, "dead owner cannot enter ownership combat")
    return WispOwnershipCombatIntent(
        player.player_id,
        _round(round_id),
        kind,
        player.wisp_ownership_state,
        _temporary_signature(player),
    )


def _active(state):
    return state.temporary_purchase is not None or bool(state.blood_contracts)


class WispOwnershipTracker:
    def __init__(self, simulator, incoming):
        self.sim = simulator
        self.contexts = []
        self.deaths = []
        self.death_ordinal = 0
        self.initial = {p.uid: p for p in simulator._participants}
        for side, units in enumerate(incoming):
            context = getattr(units, "wisp_ownership_context", None)
            if context is not None:
                _require(
                    type(context) is WispOwnershipCombatContext
                    and type(context.owner_id) is int
                    and context.owner_id >= 0
                    and type(context.side) is int
                    and context.side == side
                    and context.source_role in ("owner", "ghost_source")
                    and type(context.signature) is tuple
                    and context.signature == _combat_signature(units),
                    "stale ownership deployment",
                )
                validate_wisp_ownership_state(simulator.data, context.state)
                _require(
                    context.state.history_known, "unknown ownership deployment state"
                )
            self.contexts.append(
                context if context is not None and _active(context.state) else None
            )

    def record_death(self, victim):
        if not any(self.contexts):
            return
        self.death_ordinal += 1
        p = self.initial.get(victim.uid)
        if (
            p is not None
            and not p.is_summon
            and p.champion_id in self.sim.data.champions
        ):
            self.deaths.append(
                WispOwnershipDeathFact(p.uid, p.team, self.death_ordinal, self.sim.t)
            )

    def finish(self):
        return tuple(
            WispOwnershipCombatFact(
                c.owner_id,
                c.side,
                c.source_role,
                c.state,
                c.signature,
                tuple(self.deaths),
            )
            for c in self.contexts
            if c is not None
        )


def validate_wisp_ownership_result(data, result, round_id):
    from engine.combat import CombatParticipant

    _require(
        type(result.participants) is tuple
        and type(result.wisp_ownership_facts) is tuple
        and type(result.wisp_ownership_deaths) is tuple,
        "mutable ownership result",
    )
    _require(
        type(result.duration) in (int, float)
        and math.isfinite(result.duration)
        and result.duration >= 0,
        "invalid ownership result duration",
    )
    participants = {}
    for p in result.participants:
        _require(
            type(p) is CombatParticipant
            and type(p.uid) is int
            and p.uid >= 0
            and type(p.team) is int
            and p.team in (0, 1)
            and type(p.star_level) is int
            and p.star_level >= 1
            and type(p.is_summon) is bool
            and type(p.champion_id) is str,
            "invalid ownership participant",
        )
        _require(p.uid not in participants, "duplicate ownership participant")
        participants[p.uid] = p
    last = 0
    when = 0
    for death in result.wisp_ownership_deaths:
        _require(
            type(death) is WispOwnershipDeathFact
            and type(death.victim_uid) is int
            and type(death.side) is int
            and type(death.death_ordinal) is int
            and death.death_ordinal > last
            and type(death.occurred_at) in (int, float)
            and math.isfinite(death.occurred_at)
            and when <= death.occurred_at
            and round(death.occurred_at, 4) <= result.duration,
            "invalid ownership death ordinal/time",
        )
        p = participants.get(death.victim_uid)
        _require(
            p is not None
            and p.team == death.side
            and not p.is_summon
            and p.champion_id in data.champions,
            "ownership death is not an initial native champion",
        )
        last = death.death_ordinal
        when = death.occurred_at
    facts = {}
    for fact in result.wisp_ownership_facts:
        _require(
            type(fact) is WispOwnershipCombatFact
            and type(fact.owner_id) is int
            and fact.owner_id >= 0
            and type(fact.side) is int
            and fact.side in (0, 1)
            and fact.source_role in ("owner", "ghost_source")
            and fact.side not in facts
            and type(fact.signature) is tuple
            and _typed(fact.deaths) == _typed(result.wisp_ownership_deaths),
            "invalid ownership combat fact",
        )
        validate_wisp_ownership_state(data, fact.state, round_id=round_id)
        _require(
            fact.state.history_known and _active(fact.state),
            "empty or unknown ownership combat fact",
        )
        expected = tuple(
            (p.uid, p.champion_id, p.star_level, p.team, p.is_summon)
            for p in result.participants
            if p.team == fact.side
        )
        _require(
            _typed(fact.signature) == _typed(expected),
            "ownership cohort differs from actual initial participants",
        )
        facts[fact.side] = fact
    return facts


def validate_result_intents(data, result, round_id, intents):
    active = [
        (side, intent)
        for side, intent in intents
        if intent is not None and _active(intent.state)
    ]
    if not active:
        return {}
    if {p.team for p in result.participants} != {0, 1}:
        return {}
    facts = validate_wisp_ownership_result(data, result, round_id)
    for side, intent in active:
        fact = facts.get(side)
        _require(
            fact is not None
            and fact.owner_id == intent.owner_id
            and fact.source_role == "owner"
            and fact.state == intent.state,
            "actual ownership result differs from captured intent",
        )
    return facts


def validate_wisp_ownership_settlement(player, pool, result, side, intent):
    _require(
        player.wisp_ownership_state == intent.state
        and _temporary_signature(player) == intent.owned_temporary_signature,
        "stale actual ownership settlement",
    )
    validate_owned_wisp_ownership_facts(player, round_id=intent.round_id)
    facts = validate_result_intents(
        player.data, result, intent.round_id, [(side, intent)]
    )
    _require(side in facts, "no actual ownership combat")
    if intent.state.temporary_purchase is not None:
        from engine import board_transitions

        board_transitions.plan_owned_transition(
            player,
            "expire_temporary",
            pool=pool,
            purchase=intent.state.temporary_purchase,
        )


def settle_wisp_ownership(player, pool, result, side, intent):
    state = player.wisp_ownership_state
    _require(
        state == intent.state
        and _temporary_signature(player) == intent.owned_temporary_signature,
        "stale actual ownership settlement",
    )
    facts = validate_result_intents(
        player.data, result, intent.round_id, [(side, intent)]
    )
    _require(side in facts, "no actual ownership combat")
    count = len(result.wisp_ownership_deaths)
    contracts = []
    earned = list(state.earned_anvils)
    completed = 0
    for c in state.blood_contracts:
        cap = _purchase(player.data, c.purchase, effect_ids=("wisp_death_anvil",))
        deaths = c.deaths + count
        if deaths >= cap.params["NumDeathsToProc"]:
            completed += cap.params["AnvilsPerProc"]
            if player.alive:
                import hashlib

                base = repr(
                    (player.player_id, _purchase_key(c.purchase), intent.round_id)
                ).encode()
                for ordinal in range(cap.params["AnvilsPerProc"]):
                    earned.append(
                        EarnedComponentAnvil(
                            hashlib.sha256(base + str(ordinal).encode()).hexdigest(),
                            c.purchase,
                            intent.round_id,
                            None,
                        )
                    )
        else:
            contracts.append(replace(c, deaths=deaths))
    new = replace(
        state,
        blood_contracts=tuple(contracts),
        earned_anvils=tuple(earned),
        revision=state.revision + 1,
    )
    # Preflight lossless exact expiry before publishing any state or callback.
    from engine import board_transitions

    plan = None
    if state.temporary_purchase is not None:
        plan = board_transitions.plan_owned_transition(
            player, "expire_temporary", pool=pool, purchase=state.temporary_purchase
        )
        new = replace(new, temporary_purchase=None)
    if plan is not None:
        _, outbox = board_transitions.install_owned_transition(player, plan, pool)
    else:
        outbox = ()
    player.wisp_ownership_state = new
    receipt = WispOwnershipReceipt(
        "progress",
        player.player_id,
        intent.round_id,
        state.temporary_purchase,
        "settled" if player.alive else "eliminated_owner",
        count,
        completed if player.alive else 0,
    )
    board_transitions.drain_owned_transition_outbox(outbox)
    publish_ownership_receipt(receipt)
    return receipt


def _typed(value):
    """Detached type-tagged seal: Python bool/int aliases never share identity."""
    from collections.abc import Mapping
    from dataclasses import fields, is_dataclass

    if value is None or type(value) in (bool, int, float, str):
        return type(value), value
    if isinstance(value, type):
        return type, value
    if isinstance(value, Mapping):
        return type(value), tuple(
            (_typed(k), _typed(v))
            for k, v in sorted(value.items(), key=lambda kv: repr(kv[0]))
        )
    if type(value) in (tuple, list):
        return type(value), tuple(_typed(v) for v in value)
    if is_dataclass(value):
        return type(value), tuple(
            (f.name, _typed(getattr(value, f.name))) for f in fields(value)
        )
    return type(value), id(value)


def private_ownership_identity(owner):
    if not compile_wisp_ownership_capabilities(owner.data).enabled:
        return ()
    return (
        _typed(owner.player_id),
        _typed(owner.wisp_ownership_state),
        tuple((_typed(u.uid), _typed(_unit_state(u))) for u in owner.all_units),
    )

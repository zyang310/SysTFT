"""Source-compiled shop clauses and immutable owner histories (161.45).

Match authenticates real combat settlement. Pure transitions here cannot
authenticate a result, and rich transport never dispatches an economic event.
"""

from __future__ import annotations

import math
import random
from collections import Counter
from dataclasses import dataclass, fields, replace

from engine import shop
from engine.economy import RoundId
from engine.traits import active_traits

RIFT = "DA_Riftbeast18"
INFERNO = "DA_18_Inferno"
_RIFT_EFFECTS = frozenset(
    ("trait_DA_Riftbeast18_5", "trait_DA_Riftbeast18_7", "trait_DA_Riftbeast18_10")
)
_INFERNO_EFFECTS = frozenset(
    ("trait_DA_18_Inferno_3", "trait_DA_18_Inferno_5", "trait_DA_18_Inferno_7")
)
_KINDS = frozenset(("player_combat", "pve", "ghost"))


@dataclass(frozen=True)
class ShopCapabilities:
    enabled: bool
    rift_cadence: int | None
    inferno_slot_counts: tuple[int, ...]
    inferno_max_slots: int | None


@dataclass(frozen=True)
class ShopEntitlement:
    origin_round: tuple[int, int]
    origin_kind: str
    source_trait: str
    slots: int | None = None


@dataclass(frozen=True)
class ShopTraitState:
    rift_cadence_known: bool
    rift_residual: int | None
    rift_pending_history_known: bool
    rift_pending: tuple[ShopEntitlement, ...]
    inferno_pending_history_known: bool
    inferno_pending: tuple[ShopEntitlement, ...]
    last_automatic_round: tuple[int, int] | None


@dataclass(frozen=True)
class ShopCombatIntent:
    owner_id: int
    round_id: tuple[int, int]
    kind: str
    rift_cadence: int | None = None
    inferno_slots: int | None = None


@dataclass(frozen=True)
class ShopSettlementReceipt:
    owner_id: int
    round_id: tuple[int, int]
    kind: str
    phase: str
    owner_alive: bool
    rift_active: bool
    residual_before: int | None
    residual_after: int | None
    rift_scheduled: int
    inferno_slots_scheduled: int | None
    reason: str


@dataclass(frozen=True)
class ShopSlotReceipt:
    index: int
    base_tier: int
    base_id: str | None
    native_filter: str | None
    selected: bool = False
    target_tier: int | None = None
    replacement_id: str | None = None
    reason: str = "base_draw"


@dataclass(frozen=True)
class ShopRefreshReceipt:
    owner_id: int
    round_id: tuple[int, int]
    phase: str
    skipped: bool
    rift_consumed: bool
    inferno_slots: int | None
    selected_slots: tuple[int, ...]
    slots_before: tuple[str | None, ...]
    slots_after: tuple[str | None, ...]
    draws: tuple[ShopSlotReceipt, ...]
    returned: tuple[tuple[str, int], ...]
    reserved: tuple[tuple[str, int], ...]
    reason: str


@dataclass(frozen=True)
class WispCoveredShopRefreshReceipt(ShopRefreshReceipt):
    hidden_reservation_returned: bool


@dataclass(frozen=True)
class AutomaticShopPlan:
    owner_identity: int
    owner_id: int
    expected_level: int
    expected_slots: tuple[str | None, ...]
    expected_pool: tuple[tuple[str, int], ...]
    expected_rng: tuple
    expected_state: ShopTraitState
    new_pool: tuple[tuple[str, int], ...]
    new_rng: tuple
    new_state: ShopTraitState
    receipt: ShopRefreshReceipt
    expected_shop_lifecycle: tuple = ()
    new_offers: tuple = ()
    guarantee_receipt: object = None
    seal: object = None


_AUTO_KEY = object()


class _AutomaticSeal:
    __slots__ = ("payload",)

    def __init__(self, payload, key):
        if key is not _AUTO_KEY:
            raise ValueError("automatic shop seal is internal")
        object.__setattr__(self, "payload", payload)

    def __setattr__(self, name, value):
        raise AttributeError("automatic shop seal is immutable")


def _automatic_payload(plan):
    return tuple(getattr(plan, f.name) for f in fields(plan) if f.name != "seal")


def _sealed_automatic(plan):
    return replace(plan, seal=_AutomaticSeal(_automatic_payload(plan), _AUTO_KEY))


def _source_integer(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'{name} requires an authored positive integer')
    if not math.isfinite(value) or value <= 0 or value != int(value):
        raise ValueError(f'{name} requires an authored positive integer')
    return int(value)


def _round(value):
    if isinstance(value, RoundId):
        value = (value.stage, value.round)
    if not isinstance(value, tuple) or len(value) != 2 or any(isinstance(n, bool) or not isinstance(n, int) or n < 1 for n in value):
        raise ValueError('shop trait round must contain two positive integers')
    return value


def compile_shop_capabilities(data) -> ShopCapabilities:
    cadences, slots = set(), set()
    for tid, effects, key, values in ((RIFT, _RIFT_EFFECTS, 'OverrunCombats', cadences), (INFERNO, _INFERNO_EFFECTS, 'LuckySlotCount', slots)):
        trait = data.traits.get(tid)
        for bp in trait.breakpoints if trait else ():
            if bp.effect_id in effects:
                values.add(_source_integer(bp.params.get(key), key))
    if len(cadences) > 1:
        raise ValueError('ambiguous authored Rift cadence domain')
    cadence = next(iter(cadences), None)
    return ShopCapabilities(bool(cadences or slots), cadence, tuple(sorted(slots)), max(slots) if slots else None)


def fresh_shop_trait_state(data) -> ShopTraitState:
    c = compile_shop_capabilities(data)
    rift = c.rift_cadence is not None
    return ShopTraitState(rift, 0 if rift else None, rift, (), bool(c.inferno_slot_counts), (), None)


def unknown_shop_trait_state(data) -> ShopTraitState:
    compile_shop_capabilities(data)
    return ShopTraitState(False, None, False, (), False, (), None)


def validate_shop_trait_state(data, state) -> None:
    c = compile_shop_capabilities(data)
    if not isinstance(state, ShopTraitState):
        raise ValueError('shop_trait_state must be an immutable ShopTraitState')
    for name in ('rift_cadence_known', 'rift_pending_history_known', 'inferno_pending_history_known'):
        if type(getattr(state, name)) is not bool:
            raise ValueError(f'{name} must be boolean')
    if state.rift_cadence_known:
        n = state.rift_residual
        if c.rift_cadence is None or isinstance(n, bool) or not isinstance(n, int) or not 0 <= n < c.rift_cadence:
            raise ValueError('Rift residual outside authored cadence domain')
    elif state.rift_residual is not None:
        raise ValueError('unknown Rift cadence requires residual None')
    if c.rift_cadence is None and state.rift_pending_history_known:
        raise ValueError('Rift history requires a registered source capability')
    if not c.inferno_slot_counts and state.inferno_pending_history_known:
        raise ValueError('Inferno history requires a registered source capability')
    for tid, queue in ((RIFT, state.rift_pending), (INFERNO, state.inferno_pending)):
        if not isinstance(queue, tuple):
            raise ValueError('shop entitlement queues must be immutable tuples')
        previous = None
        for h in queue:
            if not isinstance(h, ShopEntitlement) or h.source_trait != tid or h.origin_kind not in _KINDS:
                raise ValueError('invalid shop entitlement identity/kind')
            origin = _round(h.origin_round)
            if previous is not None and origin <= previous:
                raise ValueError('duplicate or unordered entitlement provenance')
            previous = origin
            if tid == RIFT:
                if c.rift_cadence is None or h.slots is not None:
                    raise ValueError('Rift entitlement requires registered source and no slot magnitude')
            elif isinstance(h.slots, bool) or not isinstance(h.slots, int) or h.slots not in c.inferno_slot_counts:
                raise ValueError('Inferno entitlement slots outside authored source domain')
    if state.last_automatic_round is not None:
        _round(state.last_automatic_round)


def shop_trait_state_to_primitive(data, state) -> dict:
    validate_shop_trait_state(data, state)
    out = {}
    for f in fields(ShopTraitState):
        value = getattr(state, f.name)
        if f.name in ('rift_pending', 'inferno_pending'):
            value = [dict(origin_round=list(h.origin_round), origin_kind=h.origin_kind, source_trait=h.source_trait, slots=h.slots) for h in value]
        elif f.name == 'last_automatic_round' and value is not None:
            value = list(value)
        out[f.name] = value
    return out


def shop_trait_state_from_primitive(data, raw) -> ShopTraitState:
    if not isinstance(raw, dict) or set(raw) != {f.name for f in fields(ShopTraitState)}:
        raise ValueError('shop_trait_state primitive fields are invalid')
    copied = dict(raw)
    for name in ('rift_pending', 'inferno_pending'):
        if not isinstance(copied[name], (list, tuple)):
            raise ValueError('shop entitlement primitive queue must be an array')
        heads = []
        for h in copied[name]:
            if not isinstance(h, dict) or set(h) != {f.name for f in fields(ShopEntitlement)} or not isinstance(h['origin_round'], (list, tuple)):
                raise ValueError('shop entitlement primitive fields are invalid')
            heads.append(ShopEntitlement(tuple(h['origin_round']), h['origin_kind'], h['source_trait'], h['slots']))
        copied[name] = tuple(heads)
    if copied['last_automatic_round'] is not None:
        if not isinstance(copied['last_automatic_round'], (list, tuple)):
            raise ValueError('last automatic round must be an array or None')
        copied['last_automatic_round'] = tuple(copied['last_automatic_round'])
    state = ShopTraitState(**copied)
    validate_shop_trait_state(data, state)
    return state


def validate_shop_policy_projection(player, round_id) -> None:
    state = player.shop_trait_state
    validate_shop_trait_state(player.data, state)
    current = _round(round_id)
    for tid, queue in ((RIFT, state.rift_pending), (INFERNO, state.inferno_pending)):
        if len(queue) > 1:
            raise ValueError(f'{tid} queue length {len(queue)} exceeds fixed-policy admission; engine/rich codec supports the full queue')
        if any(h.origin_round > current for h in queue):
            raise ValueError(f'{tid} entitlement origin is in the future relative to {current}')
    if state.last_automatic_round is not None and state.last_automatic_round > current:
        raise ValueError(f'shop last automatic round is in the future relative to {current}')


def capture_combat_intent(player, round_id, kind) -> ShopCombatIntent:
    c = compile_shop_capabilities(player.data)
    if kind not in _KINDS:
        raise ValueError('shop combat intent requires an actual combat kind')
    active = active_traits(player.board_units, player.data)
    rift = active.get(RIFT)
    inferno = active.get(INFERNO)
    return ShopCombatIntent(player.player_id, _round(round_id), kind,
        c.rift_cadence if rift and rift.effect_id in _RIFT_EFFECTS else None,
        _source_integer(inferno.params.get('LuckySlotCount'), 'LuckySlotCount') if inferno and inferno.effect_id in _INFERNO_EFFECTS else None)


def advance_combat_intent(data, state, intent, *, owner_alive: bool):
    validate_shop_trait_state(data, state)
    c = compile_shop_capabilities(data)
    if not isinstance(intent, ShopCombatIntent) or isinstance(intent.owner_id, bool) or not isinstance(intent.owner_id, int) or intent.owner_id < 0:
        raise ValueError('shop combat intent owner is invalid')
    current = _round(intent.round_id)
    if intent.kind not in _KINDS or type(owner_alive) is not bool:
        raise ValueError('shop combat kind/alive fact is invalid')
    if intent.rift_cadence is not None and (_source_integer(intent.rift_cadence, 'OverrunCombats') != c.rift_cadence):
        raise ValueError('intent cadence differs from registered source')
    if intent.inferno_slots is not None and (_source_integer(intent.inferno_slots, 'LuckySlotCount') not in c.inferno_slot_counts):
        raise ValueError('intent Inferno slots differ from registered source')
    after = state
    scheduled = 0
    slots = None
    if owner_alive:
        if intent.rift_cadence is not None and state.rift_cadence_known:
            residual = state.rift_residual + 1
            pending = state.rift_pending
            if residual == intent.rift_cadence:
                residual = 0
                pending += (ShopEntitlement(current, intent.kind, RIFT),)
                scheduled = 1
            after = replace(after, rift_residual=residual, rift_pending=pending)
        if intent.inferno_slots is not None:
            slots = int(intent.inferno_slots)
            after = replace(after, inferno_pending=state.inferno_pending + (ShopEntitlement(current, intent.kind, INFERNO, slots),))
    validate_shop_trait_state(data, after)
    receipt = ShopSettlementReceipt(intent.owner_id, current, intent.kind, 'settlement', owner_alive,
        intent.rift_cadence is not None, state.rift_residual, after.rift_residual, scheduled, slots,
        'owner_dead' if not owner_alive else 'scheduled' if scheduled or slots is not None else 'cadence_or_inactive')
    return after, receipt


def publish_receipt(receipt):
    """Dynamic instrumentation boundary; ordinary execution has no observer."""
    return receipt


@dataclass(frozen=True)
class InfernoTransformPlan:
    slots: tuple[str | None, ...]
    pool: tuple[tuple[str, int], ...]
    rng_state: tuple
    selected: tuple[int, ...]
    draws: tuple[ShopSlotReceipt, ...]
    returned: tuple[tuple[str, int], ...]
    reserved: tuple[tuple[str, int], ...]
    offers: tuple = ()


def prepare_inferno_transform(
    data, initial_slots, pool, rng, slot_count, *, native_trait=None, offers=None
):
    """Detached45 ignition transform, shared with supplied Flash Fire (161.49)."""
    if type(slot_count) is not int or slot_count < 0 or pool.data is not data:
        raise ValueError("invalid Inferno transform source count/pool")
    from engine.shop_offers import ShopOffer, offer_copies, validate_shop_offers

    typed = (
        list(None if cid is None else ShopOffer(cid) for cid in initial_slots)
        if offers is None
        else list(offers)
    )
    validate_shop_offers(data, typed, slots=initial_slots)
    slots = list(initial_slots)
    prepared_pool, prepared_rng = pool.detached(), random.Random()
    prepared_rng.setstate(rng.getstate())
    returned, reserved = Counter(), Counter()
    eligible = [
        i
        for i, cid in enumerate(slots)
        if cid is not None and INFERNO not in data.champions[cid].traits
    ]
    selected = (
        tuple(sorted(prepared_rng.sample(eligible, min(slot_count, len(eligible)))))
        if slot_count and eligible
        else ()
    )
    tiers, draws = set(data.config.pool_sizes), []
    for index in selected:
        original = slots[index]
        target = data.champions[original].cost + 1
        cid = None
        reason = "no_next_tier"
        if target in tiers:
            replacement = prepared_pool.draw_offer(
                target,
                prepared_rng,
                star_level=typed[index].star_level,
                native_trait=native_trait,
            )
            cid = None if replacement is None else replacement.champion_id
            reason = "delivered" if cid is not None else "next_tier_exhausted"
        if cid is not None:
            count = offer_copies(typed[index])
            prepared_pool.return_to_pool(original, count)
            returned[original] += count
            reserved[cid] += count
            slots[index] = cid
            typed[index] = replacement
        draws.append(
            ShopSlotReceipt(
                index,
                data.champions[original].cost,
                original,
                native_trait,
                selected=True,
                target_tier=target,
                replacement_id=cid,
                reason=reason,
            )
        )
    return InfernoTransformPlan(
        tuple(slots),
        tuple(sorted(prepared_pool.snapshot().items())),
        prepared_rng.getstate(),
        selected,
        tuple(draws),
        tuple(sorted(returned.items())),
        tuple(sorted(reserved.items())),
        tuple(typed),
    )


def prepare_automatic_shop(player, pool, rng, round_id) -> AutomaticShopPlan:
    state = player.shop_trait_state
    validate_shop_trait_state(player.data, state)
    current = _round(round_id)
    from engine.shop_offers import (
        validate_owned_shop_offer_facts,
        validate_shop_offer_policy_projection,
    )

    validate_owned_shop_offer_facts(player)
    validate_shop_offer_policy_projection(player, current)
    old_slots, old_pool, old_rng = (
        tuple(player.shop.slots),
        tuple(sorted(pool.snapshot().items())),
        rng.getstate(),
    )
    if pool.data is not player.data:
        raise ValueError("shop pool and owner must share loaded data")
    if state.last_automatic_round is not None and current < state.last_automatic_round:
        raise ValueError("automatic shop round precedes previous automatic round")
    skipped = current == state.last_automatic_round
    if not skipped and any(
        h.origin_round >= current for h in (*state.rift_pending, *state.inferno_pending)
    ):
        raise ValueError("automatic shop must follow entitlement origin round")
    lifecycle = (
        player.shop.revision,
        player.wisp_state,
        player.shop._restore_epoch,
        player.shop.offers,
        player.shop.guarantee_state,
        player.avatar_origin(),
    )
    if skipped:
        receipt = ShopRefreshReceipt(
            player.player_id,
            current,
            "automatic",
            True,
            False,
            None,
            (),
            old_slots,
            old_slots,
            (),
            (),
            (),
            "same_round",
        )
        return _sealed_automatic(
            AutomaticShopPlan(
                id(player),
                player.player_id,
                player.level,
                old_slots,
                old_pool,
                old_rng,
                state,
                old_pool,
                old_rng,
                state,
                receipt,
                lifecycle,
            )
        )
    from engine import wisps

    wisps.before_shop_refresh(player.shop)
    prepared_pool = pool.detached()
    prepared_rng = random.Random()
    prepared_rng.setstate(old_rng)
    returned, reserved = Counter(), Counter()
    from engine.shop_offers import offer_copies, prepare_search_party_transform

    for offer in player.shop.offers:
        if offer is not None:
            count = offer_copies(offer)
            prepared_pool.return_to_pool(offer.champion_id, count)
            returned[player.data.champions[offer.champion_id].pool_id] += count
    native = RIFT if state.rift_pending else None
    slots, draws = [], []
    for index in range(player.data.config.shop_slots):
        tier = shop.roll_cost_tier(player.data.config, player.level, prepared_rng)
        cid = (
            prepared_pool.draw(tier, prepared_rng)
            if native is None
            else prepared_pool.draw(tier, prepared_rng, native_trait=native)
        )
        slots.append(cid)
        if cid is not None:
            reserved[cid] += 1
        draws.append(
            ShopSlotReceipt(
                index,
                tier,
                cid,
                native,
                reason="base_draw" if cid else "base_tier_exhausted",
            )
        )
    head = state.inferno_pending[0] if state.inferno_pending else None
    transform = prepare_inferno_transform(
        player.data,
        slots,
        prepared_pool,
        prepared_rng,
        head.slots if head else 0,
        native_trait=native,
    )
    slots, selected = list(transform.slots), transform.selected
    prepared_pool.replace_snapshot(dict(transform.pool))
    prepared_rng.setstate(transform.rng_state)
    returned.update(dict(transform.returned))
    reserved.update(dict(transform.reserved))
    for draw in transform.draws:
        draws[draw.index] = draw
    party = prepare_search_party_transform(
        player.data,
        transform.offers,
        prepared_pool,
        prepared_rng,
        player.shop.guarantee_state,
        native_trait=native,
        revision_before=player.shop.revision,
    )
    prepared_pool.replace_snapshot(dict(party.pool))
    prepared_rng.setstate(party.rng)
    from engine.set18_avatar import refreshed_offers

    offers = refreshed_offers(player.data, player.shop.offers, party.offers,
                              prepared_rng, origin=lifecycle[-1])
    slots = [None if o is None else o.champion_id for o in offers]
    new_state = replace(
        state,
        rift_pending=state.rift_pending[1:] if native else (),
        inferno_pending=state.inferno_pending[1:] if head else (),
        last_automatic_round=current,
    )
    validate_shop_trait_state(player.data, new_state)
    receipt = ShopRefreshReceipt(
        player.player_id,
        current,
        "automatic",
        False,
        native is not None,
        head.slots if head else None,
        selected,
        old_slots,
        tuple(slots),
        tuple(draws),
        tuple(sorted(returned.items())),
        tuple(sorted(reserved.items())),
        "attempted",
    )
    if player.wisp_state.offer is not None:
        public_returns = Counter(dict(receipt.returned))
        hidden = old_slots[-1]
        if hidden is not None:
            public_returns[player.data.champions[hidden].pool_id] -= offer_copies(player.shop.offers[-1])
        visible = old_slots[:-1] + (None,)
        receipt = WispCoveredShopRefreshReceipt(
            **{f.name: getattr(receipt, f.name) for f in fields(receipt)},
            hidden_reservation_returned=hidden is not None,
        )
        receipt = replace(
            receipt,
            slots_before=visible,
            returned=tuple(sorted((cid, n) for cid, n in public_returns.items() if n)),
        )
    return _sealed_automatic(
        AutomaticShopPlan(
            id(player),
            player.player_id,
            player.level,
            old_slots,
            old_pool,
            old_rng,
            state,
            tuple(sorted(prepared_pool.snapshot().items())),
            prepared_rng.getstate(),
            new_state,
            receipt,
            lifecycle,
            offers,
            party.receipt,
        )
    )


def commit_automatic_shop(player, pool, rng, plan) -> ShopRefreshReceipt:
    if not isinstance(plan, AutomaticShopPlan):
        raise ValueError("automatic shop requires a prepared immutable plan")
    if not isinstance(
        plan.seal, _AutomaticSeal
    ) or plan.seal.payload != _automatic_payload(plan):
        raise ValueError("changed prepared automatic shop payload")
    actual = (
        id(player),
        player.player_id,
        player.level,
        tuple(player.shop.slots),
        tuple(sorted(pool.snapshot().items())),
        rng.getstate(),
        player.shop_trait_state,
    )
    expected = (
        plan.owner_identity,
        plan.owner_id,
        plan.expected_level,
        plan.expected_slots,
        plan.expected_pool,
        plan.expected_rng,
        plan.expected_state,
    )
    if (
        actual != expected
        or (
            player.shop.revision,
            player.wisp_state,
            player.shop._restore_epoch,
            player.shop.offers,
            player.shop.guarantee_state,
            player.avatar_origin(),
        )
        != plan.expected_shop_lifecycle
    ):
        raise ValueError("stale automatic shop plan")
    validate_shop_trait_state(player.data, plan.new_state)
    if not plan.receipt.skipped:
        from engine import wisps
        from engine.shop import _prepared_shop_refresh

        prepared = _prepared_shop_refresh(
            player.shop.refresh_fingerprint(pool, rng),
            plan.receipt.slots_after,
            plan.new_pool,
            plan.new_rng,
            wisps.refreshed_wisp_state(player.wisp_state),
            offers=plan.new_offers,
            guarantee_state=player.shop.guarantee_state,
            guarantee_receipt=plan.guarantee_receipt,
        )
        player.shop.commit_refresh(prepared, pool, rng, publish=False)
        player.shop_trait_state = plan.new_state
        if plan.guarantee_receipt is not None:
            from engine import shop_offers

            shop_offers.publish_search_party_receipt(plan.guarantee_receipt)
    return plan.receipt


def automatic_shop(player, pool, rng, round_id) -> ShopRefreshReceipt:
    receipt = commit_automatic_shop(player, pool, rng, prepare_automatic_shop(player, pool, rng, round_id))
    publish_receipt(receipt)
    return receipt

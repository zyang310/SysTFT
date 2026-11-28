"""Owned paid-Wisp facts, immutable combat census and actual settlement (161.49)."""

from __future__ import annotations

import math
from dataclasses import dataclass, fields
from types import MappingProxyType

from engine.wisp_commerce import paid_history_supported
from engine.wisps import WispError, _round

_EFFECTS = {
    "wisp_survivor_gold": ("gold", "GoldPerSurvivor", None),
    "wisp_timer_xp": ("xp", "XPAdded", "WaitTime"),
    "wisp_timer_rerolls": ("free_rerolls", "RerollsPerChampion", "WaitTime"),
}


def _require(condition, message):
    if not condition:
        raise WispError(message)


def _finite_number(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _number(value, name, *, integral=False):
    valid = _finite_number(value)
    _require(
        valid and value > 0 and (not integral or int(value) == value),
        f"invalid authored Wisp {name}",
    )
    return int(value) if integral else float(value)


@dataclass(frozen=True)
class WispRewardCapability:
    definition_id: str
    effect_id: str
    resource: str
    amount: int
    wait_time: float | None


@dataclass(frozen=True)
class PendingWispEffect:
    definition_id: str
    purchase_round: tuple[int, int]
    offer_token: str
    purchase_revision: int

    def __post_init__(self):
        object.__setattr__(self, "purchase_round", _round(self.purchase_round))


@dataclass(frozen=True)
class WispCombatState:
    history_known: bool
    pending: PendingWispEffect | None


def compile_wisp_reward_capabilities(data):
    result, signatures = {}, {}
    for ident, definition in getattr(data, "wisps", {}).items():
        if definition.effect_id not in _EFFECTS:
            continue
        _require(
            ident == definition.id and definition.variant == "base",
            "unsupported paid Wisp identity/variant",
        )
        resource, amount_key, wait_key = _EFFECTS[definition.effect_id]
        amount = _number(definition.params.get(amount_key), amount_key, integral=True)
        wait = _number(definition.params.get(wait_key), wait_key) if wait_key else None
        cap = WispRewardCapability(ident, definition.effect_id, resource, amount, wait)
        signature = (resource, amount, wait)
        _require(
            definition.effect_id not in signatures
            or signatures[definition.effect_id] == signature,
            "paid Wisp aliases have different future transitions",
        )
        signatures[definition.effect_id] = signature
        result[ident] = cap
    return MappingProxyType(result)


def fresh_wisp_combat_state(data):
    return WispCombatState(True, None)


def unknown_wisp_combat_state(data):
    return WispCombatState(False, None)


def validate_wisp_combat_state(data, state, *, round_id=None):
    _require(
        isinstance(state, WispCombatState) and type(state.history_known) is bool,
        "paid Wisp state must have exact knowledge",
    )
    if state.pending is not None:
        p = state.pending
        _require(
            state.history_known and isinstance(p, PendingWispEffect),
            "unknown or malformed paid Wisp pending",
        )
        _require(
            isinstance(p.definition_id, str)
            and p.definition_id in compile_wisp_reward_capabilities(data),
            "unsupported paid Wisp pending definition",
        )
        _round(p.purchase_round)
        _require(
            isinstance(p.offer_token, str) and bool(p.offer_token.strip()),
            "paid Wisp token absent",
        )
        _require(
            type(p.purchase_revision) is int and p.purchase_revision >= 0,
            "invalid paid Wisp purchase revision",
        )
        if round_id is not None:
            _require(
                p.purchase_round == _round(round_id),
                "paid Wisp pending is not in current round",
            )
    elif round_id is not None:
        _round(round_id)


def wisp_combat_state_to_primitive(data, state):
    validate_wisp_combat_state(data, state)
    raw = (
        None
        if state.pending is None
        else {f.name: getattr(state.pending, f.name) for f in fields(PendingWispEffect)}
    )
    if raw is not None:
        raw["purchase_round"] = list(raw["purchase_round"])
    return {"history_known": state.history_known, "pending": raw}


def wisp_combat_state_from_primitive(data, raw):
    if raw is None:
        return unknown_wisp_combat_state(data)
    _require(
        isinstance(raw, dict) and raw.keys() == {"history_known", "pending"},
        "invalid paid Wisp state fields",
    )
    pending = raw["pending"]
    if pending is not None:
        _require(
            isinstance(pending, dict)
            and pending.keys() == {f.name for f in fields(PendingWispEffect)},
            "invalid paid Wisp pending fields",
        )
        pending = PendingWispEffect(**pending)
    state = WispCombatState(raw["history_known"], pending)
    validate_wisp_combat_state(data, state)
    return state


def validate_owned_wisp_reward_facts(player):
    state = player.wisp_combat_state
    validate_wisp_combat_state(player.data, state)
    pending, shop = state.pending, player.wisp_state
    if (
        pending is not None
        and shop.context_known
        and shop.history_known
        and shop.round_id == pending.purchase_round
    ):
        _require(
            paid_history_supported(player.data, shop)
            and player.shop.revision > pending.purchase_revision,
            "earned paid Wisp contradicts unused budget or purchase revision",
        )


def validate_wisp_reward_policy_projection(player, round_id):
    if not compile_wisp_reward_capabilities(player.data):
        return
    _round(round_id)
    validate_owned_wisp_reward_facts(player)
    validate_wisp_combat_state(player.data, player.wisp_combat_state, round_id=round_id)
    _require(
        player.wisp_combat_state.history_known,
        "paid Wisp projection requires known own history",
    )


def validate_wisp_reward_combat_projection(player, round_id=None):
    if not compile_wisp_reward_capabilities(player.data):
        return
    validate_owned_wisp_reward_facts(player)
    validate_wisp_combat_state(player.data, player.wisp_combat_state, round_id=round_id)
    _require(
        player.wisp_combat_state.history_known,
        "paid Wisp combat requires known own history",
    )


def expire_wisp_combat_state(player, round_id, reason="round_complete"):
    """Genuine driver boundary only; transport and ordinary refresh never call it."""
    current = _round(round_id)
    validate_wisp_combat_state(player.data, player.wisp_combat_state)
    pending = player.wisp_combat_state.pending
    if pending is not None and pending.purchase_round <= current:
        player.wisp_combat_state = WispCombatState(True, None)
        return True
    return False


@dataclass(frozen=True)
class WispCohortMember:
    uid: int
    champion_id: str
    star_level: int
    side: int


@dataclass(frozen=True)
class WispCombatContext:
    owner_id: int
    pending: PendingWispEffect
    capability: WispRewardCapability
    side: int
    cohort: tuple[WispCohortMember, ...]
    signature: tuple


def _signature(units):
    return tuple(
        (u.uid, u.champion.id, u.star_level, u.team, u.is_summon) for u in units
    )


def _cohort(units):
    return tuple(
        WispCohortMember(u.uid, u.champion.id, u.star_level, u.team)
        for u in units
        if not u.is_summon
    )


def attach_wisp_context(player, deployed_units, *, allow_unknown=False):
    from engine.rival import RivalDeployment

    caps = compile_wisp_reward_capabilities(player.data)
    if not caps:
        return deployed_units
    if allow_unknown and not player.wisp_combat_state.history_known:
        return deployed_units
    validate_wisp_reward_combat_projection(player)
    pending = player.wisp_combat_state.pending
    if pending is None:
        return deployed_units
    units = list(deployed_units)
    sides = {u.team for u in units}
    _require(
        not sides - {0, 1} and len(sides) <= 1, "paid Wisp deployment side mismatch"
    )
    side = next(iter(sides), 0)
    context = WispCombatContext(
        player.player_id,
        pending,
        caps[pending.definition_id],
        side,
        _cohort(units),
        _signature(units),
    )
    return RivalDeployment(
        units,
        getattr(deployed_units, "rival_context", None),
        wisp_context=context,
        wisp_effect_context=getattr(deployed_units, "wisp_effect_context", None),
        wisp_ownership_context=getattr(deployed_units, "wisp_ownership_context", None),
    )


@dataclass(frozen=True)
class WispRewardFact:
    side: int
    definition_id: str
    pending: PendingWispEffect
    cohort: tuple[WispCohortMember, ...]
    eligible_uids: tuple[int, ...]
    observed_at: float | None
    reason: str


class WispRewardTracker:
    def __init__(self, simulator, incoming):
        from engine.rival import RivalDeployment

        self.sim, self.contexts, self._census = simulator, [], {}
        caps = compile_wisp_reward_capabilities(simulator.data)
        for side, units in enumerate(incoming):
            context = units.wisp_context if isinstance(units, RivalDeployment) else None
            if context is not None:
                _require(
                    isinstance(context, WispCombatContext)
                    and context.capability == caps.get(context.pending.definition_id)
                    and (not units or context.side == side)
                    and context.signature == _signature(units)
                    and context.cohort == _cohort(units),
                    "paid Wisp combat context stale or malformed",
                )
                validate_wisp_combat_state(
                    simulator.data, WispCombatState(True, context.pending)
                )
            self.contexts.append(context)

    def advance(self, previous, now):
        for side, context in enumerate(self.contexts):
            if (
                context is None
                or context.capability.wait_time is None
                or side in self._census
            ):
                continue
            if previous < context.capability.wait_time <= now:
                # Attempt is immutable before any subsequent same-tick damage/revival.
                self._census[side] = (
                    tuple(
                        m.uid for m in context.cohort if self.sim.by_uid[m.uid].alive
                    ),
                    now,
                )

    def finish(self):
        facts = []
        for side, context in enumerate(self.contexts):
            if context is None:
                continue
            if context.capability.wait_time is None:
                eligible = tuple(
                    m.uid for m in context.cohort if self.sim.by_uid[m.uid].alive
                )
                at, reason = self.sim.t, "final_survivors"
            elif side in self._census:
                eligible, at = self._census[side]
                reason = "timer_crossed"
            else:
                eligible, at, reason = (), None, "timer_unreached"
            facts.append(
                WispRewardFact(
                    side,
                    context.pending.definition_id,
                    context.pending,
                    context.cohort,
                    eligible,
                    at,
                    reason,
                )
            )
        return tuple(facts)


@dataclass(frozen=True)
class WispCombatIntent:
    owner_id: int
    round_id: tuple[int, int]
    kind: str
    pending: PendingWispEffect | None
    capability: WispRewardCapability | None
    cohort: tuple[WispCohortMember, ...]


def capture_wisp_reward_intent(player, round_id, kind):
    _require(
        kind in ("player_combat", "pve", "ghost"),
        "invalid actual paid Wisp combat kind",
    )
    validate_wisp_reward_combat_projection(player, round_id)
    pending = player.wisp_combat_state.pending
    caps = compile_wisp_reward_capabilities(player.data)
    return WispCombatIntent(
        player.player_id,
        _round(round_id),
        kind,
        pending,
        None if pending is None else caps[pending.definition_id],
        _cohort([player.board[h] for h in sorted(player.board)]),
    )


@dataclass(frozen=True)
class WispRewardReceipt:
    owner_id: int
    round_id: tuple[int, int]
    kind: str
    definition_id: str
    offer_token: str
    resource: str
    cohort_uids: tuple[int, ...]
    eligible_uids: tuple[int, ...]
    amount_per_champion: int
    requested: int
    completed: int
    grant_calls_requested: int
    grant_calls_completed: int
    gold_before: int
    gold_after: int
    rerolls_before: int
    rerolls_after: int
    level_before: int
    level_after: int
    xp_before: int
    xp_after: int
    reason: str


def _identity_integer(value, minimum=0):
    return type(value) is int and value >= minimum


def _validate_result_facts(data, result, round_id):
    """Validate every side before filtering; Python numeric aliases are not IDs."""
    from engine.combat import CombatParticipant
    from engine.unit import UnitInstance

    _require(
        _finite_number(result.duration) and result.duration >= 0,
        "paid Wisp result duration invalid",
    )
    _require(
        isinstance(result.participants, tuple)
        and all(
            isinstance(p, CombatParticipant)
            and _identity_integer(p.uid)
            and isinstance(p.champion_id, str)
            and bool(p.champion_id)
            and _identity_integer(p.star_level, 1)
            and type(p.team) is int
            and p.team in (0, 1)
            and type(p.is_summon) is bool
            for p in result.participants
        ),
        "paid Wisp participant fields invalid",
    )
    _require(
        len({p.uid for p in result.participants}) == len(result.participants),
        "paid Wisp duplicate participant identity",
    )
    _require(
        isinstance(result.survivors, tuple)
        and all(
            isinstance(u, UnitInstance)
            and _identity_integer(u.uid)
            and type(u.team) is int
            and u.team in (0, 1)
            for u in result.survivors
        ),
        "paid Wisp survivor identities invalid",
    )
    _require(
        len({u.uid for u in result.survivors}) == len(result.survivors),
        "paid Wisp duplicate survivor identity",
    )
    _require(
        isinstance(result.wisp_reward_facts, tuple), "paid Wisp facts must be immutable"
    )
    caps, validated = compile_wisp_reward_capabilities(data), {}
    for f in result.wisp_reward_facts:
        _require(
            isinstance(f, WispRewardFact) and type(f.side) is int and f.side in (0, 1),
            "paid Wisp result facts malformed",
        )
        _require(f.side not in validated, "paid Wisp result census duplicated")
        _require(
            isinstance(f.definition_id, str) and f.definition_id in caps,
            "paid Wisp fact definition unsupported",
        )
        validate_wisp_combat_state(
            data, WispCombatState(True, f.pending), round_id=round_id
        )
        _require(
            f.pending is not None and f.pending.definition_id == f.definition_id,
            "paid Wisp fact pending identity differs",
        )
        _require(
            isinstance(f.cohort, tuple)
            and all(
                isinstance(m, WispCohortMember)
                and _identity_integer(m.uid)
                and isinstance(m.champion_id, str)
                and m.champion_id in data.champions
                and _identity_integer(m.star_level, 1)
                and type(m.side) is int
                and m.side == f.side
                for m in f.cohort
            ),
            "paid Wisp cohort fields invalid",
        )
        expected_cohort = tuple(
            WispCohortMember(p.uid, p.champion_id, p.star_level, p.team)
            for p in result.participants
            if p.team == f.side and not p.is_summon
        )
        _require(f.cohort == expected_cohort, "paid Wisp result cohort differs")
        _require(
            isinstance(f.eligible_uids, tuple)
            and all(_identity_integer(uid) for uid in f.eligible_uids),
            "paid Wisp census UID fields invalid",
        )
        _require(
            len(set(f.eligible_uids)) == len(f.eligible_uids)
            and set(f.eligible_uids) <= {m.uid for m in f.cohort},
            "paid Wisp census has foreign/duplicate units",
        )
        cap = caps[f.definition_id]
        if cap.wait_time is None:
            expected = tuple(
                m.uid
                for m in f.cohort
                if any(u.uid == m.uid and u.team == f.side for u in result.survivors)
            )
            _require(
                f.reason == "final_survivors"
                and f.eligible_uids == expected
                and _finite_number(f.observed_at)
                and abs(f.observed_at - result.duration) <= 0.0001,
                "paid Wisp survivor census differs",
            )
        elif f.reason == "timer_unreached":
            _require(
                f.observed_at is None
                and not f.eligible_uids
                and result.duration < cap.wait_time,
                "paid Wisp false unreached timer",
            )
        else:
            _require(
                f.reason == "timer_crossed"
                and _finite_number(f.observed_at)
                and cap.wait_time <= f.observed_at <= result.duration + 0.0001,
                "paid Wisp timer census invalid",
            )
        validated[f.side] = f
    return validated


def _eligible_from_result(data, intent, result, side):
    _require(
        type(side) is int
        and side in (0, 1)
        and intent.kind in ("player_combat", "pve", "ghost"),
        "invalid paid Wisp actual side/kind",
    )
    _require(
        intent.capability
        == compile_wisp_reward_capabilities(data).get(intent.pending.definition_id),
        "paid Wisp intent capability differs",
    )
    validated = _validate_result_facts(data, result, intent.round_id)
    _require(side in validated, "paid Wisp result census absent")
    f = validated[side]
    _require(
        f.pending == intent.pending and f.cohort == intent.cohort,
        "paid Wisp result identity differs",
    )
    return f.eligible_uids


def publish_reward_receipt(receipt):
    """Actual consumed Match delivery attempts; observer return has no authority."""


def deliver_wisp_reward(player, intent, result, side):
    state = player.wisp_combat_state
    if intent.pending is None:
        return None
    validate_wisp_combat_state(player.data, state, round_id=intent.round_id)
    _require(
        state.history_known and state.pending == intent.pending,
        "paid Wisp owned facts changed before settlement",
    )
    eligible = _eligible_from_result(player.data, intent, result, side)
    cap = intent.capability
    requested = len(eligible) * cap.amount
    before = (player.gold, player.free_rerolls, player.level, player.xp)
    player.wisp_combat_state = WispCombatState(True, None)
    completed = calls_requested = calls_completed = 0
    reason = "owner_dead" if not player.alive else "delivered"
    try:
        if player.alive and requested:
            if cap.resource == "gold":
                player.gold += requested
                completed = requested
            elif cap.resource == "free_rerolls":
                player.free_rerolls += requested
                completed = requested
            else:
                calls_requested = 1
                player.grant_xp(requested)
                calls_completed = 1
                completed = requested
    except Exception:
        reason = "grant_exception_consumed"
        raise
    finally:
        receipt = WispRewardReceipt(
            intent.owner_id,
            intent.round_id,
            intent.kind,
            cap.definition_id,
            intent.pending.offer_token,
            cap.resource,
            tuple(m.uid for m in intent.cohort),
            eligible,
            cap.amount,
            requested,
            completed,
            calls_requested,
            calls_completed,
            before[0],
            player.gold,
            before[1],
            player.free_rerolls,
            before[2],
            player.level,
            before[3],
            player.xp,
            reason,
        )
        publish_reward_receipt(receipt)
    return receipt

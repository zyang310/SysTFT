"""Owned armory planning, with an explicit engine sampling/clock model.

Actual-Army Default0 delivery is source-bound to this caller. Native UI capacity
is separate from the documented headless full-holder action projection.
"""

import random
from dataclasses import dataclass, replace

from engine import native_armory as armory
from engine import native_item_grants as grants
from engine.native_artifacts import NativeArtifactSourceContext
from engine.native_context import current_owner_context
from engine.native_inventory import (
    capture_inventory_history,
    key_bench_claims,
    validate_owned_inventory,
)
from engine.player import IllegalAction


@dataclass(frozen=True)
class ArmoryPolicyDimensions:
    choices: int
    bag_slots: int
    holder_capacity: int | None
    ui_slots: int | None
    lucky_chest_choices: int = 0


def policy_dimensions(data, *, legacy_bag_slots=10):
    if type(legacy_bag_slots) is not int or legacy_bag_slots < 0:
        raise ValueError("legacy bag projection must be a nonnegative integer")
    if data.native_artifacts is None:
        return ArmoryPolicyDimensions(0, legacy_bag_slots, None, None)
    rules = data.native_armories
    if type(rules) is not armory.NativeArmoryRules:
        raise ValueError("native armory complete source rules unavailable")
    if (
        rules.source_contract_fingerprint
        != data.native_artifacts.source_contract_fingerprint
    ):
        raise ValueError("native armory/catalog source differs")
    if any(
        identity not in data.items or data.items[identity].native_artifact != profile
        for identity, profile in data.native_artifacts.profiles.items()
    ):
        raise ValueError("native artifact policy requires fully bound ItemDefs")
    policies = rules.raw["inventory_item_policies"]
    capacity = rules.native_defaults["item_holder_capacity"]
    maximum_stack = max(row["stack_limit"] for row in policies.values())
    return ArmoryPolicyDimensions(
        rules.armories["DA_ArmoryArtifacts"]["pick_count"],
        capacity * maximum_stack,
        capacity,
        rules.native_defaults["item_ui_capacity"],
        max((row["Count"] for row in (data.native_lucky_chests or {}).get("Chests", {}).values()), default=0),
    )


def _guard(player):
    if any(
        getattr(player, name, None) is not None
        for name in (
            "_native_armory_inflight",
            "_native_inventory_inflight",
            "_native_artifact_inflight",
        )
    ):
        raise IllegalAction("native armory operation is already in flight")


def _state(player, *, inventory=True):
    _guard(player)
    if player.data.native_artifacts is None or player.data.native_armories is None:
        raise IllegalAction("native artifact armory source is absent")
    state = player.native_armory_state
    if type(state) is not armory.NativeArmoryState or not state.known:
        raise IllegalAction("native armory owned history is unknown")
    try:
        capture_inventory_history(player)
        if inventory and not validate_owned_inventory(player).known:
            raise ValueError("native physical inventory history is unknown")
    except ValueError as error:
        raise IllegalAction(str(error)) from error
    return state, player.data.native_armories


def _planning_context(player, *, opening=False):
    context = current_owner_context(player)
    if player.data.native_ornn is None:
        raise IllegalAction("native armory planning phase source is unavailable")
    phase = player.data.native_ornn.forge_program["planning_phase"]
    if (
        type(context) is not NativeArtifactSourceContext
        or context.army_uid != player.player_id
        or context.phase != phase
        or context.phase_epoch is None
        or (opening and (context.stage is None or context.round_in_stage is None))
    ):
        raise IllegalAction("native armory actual planning context is unavailable")
    return context


def has_native_artifact_offer(player):
    if player.data.native_artifacts is None:
        return False
    state = player.native_armory_state
    return (
        type(state) is armory.NativeArmoryState
        and state.known
        and state.active_offer is not None
    )


@dataclass(frozen=True)
class OpenArmoryPlan:
    state: armory.NativeArmoryState
    key_uid: int
    offer_uid: str
    context: NativeArtifactSourceContext


def prepare_open_native_armory_key(player, key_uid):
    state, rules = _state(player)
    context = _planning_context(player, opening=True)
    try:
        armory._integer(key_uid, "key UID")
        key = state.keys.get(key_uid)
        claims = key_bench_claims(player)
        if (
            key is None
            or key.location != "bench"
            or claims is None
            or claims.get(key.slot) is not key
        ):
            raise ValueError("native armory key is not the actual owned bench actor")
        if (
            state.sampling_rng_state is None
            or state.current_progression is None
            or state.planning_progression is None
        ):
            raise ValueError("native armory sampling/progression history is unknown")
        armory.eligible_artifacts(
            rules,
            player.data.native_artifacts,
            stage=context.stage,
            round_in_stage=context.round_in_stage,
        )
        offer_uid = f"native-armory-offer:{player.player_id}:{key_uid}"
        armory._receipt(state, offer_uid)
    except ValueError as error:
        raise IllegalAction(str(error)) from error
    return OpenArmoryPlan(state, key_uid, offer_uid, context)


def can_open_native_armory_key(player, key_uid):
    try:
        prepare_open_native_armory_key(player, key_uid)
    except IllegalAction:
        return False
    return True


def open_native_armory_key(player, key_uid):
    plan = prepare_open_native_armory_key(player, key_uid)
    rng = random.Random(0)
    rng.setstate(plan.state.sampling_rng_state)
    token = object()
    player._native_armory_inflight = token
    try:
        if player.native_armory_state is not plan.state:
            raise IllegalAction("native armory key plan became stale")
        state = armory.open_key_armory(
            plan.state,
            player.data.native_armories,
            player.data.native_artifacts,
            key_uid=plan.key_uid,
            owner_army_uid=player.player_id,
            offer_uid=plan.offer_uid,
            phase_epoch=plan.context.phase_epoch,
            stage=plan.context.stage,
            round_in_stage=plan.context.round_in_stage,
            current_progression=plan.state.current_progression,
            planning_progression=plan.state.planning_progression,
            rng=rng,
        )
        state = replace(state, sampling_rng_state=rng.getstate())
        player.native_armory_state = state
        return (
            state.active_offer
            if state.active_offer.offer_uid == plan.offer_uid
            else state.queued_offers[-1]
        )
    finally:
        if getattr(player, "_native_armory_inflight", None) is token:
            player._native_armory_inflight = None


def _delivery_policy(rules):
    policy = rules.grant_policies["selected_item"]
    # This exact actual-Army caller is proven. Other Default0 recipients are not inferred.
    if policy["destination"] != 0 or policy["fallback"] != 0 or policy["slot"] != -1:
        raise IllegalAction("native armory selected item route is unsupported")
    return policy


def prepare_choose_native_artifact(player, index, *, timeout=False):
    state, rules = _state(player)
    if type(timeout) is not bool:
        raise IllegalAction("native armory timeout authority flag must be boolean")
    if not timeout:
        _planning_context(player)
    offer = state.active_offer
    if offer is None:
        raise IllegalAction("native artifact offer is absent")
    if timeout and (
        offer.expires_at is None or state.planning_clock < offer.expires_at
    ):
        raise IllegalAction("native armory timeout has no actual due deadline")
    try:
        operation = f"native-armory-choice:{offer.offer_uid}"
        plan = armory.plan_armory_selection(
            state,
            owner_army_uid=player.player_id,
            offer_uid=offer.offer_uid,
            phase_epoch=offer.phase_epoch,
            choice_index=index,
            operation_uid=operation,
        )
        policy = _delivery_policy(rules)
        # The pure rules verify free native selection/promotion before a reservation or UID.
        armory.apply_armory_selection(state, rules, plan, grant_item=lambda *_: False)
        for ordinal in range(policy["copies"]):
            grants.preflight_grant_to_bag(
                player,
                plan.item_id,
                grant_receipt_uid=armory.selection_delivery_receipt(operation, ordinal),
                destroy_on_failure=policy["destroy_on_failed_equip"],
            )
    except ValueError as error:
        raise IllegalAction(str(error)) from error
    return plan


def can_choose_native_artifact(player, index):
    try:
        prepare_choose_native_artifact(player, index)
    except IllegalAction:
        return False
    return True


def _observed_grant_ids(player, record):
    ledger = player.native_artifact_ledger
    receipts = {
        armory.selection_delivery_receipt(record.operation_uid, i): i
        for i in range(record.requested_copies)
    }
    if ledger is None:
        return ()
    actual = {
        instance.grant_receipt_uid: instance.instance_uid
        for instance in ledger.instances.values()
        if instance.owner_army_uid == player.player_id
        and instance.item_id == record.item_id
        and instance.grant_receipt_uid in receipts
    }
    return tuple(
        actual[receipt] for receipt in sorted(actual, key=receipts.__getitem__)
    )


def _record_outcome(player, record):
    state = player.native_armory_state
    if (
        type(state) is not armory.NativeArmoryState
        or state.owner_army_uid != player.player_id
    ):
        raise ValueError("native armory receipt publication lost owned state")
    records = tuple(
        record if current.operation_uid == record.operation_uid else current
        for current in state.selection_outcomes
    )
    if not any(
        current.operation_uid == record.operation_uid
        for current in state.selection_outcomes
    ):
        records = (*records, record)
    player.native_armory_state = replace(state, selection_outcomes=records)


def commit_native_artifact_choice(player, plan):
    _guard(player)
    if (
        type(plan) is not armory.ArmorySelectionPlan
        or player.native_armory_state is not plan.original_state
    ):
        raise IllegalAction("native artifact selection plan is stale")
    offer = plan.original_state.active_offer
    due = (
        offer is not None
        and offer.expires_at is not None
        and plan.original_state.planning_clock >= offer.expires_at
    )
    verified = prepare_choose_native_artifact(player, plan.choice_index, timeout=due)
    if (
        verified.offer is not plan.offer
        or verified.item_id != plan.item_id
        or verified.operation_uid != plan.operation_uid
    ):
        raise IllegalAction("native artifact selection plan is forged")
    rules = player.data.native_armories
    policy = _delivery_policy(rules)
    reserved = armory.apply_armory_selection(
        plan.original_state, rules, plan, grant_item=lambda *_: False
    ).state
    record = armory.NativeArmorySelectionOutcome(
        plan.operation_uid,
        player.player_id,
        plan.offer.offer_uid,
        plan.item_id,
        "unknown",
        policy["copies"],
    )
    reserved = replace(
        reserved, selection_outcomes=(*reserved.selection_outcomes, record)
    )
    token = object()
    player._native_armory_inflight = token
    player.native_armory_state = reserved
    succeeded = 0
    try:
        for ordinal in range(policy["copies"]):
            outcome = grants.grant_to_bag(
                player,
                plan.item_id,
                grant_receipt_uid=armory.selection_delivery_receipt(
                    plan.operation_uid, ordinal
                ),
                destroy_on_failure=policy["destroy_on_failed_equip"],
            )
            if (
                type(outcome) is not grants.PhysicalArtifactGrantOutcome
                or outcome.instance_uid is None
            ):
                raise ValueError(
                    "native armory delivery returned an unknown physical outcome"
                )
            succeeded += int(outcome.success)
        record = replace(
            record,
            status="fulfilled" if succeeded == record.requested_copies else "failed",
            fulfilled_copies=succeeded,
            instance_uids=_observed_grant_ids(player, record),
        )
        _record_outcome(player, record)
        return armory.ArmorySelectionResult(
            player.native_armory_state, plan.item_id, record.status == "fulfilled"
        )
    except Exception:
        _record_outcome(
            player,
            replace(
                record,
                status="unknown",
                fulfilled_copies=succeeded,
                instance_uids=_observed_grant_ids(player, record),
            ),
        )
        raise
    finally:
        if getattr(player, "_native_armory_inflight", None) is token:
            player._native_armory_inflight = None


def choose_native_artifact(player, index):
    return commit_native_artifact_choice(
        player, prepare_choose_native_artifact(player, index)
    )


def enter_progression(player, *, current_progression, planning_progression):
    state, _ = _state(player, inventory=False)
    try:
        armory._integer(current_progression, "current progression")
        armory._integer(planning_progression, "planning progression")
    except ValueError as error:
        raise IllegalAction(str(error)) from error
    player.native_armory_state = replace(
        state,
        current_progression=current_progression,
        planning_progression=planning_progression,
    )
    return player.native_armory_state


def advance_clock(player, *, now):
    state, _ = _state(player)
    try:
        advanced = armory.advance_armory_clock(
            state, owner_army_uid=player.player_id, now=now
        )
    except ValueError as error:
        raise IllegalAction(str(error)) from error
    player.native_armory_state = advanced
    context = player.native_artifact_planning_context
    if context is not None and context.world_time is not None:
        player.native_artifact_planning_context = replace(
            context, world_time=advanced.planning_clock
        )
    results = []
    while True:
        state = player.native_armory_state
        due = armory.plan_armory_timeout(
            state,
            owner_army_uid=player.player_id,
            operation_uid=f"native-armory-choice:{state.active_offer.offer_uid}"
            if state.active_offer
            else "no-active-native-offer",
        )
        if due is None:
            break
        plan = prepare_choose_native_artifact(player, due.choice_index, timeout=True)
        results.append(commit_native_artifact_choice(player, plan))
    return tuple(results)


def key_at_bench_slot(player, index):
    if player.data.native_artifacts is None:
        return None
    claims = key_bench_claims(player)
    return None if claims is None else claims.get(index)


def policy_facts(player):
    dimensions = policy_dimensions(player.data)
    if not dimensions.choices:
        return ()
    _guard(player)
    capture_inventory_history(player)
    state = player.native_armory_state
    keys = [0] * player.data.config.bench_size
    choices = [None] * dimensions.choices
    if state is None:
        return (0, 0, 0, 0, 0, 0, 0, 0, *keys, *choices)
    claims = key_bench_claims(player)
    if claims is not None:
        for slot in claims:
            keys[slot] = 1
    offer = state.active_offer if state.known else None
    if offer is not None:
        choices[: len(offer.choices)] = offer.choices
    timed = offer is not None and offer.expires_at is not None
    return (
        int(state.known),
        int(state.sampling_rng_state is not None),
        int(
            state.current_progression is not None
            and state.planning_progression is not None
        ),
        int(state.selection_history_known),
        int(offer is not None),
        int(timed),
        max(0, offer.expires_at - state.planning_clock) if timed else 0,
        len(state.queued_offers),
        *keys,
        *choices,
    )


def required_choice_mask(player, space, mask):
    """Budget tail only; no policy automatically chooses a timerless offer."""
    if not player.has_native_artifact_offer:
        return list(mask)
    if not space.native_artifact_choices:
        raise ValueError("native artifact offer has no source-sized choice actions")
    result = [False] * space.n
    for index in range(space.native_artifact_choices):
        slot = space.native_artifact_offset + index
        result[slot] = bool(mask[slot])
    return result

"""Owned CharacterData keys and artifact armories, independent of item bags.

All transitions are immutable. Root adapters project bench claims and deliver
the selected real item; a valid free native selection consumes on grant False.
Doc99 entry161.70. Seeded sampling/tie order are declared simulator models.
"""

from __future__ import annotations

import random
from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType

from engine.native_artifacts import (
    NativeArtifactCatalog,
    _fingerprint,
    _integer,
    _keys,
    _number,
    _text,
    freeze_json,
)


@dataclass(frozen=True)
class NativeArmoryRules:
    raw: Mapping

    def __post_init__(self):
        raw = self.raw
        _keys(
            raw,
            (
                "schema_version",
                "source_contract_fingerprint",
                "armories",
                "character_keys",
                "grant_policies",
                "native_defaults",
                "inventory_item_policies",
                *(["currency_loot_routes"] if "currency_loot_routes" in raw else []),
            ),
            "armory rules",
        )
        if type(raw["schema_version"]) is not int or raw["schema_version"] != 1:
            raise ValueError("native armory schema differs")
        _fingerprint(raw["source_contract_fingerprint"])
        from engine.native_inventory import parse_item_holder_policies

        parse_item_holder_policies(raw["inventory_item_policies"])
        _keys(raw["armories"], ("DA_ArmoryArtifacts",), "armories")
        armory = raw["armories"]["DA_ArmoryArtifacts"]
        _keys(
            armory,
            (
                "native_package",
                "source_exports",
                "source_pool",
                "pick_count",
                "strategy",
                "cost",
                "late_round",
                "late_exclusions",
                "configured_timeout",
                "timerless_progression",
                "timeout_order",
                "consume_valid_on_failed_grant",
            ),
            "armory",
        )
        _text(armory["native_package"], "armory native package")
        if (
            not isinstance(armory["source_exports"], (list, tuple))
            or not armory["source_exports"]
        ):
            raise ValueError("native armory source exports missing")
        if (
            not isinstance(armory["source_pool"], (list, tuple))
            or not armory["source_pool"]
        ):
            raise ValueError("native armory source pool missing")
        ids = []
        for row in armory["source_pool"]:
            _keys(row, ("item_id", "weight", "raw_row", "weight_object"), "pool row")
            ids.append(_text(row["item_id"], "pool item_id"))
            if _number(row["weight"], "pool weight", minimum=0) == 0:
                raise ValueError("native armory pool weight must be positive")
            if not isinstance(row["raw_row"], Mapping) or not isinstance(
                row["weight_object"], Mapping
            ):
                raise ValueError("native armory pool witnesses missing")
        if len(ids) != len(set(ids)):
            raise ValueError("native armory duplicate pool data")
        count = _integer(armory["pick_count"], "pick_count", minimum=1)
        if (
            count > len(ids)
            or armory["strategy"] != "Unique"
            or armory["timeout_order"] != "descending"
        ):
            raise ValueError("native armory selection policy differs")
        if (
            type(armory["consume_valid_on_failed_grant"]) is not bool
            or not armory["consume_valid_on_failed_grant"]
        ):
            raise ValueError("native armory failure consumption policy differs")
        _number(armory["cost"], "cost", minimum=0)
        _number(armory["configured_timeout"], "configured_timeout", minimum=0)
        _integer(armory["timerless_progression"], "timerless_progression")
        if (
            not isinstance(armory["late_round"], (list, tuple))
            or len(armory["late_round"]) != 2
        ):
            raise ValueError("native armory late round differs")
        for value in armory["late_round"]:
            _integer(value, "late_round", minimum=1)
        exclusions = armory["late_exclusions"]
        if (
            not isinstance(exclusions, (list, tuple))
            or len(set(exclusions)) != len(exclusions)
            or not set(exclusions) <= set(ids)
        ):
            raise ValueError("native armory late exclusions differ")
        _keys(raw["character_keys"], ("DA_AnvilArtifact",), "character keys")
        key = raw["character_keys"]["DA_AnvilArtifact"]
        _keys(
            key,
            (
                "native_package",
                "source_exports",
                "armory_id",
                "bench_only",
                "permanent_lifetime",
            ),
            "character key",
        )
        if (
            key["armory_id"] != "DA_ArmoryArtifacts"
            or type(key["bench_only"]) is not bool
            or not key["bench_only"]
        ):
            raise ValueError("native armory key participation differs")
        _integer(key["permanent_lifetime"], "permanent_lifetime")
        if (
            not isinstance(key["source_exports"], (list, tuple))
            or not key["source_exports"]
        ):
            raise ValueError("native armory key source missing")
        _keys(
            raw["grant_policies"],
            ("forge", "orb_pickup", "selected_item"),
            "grant policies",
        )
        policy_fields = {
            "forge": ("destination", "fallback", "slot", "copies", "gold_orb_data"),
            "orb_pickup": ("destination", "fallback", "slot", "copies", "lifetime"),
            "selected_item": (
                "destination",
                "fallback",
                "slot",
                "copies",
                "destroy_on_failed_equip",
            ),
        }
        for policy_name, policy in raw["grant_policies"].items():
            if not isinstance(policy, Mapping) or not policy:
                raise ValueError("native armory grant policy missing")
            _keys(policy, policy_fields[policy_name], "grant policy")
            for name in ("destination", "fallback"):
                _integer(policy[name], name)
            _integer(policy["copies"], "copies", minimum=1)
            _integer(policy["slot"], "slot", minimum=-1)
            if policy_name == "forge" and policy["gold_orb_data"] is not None:
                raise ValueError("native armory forge gold orb data differs")
            if policy_name == "orb_pickup":
                _integer(policy["lifetime"], "lifetime")
            if policy_name == "selected_item" and (
                type(policy["destroy_on_failed_equip"]) is not bool
                or not policy["destroy_on_failed_equip"]
            ):
                raise ValueError("native armory failed equip policy differs")
        _keys(
            raw["native_defaults"],
            (
                "character_bench_capacity",
                "item_holder_capacity",
                "item_ui_capacity",
                "item_slots_taken",
                "item_stack_limit",
                *(
                    ["loot_collection_timing"]
                    if "loot_collection_timing" in raw["native_defaults"]
                    else []
                ),
            ),
            "native defaults",
        )
        for name, value in raw["native_defaults"].items():
            if name == "loot_collection_timing":
                if not isinstance(value, Mapping) or not value:
                    raise ValueError("native loot collection timing enum missing")
                for key, member in value.items():
                    _text(key, "collection timing name")
                    _integer(member, "collection timing value")
            else:
                _integer(value, name, minimum=1)
        if "currency_loot_routes" in raw:
            routes = raw["currency_loot_routes"]
            if not isinstance(routes, Mapping) or not routes:
                raise ValueError("native currency loot route map missing")
            for attribute, reference in routes.items():
                _text(attribute, "currency attribute")
                _text(reference, "currency loot reference")
                if (
                    not reference.startswith("/")
                    or "." not in reference.rsplit("/", 1)[-1]
                ):
                    raise ValueError(
                        "native currency route must be a full object reference"
                    )
        object.__setattr__(self, "raw", freeze_json(raw))

    @property
    def source_contract_fingerprint(self):
        return self.raw["source_contract_fingerprint"]

    @property
    def armories(self):
        return self.raw["armories"]

    @property
    def character_keys(self):
        return self.raw["character_keys"]

    @property
    def grant_policies(self):
        return self.raw["grant_policies"]

    @property
    def native_defaults(self):
        return self.raw["native_defaults"]


def parse_armory_rules(raw):
    return NativeArmoryRules(raw)


def normalize_sampling_rng_state(value, *, serialized=False):
    """Strict engine Python-MT protocol; this is not native-client RNG fidelity."""
    if value is None:
        return None
    container = list if serialized else tuple
    if type(value) is not container or len(value) != 3:
        raise ValueError("native armory sampling RNG state shape differs")
    version, words, gaussian = value
    if type(version) is not int or version != 3:
        raise ValueError("native armory sampling RNG protocol differs")
    if type(words) is not container or len(words) != 625:
        raise ValueError("native armory sampling RNG word state differs")
    if any(type(word) is not int or not 0 <= word < 2**32 for word in words[:-1]):
        raise ValueError("native armory sampling RNG words differ")
    if type(words[-1]) is not int or not 0 <= words[-1] <= 624:
        raise ValueError("native armory sampling RNG index differs")
    if gaussian is not None:
        if type(gaussian) is not float:
            raise ValueError("native armory sampling RNG Gaussian cache differs")
        _number(gaussian, "sampling Gaussian cache")
    result = version, tuple(words), gaussian
    probe = random.Random(0)
    try:
        probe.setstate(result)
    except (ValueError, TypeError, OverflowError) as error:
        raise ValueError("native armory sampling RNG state is invalid") from error
    return result


def fresh_sampling_rng_state(seed):
    """Only an actual fresh Match may install this independently seeded channel."""
    _integer(seed, "sampling seed")
    return normalize_sampling_rng_state(random.Random(seed).getstate())


@dataclass(frozen=True)
class OwnedArmoryKeyOrb:
    key_uid: int
    owner_army_uid: int
    source_uid: int
    grant_receipt_uid: str

    def __post_init__(self):
        for name in ("key_uid", "owner_army_uid", "source_uid"):
            _integer(getattr(self, name), name)
        _text(self.grant_receipt_uid, "grant_receipt_uid")


@dataclass(frozen=True)
class OwnedArmoryKeyActor:
    key_uid: int
    owner_army_uid: int
    source_uid: int
    grant_receipt_uid: str
    key_data_id: str
    location: str
    slot: int | None
    lifetime: int

    def __post_init__(self):
        OwnedArmoryKeyOrb(
            self.key_uid, self.owner_army_uid, self.source_uid, self.grant_receipt_uid
        )
        if self.key_data_id != "DA_AnvilArtifact" or self.location not in (
            "bench",
            "offgrid",
        ):
            raise ValueError("native armory key data/location differs")
        if self.location == "bench":
            _integer(self.slot, "slot")
        elif self.slot is not None:
            raise ValueError("native armory offgrid key has bench slot")
        _integer(self.lifetime, "lifetime")


@dataclass(frozen=True)
class OwnedArmoryOffer:
    offer_uid: str
    owner_army_uid: int
    key_uid: int
    phase_epoch: int
    choices: tuple[str, ...]
    expires_at: float | None

    def __post_init__(self):
        _text(self.offer_uid, "offer_uid")
        for name in ("owner_army_uid", "key_uid", "phase_epoch"):
            _integer(getattr(self, name), name)
        if (
            type(self.choices) is not tuple
            or not self.choices
            or len(self.choices) != len(set(self.choices))
            or any(type(x) is not str for x in self.choices)
        ):
            raise ValueError("native armory choices differ")
        if self.expires_at is not None:
            _number(self.expires_at, "expires_at", minimum=0)


@dataclass(frozen=True)
class NativeArmorySelectionOutcome:
    operation_uid: str
    owner_army_uid: int
    offer_uid: str
    item_id: str
    status: str
    requested_copies: int
    fulfilled_copies: int = 0
    instance_uids: tuple[int, ...] = ()

    def __post_init__(self):
        for name in ("operation_uid", "offer_uid", "item_id"):
            _text(getattr(self, name), name)
        _integer(self.owner_army_uid, "owner_army_uid")
        if self.operation_uid == self.offer_uid:
            raise ValueError("native armory selection/open receipt aliases")
        _integer(self.requested_copies, "requested_copies", minimum=1)
        _integer(self.fulfilled_copies, "fulfilled_copies")
        if self.status not in ("fulfilled", "failed", "unknown"):
            raise ValueError("native armory selection outcome status differs")
        if type(self.instance_uids) is not tuple:
            raise ValueError("native armory selection outcome UID sequence differs")
        for uid in self.instance_uids:
            _integer(uid, "selection physical UID")
        if (
            len(set(self.instance_uids)) != len(self.instance_uids)
            or not self.fulfilled_copies
            <= len(self.instance_uids)
            <= self.requested_copies
        ):
            raise ValueError("native armory selection outcome counts differ")
        if (
            self.status == "fulfilled"
            and self.fulfilled_copies != self.requested_copies
        ):
            raise ValueError("native armory selection fulfillment is incomplete")
        if self.status == "failed" and (
            len(self.instance_uids) != self.requested_copies
            or self.fulfilled_copies == self.requested_copies
        ):
            raise ValueError("native armory selection failure is contradictory")


def selection_delivery_receipt(operation_uid, ordinal):
    _text(operation_uid, "selection operation")
    _integer(ordinal, "selection copy ordinal")
    return f"native-armory-delivery:{operation_uid}:{ordinal}"


@dataclass(frozen=True)
class NativeArmoryState:
    owner_army_uid: int
    known: bool = True
    planning_clock: float = 0.0
    orbs: Mapping[int, OwnedArmoryKeyOrb] | None = None
    keys: Mapping[int, OwnedArmoryKeyActor] | None = None
    active_offer: OwnedArmoryOffer | None = None
    queued_offers: tuple[OwnedArmoryOffer, ...] = ()
    receipts: frozenset[str] = frozenset()
    used_key_uids: frozenset[int] = frozenset()
    sampling_rng_state: tuple | None = None
    current_progression: int | None = None
    planning_progression: int | None = None
    selection_history_known: bool = True
    selection_outcomes: tuple[NativeArmorySelectionOutcome, ...] = ()

    def __post_init__(self):
        _integer(self.owner_army_uid, "owner_army_uid")
        if type(self.known) is not bool:
            raise ValueError("native armory knownness differs")
        _number(self.planning_clock, "planning_clock", minimum=0)
        normalize_sampling_rng_state(self.sampling_rng_state)
        for name in ("current_progression", "planning_progression"):
            value = getattr(self, name)
            if value is not None:
                _integer(value, name)
        for name, cls in (("orbs", OwnedArmoryKeyOrb), ("keys", OwnedArmoryKeyActor)):
            values = getattr(self, name)
            values = {} if values is None else values
            if not isinstance(values, Mapping) or any(
                type(k) is not int
                or not isinstance(v, cls)
                or k != v.key_uid
                or v.owner_army_uid != self.owner_army_uid
                for k, v in values.items()
            ):
                raise ValueError("native armory owned key map differs")
            object.__setattr__(self, name, MappingProxyType(dict(values)))
        if set(self.orbs) & set(self.keys):
            raise ValueError("native armory key is both orb and actor")
        if type(self.queued_offers) is not tuple:
            raise ValueError("native armory offer queue must be tuple")
        offers = (
            () if self.active_offer is None else (self.active_offer,)
        ) + self.queued_offers
        if any(
            not isinstance(x, OwnedArmoryOffer)
            or x.owner_army_uid != self.owner_army_uid
            for x in offers
        ):
            raise ValueError("native armory foreign offer")
        if len({x.offer_uid for x in offers}) != len(offers) or len(
            {x.key_uid for x in offers}
        ) != len(offers):
            raise ValueError("native armory duplicate offer/key")
        if any(x.key_uid in self.keys or x.key_uid in self.orbs for x in offers):
            raise ValueError("native armory consumed key still exists")
        if not isinstance(self.receipts, frozenset) or any(
            type(x) is not str or not x for x in self.receipts
        ):
            raise ValueError("native armory receipt set differs")
        if not isinstance(self.used_key_uids, frozenset) or any(
            type(x) is not int or x < 0 for x in self.used_key_uids
        ):
            raise ValueError("native armory key tombstones differ")
        if (
            not (set(self.orbs) | set(self.keys) | {x.key_uid for x in offers})
            <= self.used_key_uids
        ):
            raise ValueError("native armory key identity lacks mint receipt")
        if (
            type(self.selection_history_known) is not bool
            or type(self.selection_outcomes) is not tuple
        ):
            raise ValueError("native armory selection history shape differs")
        if any(
            type(record) is not NativeArmorySelectionOutcome
            or record.owner_army_uid != self.owner_army_uid
            or record.operation_uid not in self.receipts
            or record.offer_uid not in self.receipts
            for record in self.selection_outcomes
        ):
            raise ValueError(
                "native armory selection outcome ownership/receipt differs"
            )
        if len({record.operation_uid for record in self.selection_outcomes}) != len(
            self.selection_outcomes
        ):
            raise ValueError("native armory selection outcome replay")
        if len({record.offer_uid for record in self.selection_outcomes}) != len(
            self.selection_outcomes
        ):
            raise ValueError("native armory selection offer consumed twice")
        physical = [
            uid for record in self.selection_outcomes for uid in record.instance_uids
        ]
        if len(physical) != len(set(physical)):
            raise ValueError("native armory repeated selection physical UID")
        slots = [x.slot for x in self.keys.values() if x.location == "bench"]
        if len(slots) != len(set(slots)):
            raise ValueError("native armory duplicate key bench claim")


def _authority(state, owner_army_uid):
    if not isinstance(state, NativeArmoryState) or not state.known:
        raise ValueError("native armory ownership unknown")
    if type(owner_army_uid) is not int or owner_army_uid != state.owner_army_uid:
        raise ValueError("native armory foreign owner")


def _receipt(state, uid):
    _text(uid, "operation_uid")
    if uid in state.receipts:
        raise ValueError("native armory repeated receipt")


def mint_key_orb(state, *, key_uid, owner_army_uid, source_uid, grant_receipt_uid):
    _authority(state, owner_army_uid)
    _receipt(state, grant_receipt_uid)
    if key_uid in state.used_key_uids:
        raise ValueError("native armory repeated key identity")
    orb = OwnedArmoryKeyOrb(key_uid, owner_army_uid, source_uid, grant_receipt_uid)
    return replace(
        state,
        orbs={**state.orbs, key_uid: orb},
        receipts=state.receipts | {grant_receipt_uid},
        used_key_uids=state.used_key_uids | {key_uid},
    )


def _free_slots(state, rules, occupied_bench_slots):
    if not isinstance(occupied_bench_slots, (set, frozenset, tuple, list)):
        raise ValueError("native armory bench occupancy unknown")
    cap = rules.native_defaults["character_bench_capacity"]
    if any(type(x) is not int or x < 0 or x >= cap for x in occupied_bench_slots):
        raise ValueError("native armory bench occupancy invalid")
    blocked = set(occupied_bench_slots) | {
        x.slot for x in state.keys.values() if x.location == "bench"
    }
    return tuple(x for x in range(cap) if x not in blocked)


def collect_key_orb(
    state, rules, *, key_uid, owner_army_uid, occupied_bench_slots, operation_uid
):
    _authority(state, owner_army_uid)
    _receipt(state, operation_uid)
    if key_uid not in state.orbs:
        raise ValueError("native armory original orb missing")
    free = _free_slots(state, rules, occupied_bench_slots)
    orb = state.orbs[key_uid]
    key = OwnedArmoryKeyActor(
        key_uid,
        owner_army_uid,
        orb.source_uid,
        orb.grant_receipt_uid,
        "DA_AnvilArtifact",
        "bench" if free else "offgrid",
        free[0] if free else None,
        rules.grant_policies["orb_pickup"]["lifetime"],
    )
    return replace(
        state,
        orbs={k: v for k, v in state.orbs.items() if k != key_uid},
        keys={**state.keys, key_uid: key},
        receipts=state.receipts | {operation_uid},
    )


def reenter_offgrid_keys(state, rules, *, owner_army_uid, occupied_bench_slots):
    """Explicit model: key UID order and first-free real bench indices."""
    _authority(state, owner_army_uid)
    free = list(_free_slots(state, rules, occupied_bench_slots))
    keys = dict(state.keys)
    for uid in sorted(keys):
        if keys[uid].location == "offgrid" and free:
            keys[uid] = replace(keys[uid], location="bench", slot=free.pop(0))
    return replace(state, keys=keys)


def eligible_artifacts(rules, catalog, *, stage, round_in_stage):
    _integer(stage, "source stage", minimum=1)
    _integer(round_in_stage, "source round", minimum=1)
    armory = rules.armories["DA_ArmoryArtifacts"]
    if (
        not isinstance(catalog, NativeArtifactCatalog)
        or catalog.source_contract_fingerprint != rules.source_contract_fingerprint
    ):
        raise ValueError("native armory catalog source differs")
    if set(x["item_id"] for x in armory["source_pool"]) != set(catalog.profiles):
        raise ValueError("native armory actual source pool differs")
    excluded = (
        set(armory["late_exclusions"])
        if (stage, round_in_stage) >= tuple(armory["late_round"])
        else set()
    )
    return tuple(x for x in armory["source_pool"] if x["item_id"] not in excluded)


def open_key_armory(
    state,
    rules,
    catalog,
    *,
    key_uid,
    owner_army_uid,
    offer_uid,
    phase_epoch,
    stage,
    round_in_stage,
    current_progression,
    planning_progression,
    rng,
):
    _authority(state, owner_army_uid)
    _receipt(state, offer_uid)
    key = state.keys.get(key_uid)
    if key is None or key.location != "bench":
        raise ValueError("native armory key is not a real bench actor")
    _integer(phase_epoch, "phase_epoch")
    _integer(current_progression, "current_progression")
    _integer(planning_progression, "planning_progression")
    armory = rules.armories["DA_ArmoryArtifacts"]
    pool = list(
        eligible_artifacts(rules, catalog, stage=stage, round_in_stage=round_in_stage)
    )
    choices = []
    for _ in range(armory["pick_count"]):
        total = sum(x["weight"] for x in pool)
        draw = _number(rng.random(), "armory random draw", minimum=0)
        if draw >= 1:
            raise ValueError("native armory RNG draw outside [0,1)")
        needle = draw * total
        index = len(pool) - 1
        for j, row in enumerate(pool):
            needle -= row["weight"]
            if needle < 0:
                index = j
                break
        choices.append(pool.pop(index)["item_id"])
    timerless = armory["timerless_progression"] in (
        current_progression,
        planning_progression,
    )
    offer = OwnedArmoryOffer(
        offer_uid,
        owner_army_uid,
        key_uid,
        phase_epoch,
        tuple(choices),
        None if timerless else state.planning_clock + armory["configured_timeout"],
    )
    return replace(
        state,
        keys={k: v for k, v in state.keys.items() if k != key_uid},
        active_offer=offer if state.active_offer is None else state.active_offer,
        queued_offers=state.queued_offers
        + (() if state.active_offer is None else (offer,)),
        receipts=state.receipts | {offer_uid},
    )


@dataclass(frozen=True)
class ArmorySelectionPlan:
    original_state: NativeArmoryState
    offer: OwnedArmoryOffer
    choice_index: int
    item_id: str
    operation_uid: str


@dataclass(frozen=True)
class ArmorySelectionResult:
    state: NativeArmoryState
    item_id: str
    grant_succeeded: bool


def plan_armory_selection(
    state, *, owner_army_uid, offer_uid, phase_epoch, choice_index, operation_uid
):
    _authority(state, owner_army_uid)
    _receipt(state, operation_uid)
    _integer(phase_epoch, "phase_epoch")
    offer = state.active_offer
    if (
        offer is None
        or offer.offer_uid != offer_uid
        or offer.phase_epoch != phase_epoch
    ):
        raise ValueError("native armory stale/foreign active offer")
    _integer(choice_index, "choice_index")
    if choice_index >= len(offer.choices):
        raise ValueError("native armory choice index outside active offer")
    return ArmorySelectionPlan(
        state, offer, choice_index, offer.choices[choice_index], operation_uid
    )


def apply_armory_selection(state, rules, plan, *, grant_item):
    if not isinstance(plan, ArmorySelectionPlan) or plan.original_state is not state:
        raise ValueError("native armory selection plan is not the original state")
    verified = plan_armory_selection(
        state,
        owner_army_uid=plan.offer.owner_army_uid,
        offer_uid=plan.offer.offer_uid,
        phase_epoch=plan.offer.phase_epoch,
        choice_index=plan.choice_index,
        operation_uid=plan.operation_uid,
    )
    if verified.item_id != plan.item_id or verified.offer is not plan.offer:
        raise ValueError("native armory forged selection plan")
    if rules.armories["DA_ArmoryArtifacts"]["cost"] != 0:
        raise ValueError("native armory cost adapter is unsupported")
    # The adapter must itself stage/atomically apply delivery. An exception is
    # propagated with the pure state unchanged; False is a consumed choice.
    succeeded = grant_item(plan.item_id, rules.grant_policies["selected_item"])
    if type(succeeded) is not bool:
        raise ValueError("native armory grant adapter must return bool")
    next_offer = state.queued_offers[0] if state.queued_offers else None
    if next_offer is not None and next_offer.expires_at is not None:
        next_offer = replace(
            next_offer,
            expires_at=state.planning_clock
            + rules.armories["DA_ArmoryArtifacts"]["configured_timeout"],
        )
    result = replace(
        state,
        active_offer=next_offer,
        queued_offers=state.queued_offers[1:],
        receipts=state.receipts | {plan.operation_uid},
    )
    return ArmorySelectionResult(result, plan.item_id, succeeded)


def advance_armory_clock(state, *, owner_army_uid, now):
    _authority(state, owner_army_uid)
    _number(now, "planning clock", minimum=state.planning_clock)
    return replace(state, planning_clock=float(now))


def plan_armory_timeout(state, *, owner_army_uid, operation_uid):
    _authority(state, owner_army_uid)
    offer = state.active_offer
    if (
        offer is None
        or offer.expires_at is None
        or state.planning_clock < offer.expires_at
    ):
        return None
    return plan_armory_selection(
        state,
        owner_army_uid=owner_army_uid,
        offer_uid=offer.offer_uid,
        phase_epoch=offer.phase_epoch,
        choice_index=len(offer.choices) - 1,
        operation_uid=operation_uid,
    )


def dump_armory_state(state):
    if not isinstance(state, NativeArmoryState):
        raise ValueError("native armory state type differs")

    def record(value):
        if value is None:
            return None
        return {
            name: list(getattr(value, name))
            if name == "choices"
            else getattr(value, name)
            for name in value.__dataclass_fields__
        }

    return {
        "schema_version": 1,
        "owner_army_uid": state.owner_army_uid,
        "known": state.known,
        "planning_clock": state.planning_clock,
        "orbs": [record(x) for _, x in sorted(state.orbs.items())],
        "keys": [record(x) for _, x in sorted(state.keys.items())],
        "active_offer": record(state.active_offer),
        "queued_offers": [record(x) for x in state.queued_offers],
        "receipts": sorted(state.receipts),
        "used_key_uids": sorted(state.used_key_uids),
        "sampling_rng_state": None
        if state.sampling_rng_state is None
        else [
            state.sampling_rng_state[0],
            list(state.sampling_rng_state[1]),
            state.sampling_rng_state[2],
        ],
        "current_progression": state.current_progression,
        "planning_progression": state.planning_progression,
        "selection_history_known": state.selection_history_known,
        "selection_outcomes": [
            dict(
                operation_uid=record.operation_uid,
                owner_army_uid=record.owner_army_uid,
                offer_uid=record.offer_uid,
                item_id=record.item_id,
                status=record.status,
                requested_copies=record.requested_copies,
                fulfilled_copies=record.fulfilled_copies,
                instance_uids=list(record.instance_uids),
            )
            for record in state.selection_outcomes
        ],
    }


def parse_armory_state(raw, rules=None, *, owner_army_uid=None):
    if not isinstance(raw, Mapping):
        raise ValueError("native armory serialized state must be a mapping")
    optional_names = (
        "sampling_rng_state",
        "current_progression",
        "planning_progression",
        "selection_history_known",
        "selection_outcomes",
    )
    optional = {name: raw[name] for name in optional_names if name in raw}
    raw = {name: value for name, value in raw.items() if name not in optional_names}
    _keys(
        raw,
        (
            "schema_version",
            "owner_army_uid",
            "known",
            "planning_clock",
            "orbs",
            "keys",
            "active_offer",
            "queued_offers",
            "receipts",
            "used_key_uids",
        ),
        "armory state",
    )
    if type(raw["schema_version"]) is not int or raw["schema_version"] != 1:
        raise ValueError("native armory state schema differs")
    if owner_army_uid is not None and (
        type(owner_army_uid) is not int or owner_army_uid != raw["owner_army_uid"]
    ):
        raise ValueError("native armory state foreign owner")
    maps = {}
    for name, cls in (("orbs", OwnedArmoryKeyOrb), ("keys", OwnedArmoryKeyActor)):
        if type(raw[name]) is not list:
            raise ValueError("native armory state key array differs")
        values = {}
        for value in raw[name]:
            _keys(value, cls.__dataclass_fields__, name)
            parsed = cls(**value)
            if parsed.key_uid in values:
                raise ValueError("native armory state duplicate key")
            values[parsed.key_uid] = parsed
        maps[name] = values

    def offer(value):
        if value is None:
            return None
        _keys(value, OwnedArmoryOffer.__dataclass_fields__, "offer")
        if type(value["choices"]) is not list:
            raise ValueError("native armory serialized choices differ")
        return OwnedArmoryOffer(**(dict(value) | {"choices": tuple(value["choices"])}))

    if type(raw["queued_offers"]) is not list:
        raise ValueError("native armory serialized offer queue differs")
    for name in ("receipts", "used_key_uids"):
        value = raw[name]
        if type(value) is not list:
            raise ValueError("native armory serialized receipt array differs")
        if name == "receipts":
            for x in value:
                _text(x, "receipt_uid")
        else:
            for x in value:
                _integer(x, "key_uid")
        if len(set(value)) != len(value):
            raise ValueError("native armory serialized repeated receipt")
    outcomes = optional.get("selection_outcomes", [])
    if type(outcomes) is not list:
        raise ValueError("native armory serialized selection outcomes differ")
    parsed_outcomes = []
    for value in outcomes:
        _keys(
            value,
            NativeArmorySelectionOutcome.__dataclass_fields__,
            "selection outcome",
        )
        if type(value["instance_uids"]) is not list:
            raise ValueError("native armory serialized outcome UID sequence differs")
        parsed_outcomes.append(
            NativeArmorySelectionOutcome(
                **(dict(value) | {"instance_uids": tuple(value["instance_uids"])})
            )
        )
    result = NativeArmoryState(
        raw["owner_army_uid"],
        raw["known"],
        raw["planning_clock"],
        maps["orbs"],
        maps["keys"],
        offer(raw["active_offer"]),
        tuple(offer(x) for x in raw["queued_offers"]),
        frozenset(raw["receipts"]),
        frozenset(raw["used_key_uids"]),
        sampling_rng_state=normalize_sampling_rng_state(
            optional.get("sampling_rng_state"), serialized=True
        ),
        current_progression=optional.get("current_progression"),
        planning_progression=optional.get("planning_progression"),
        selection_history_known=optional.get("selection_history_known", False),
        selection_outcomes=tuple(parsed_outcomes),
    )
    if rules is not None:
        if not isinstance(rules, NativeArmoryRules):
            raise ValueError("native armory rules type differs")
        cap = rules.native_defaults["character_bench_capacity"]
        for key in result.keys.values():
            if key.lifetime != rules.grant_policies["orb_pickup"]["lifetime"] or (
                key.slot is not None and key.slot >= cap
            ):
                raise ValueError("native armory serialized key policy differs")
        allowed = {
            row["item_id"]
            for row in rules.armories["DA_ArmoryArtifacts"]["source_pool"]
        }
        if any(record.item_id not in allowed for record in result.selection_outcomes):
            raise ValueError("native armory serialized selection item source differs")
        offers = (
            () if result.active_offer is None else (result.active_offer,)
        ) + result.queued_offers
        if any(
            len(x.choices) != rules.armories["DA_ArmoryArtifacts"]["pick_count"]
            or not set(x.choices) <= allowed
            for x in offers
        ):
            raise ValueError("native armory serialized offer source differs")
    return result

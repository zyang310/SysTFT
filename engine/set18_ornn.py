"""Owned native Ornn forge receipts and source-clock planning transitions.

Native damage measure is pre-mitigation minus post-mitigation, including zero
and negative admitted values. It is independent of shield absorption and HP.
Root authenticates actual army/actor and dispatches these pure transitions.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from math import copysign, floor

from engine.native_artifacts import (
    _fingerprint,
    _integer,
    _keys,
    _number,
    _text,
    freeze_json,
)


@dataclass(frozen=True)
class NativeOrnnRules:
    raw: Mapping

    def __post_init__(self):
        _keys(
            self.raw,
            ("schema_version", "source_contract_fingerprint", "forge_program"),
            "Ornn rules",
        )
        if (
            type(self.raw["schema_version"]) is not int
            or self.raw["schema_version"] != 1
        ):
            raise ValueError("native Ornn rules schema differs")
        _fingerprint(self.raw["source_contract_fingerprint"])
        p = self.raw["forge_program"]
        _keys(
            p,
            (
                "combat_phase",
                "planning_phase",
                "required_actual_pvp",
                "damage_measure",
                "clamp_negative_damage",
                "admitted_zero_dispatch",
                "threshold_initial",
                "threshold_second_increment",
                "threshold_later_increment",
                "bonus_level_minimum",
                "damage_multiplier",
                "single_check_per_planning_entry",
                "rounding",
                "delay_before_craft",
                "craft_duration",
                "forge_marker_fraction",
                "advance_on_failed_grant",
                "key_data_id",
                "source_exports",
                "grant_policy",
            ),
            "forge program",
        )
        for name in ("combat_phase", "planning_phase", "bonus_level_minimum"):
            _integer(p[name], name)
        for name in (
            "threshold_initial",
            "threshold_second_increment",
            "threshold_later_increment",
            "damage_multiplier",
            "delay_before_craft",
            "craft_duration",
            "forge_marker_fraction",
        ):
            _number(p[name], name, minimum=0)
        if p["forge_marker_fraction"] > 1:
            raise ValueError("native Ornn marker outside chrono")
        for name in (
            "required_actual_pvp",
            "admitted_zero_dispatch",
            "single_check_per_planning_entry",
            "advance_on_failed_grant",
        ):
            if type(p[name]) is not bool or not p[name]:
                raise ValueError("native Ornn boolean program differs")
        if type(p["clamp_negative_damage"]) is not bool or p["clamp_negative_damage"]:
            raise ValueError("native Ornn damage clamp differs")
        if p["damage_measure"] != "pre_mitigated_minus_post_mitigated" or p[
            "rounding"
        ] not in ("half_away_from_zero", "native_double_nearest_even_then_shift"):
            raise ValueError("native Ornn damage/rounding program differs")
        if (
            p["key_data_id"] != "DA_AnvilArtifact"
            or not isinstance(p["source_exports"], Mapping)
            or not p["source_exports"]
        ):
            raise ValueError("native Ornn key/source program missing")
        if not isinstance(p["grant_policy"], Mapping) or not p["grant_policy"]:
            raise ValueError("native Ornn grant policy missing")
        object.__setattr__(self, "raw", freeze_json(self.raw))

    @property
    def forge_program(self):
        return self.raw["forge_program"]

    @property
    def source_contract_fingerprint(self):
        return self.raw["source_contract_fingerprint"]


def parse_ornn_rules(raw):
    return NativeOrnnRules(raw)


@dataclass(frozen=True)
class ForgeDamageReceipt:
    receipt_uid: str
    owner_army_uid: int
    original_owned_uid: int
    combat_epoch: int
    economic_authority: bool
    amount: float

    def __post_init__(self):
        _text(self.receipt_uid, "forge receipt_uid")
        for name in ("owner_army_uid", "original_owned_uid", "combat_epoch"):
            _integer(getattr(self, name), name)
        if type(self.economic_authority) is not bool:
            raise ValueError("native Ornn receipt authority differs")
        _number(self.amount, "forge receipt amount")


@dataclass(frozen=True)
class PendingForgePrint:
    print_uid: str
    phase_epoch: int
    craft_starts_at: float
    forge_marker_at: float

    def __post_init__(self):
        _text(self.print_uid, "print_uid")
        _integer(self.phase_epoch, "phase_epoch")
        _number(self.craft_starts_at, "craft_starts_at", minimum=0)
        _number(self.forge_marker_at, "forge_marker_at", minimum=self.craft_starts_at)


@dataclass(frozen=True)
class OwnedOrnnState:
    original_owned_uid: int
    owner_army_uid: int
    known: bool
    persistent_stack: float
    artifacts_printed: int
    next_threshold: float
    settled_combat_epochs: frozenset[int] = frozenset()
    applied_damage_receipts: frozenset[str] = frozenset()
    checked_planning_epochs: frozenset[int] = frozenset()
    printed_receipts: frozenset[str] = frozenset()
    pending_print: PendingForgePrint | None = None

    def __post_init__(self):
        for name in ("original_owned_uid", "owner_army_uid", "artifacts_printed"):
            _integer(getattr(self, name), name)
        if type(self.known) is not bool:
            raise ValueError("native Ornn history knownness differs")
        _number(self.persistent_stack, "persistent_stack")
        _number(self.next_threshold, "next_threshold", minimum=0)
        for name in ("settled_combat_epochs", "checked_planning_epochs"):
            value = getattr(self, name)
            if not isinstance(value, frozenset) or any(
                type(x) is not int or x < 0 for x in value
            ):
                raise ValueError("native Ornn epoch receipts differ")
        for name in ("applied_damage_receipts", "printed_receipts"):
            value = getattr(self, name)
            if not isinstance(value, frozenset) or any(
                type(x) is not str or not x for x in value
            ):
                raise ValueError("native Ornn receipts differ")
        if self.pending_print is not None and not isinstance(
            self.pending_print, PendingForgePrint
        ):
            raise ValueError("native Ornn pending print differs")


def fresh_ornn_state(rules, *, original_owned_uid, owner_army_uid, known=True):
    return OwnedOrnnState(
        original_owned_uid,
        owner_army_uid,
        known,
        0.0,
        0,
        rules.forge_program["threshold_initial"],
    )


def _authority(state, owner_army_uid, original_owned_uid):
    if not isinstance(state, OwnedOrnnState) or not state.known:
        raise ValueError("native Ornn original history unknown")
    if (
        type(owner_army_uid) is not int
        or type(original_owned_uid) is not int
        or (owner_army_uid, original_owned_uid)
        != (state.owner_army_uid, state.original_owned_uid)
    ):
        raise ValueError("native Ornn foreign original owner")


def capture_forge_damage(
    rules,
    *,
    owner_army_uid,
    original_owned_uid,
    combat_epoch,
    packet_uid,
    phase,
    actual_pvp,
    admitted,
    ability_level,
    pre_mitigated,
    post_mitigated,
    economic_authority,
):
    for name, value in (
        ("actual_pvp", actual_pvp),
        ("admitted", admitted),
        ("economic_authority", economic_authority),
    ):
        if type(value) is not bool:
            raise ValueError(f"native Ornn {name} must be bool")
    _integer(phase, "phase")
    _integer(ability_level, "ability_level", minimum=1)
    _text(packet_uid, "packet_uid")
    p = rules.forge_program
    if phase != p["combat_phase"] or not actual_pvp or not admitted:
        return None
    amount = _number(pre_mitigated, "pre_mitigated") - _number(
        post_mitigated, "post_mitigated"
    )
    if ability_level >= p["bonus_level_minimum"]:
        amount *= p["damage_multiplier"]
    return ForgeDamageReceipt(
        packet_uid,
        owner_army_uid,
        original_owned_uid,
        combat_epoch,
        economic_authority,
        amount,
    )


def settle_forge_damage(
    state, *, owner_army_uid, original_owned_uid, combat_epoch, receipts
):
    _authority(state, owner_army_uid, original_owned_uid)
    _integer(combat_epoch, "combat_epoch")
    if combat_epoch in state.settled_combat_epochs:
        raise ValueError("native Ornn combat already settled")
    seen = set()
    amount = 0.0
    for receipt in receipts:
        if (
            not isinstance(receipt, ForgeDamageReceipt)
            or not receipt.economic_authority
        ):
            raise ValueError("native Ornn settlement lacks economic authority")
        if (
            receipt.owner_army_uid,
            receipt.original_owned_uid,
            receipt.combat_epoch,
        ) != (owner_army_uid, original_owned_uid, combat_epoch):
            raise ValueError("native Ornn foreign/stale damage receipt")
        if (
            receipt.receipt_uid in seen
            or receipt.receipt_uid in state.applied_damage_receipts
        ):
            raise ValueError("native Ornn repeated damage receipt")
        seen.add(receipt.receipt_uid)
        amount += receipt.amount
    return replace(
        state,
        persistent_stack=state.persistent_stack + amount,
        settled_combat_epochs=state.settled_combat_epochs | {combat_epoch},
        applied_damage_receipts=state.applied_damage_receipts | seen,
    )


def prepare_forge_print(
    state,
    rules,
    *,
    owner_army_uid,
    original_owned_uid,
    phase,
    phase_epoch,
    now,
    print_uid,
):
    _authority(state, owner_army_uid, original_owned_uid)
    _integer(phase, "phase")
    _integer(phase_epoch, "phase_epoch")
    _number(now, "planning clock", minimum=0)
    _text(print_uid, "print_uid")
    p = rules.forge_program
    if phase != p["planning_phase"]:
        return state
    if phase_epoch in state.checked_planning_epochs:
        return state
    if state.pending_print is not None:
        raise ValueError("native Ornn prior craft remains pending")
    if print_uid in state.printed_receipts:
        raise ValueError("native Ornn repeated print identity")
    checked = replace(
        state, checked_planning_epochs=state.checked_planning_epochs | {phase_epoch}
    )
    if p["rounding"] == "native_double_nearest_even_then_shift":
        # Source CVTSD2SI then SAR; standard nearest-even MXCSR is the declared
        # headless convention. Out-of-range native int32 conversions are unknown.
        converted = round(state.persistent_stack * 2.0 + 0.5)
        if (
            not -(2**63) <= converted < 2**63
            or not -(2**31) <= (converted >> 1) < 2**31
        ):
            raise ValueError("native Ornn rounding int32 domain exceeded")
        rounded = converted >> 1
    else:
        rounded = copysign(
            floor(abs(state.persistent_stack) + 0.5), state.persistent_stack
        )
    if rounded < state.next_threshold:
        return checked
    starts = float(now) + p["delay_before_craft"]
    pending = PendingForgePrint(
        print_uid,
        phase_epoch,
        starts,
        starts + p["craft_duration"] * p["forge_marker_fraction"],
    )
    return replace(checked, pending_print=pending)


def advance_forge_print(
    state, rules, *, owner_army_uid, original_owned_uid, phase_epoch, now, grant_key_orb
):
    _authority(state, owner_army_uid, original_owned_uid)
    _integer(phase_epoch, "phase_epoch")
    _number(now, "planning clock", minimum=0)
    pending = state.pending_print
    if pending is None:
        return state
    if phase_epoch != pending.phase_epoch:
        raise ValueError("native Ornn stale pending craft phase")
    if now < pending.forge_marker_at:
        return state
    p = rules.forge_program
    result = grant_key_orb(p["key_data_id"], p["grant_policy"], pending.print_uid)
    if type(result) is not bool:
        raise ValueError("native Ornn grant adapter must return bool")
    increment = (
        p["threshold_second_increment"]
        if state.artifacts_printed == 0
        else p["threshold_later_increment"]
    )
    # Authored graph does not branch on grant result before advancing history.
    return replace(
        state,
        artifacts_printed=state.artifacts_printed + 1,
        next_threshold=state.next_threshold + increment,
        printed_receipts=state.printed_receipts | {pending.print_uid},
        pending_print=None,
    )


def dump_ornn_state(state):
    if not isinstance(state, OwnedOrnnState):
        raise ValueError("native Ornn state type differs")
    raw = {"schema_version": 1}
    for name in state.__dataclass_fields__:
        value = getattr(state, name)
        if isinstance(value, frozenset):
            value = sorted(value)
        elif isinstance(value, PendingForgePrint):
            value = {key: getattr(value, key) for key in value.__dataclass_fields__}
        raw[name] = value
    return raw


def parse_ornn_state(raw, *, owner_army_uid=None, original_owned_uid=None):
    _keys(raw, ("schema_version", *OwnedOrnnState.__dataclass_fields__), "Ornn state")
    if type(raw["schema_version"]) is not int or raw["schema_version"] != 1:
        raise ValueError("native Ornn state schema differs")
    for name, expected in (
        ("owner_army_uid", owner_army_uid),
        ("original_owned_uid", original_owned_uid),
    ):
        if expected is not None and (
            type(expected) is not int or expected != raw[name]
        ):
            raise ValueError("native Ornn state foreign owner")
    fields = {k: v for k, v in raw.items() if k != "schema_version"}
    for name in (
        "settled_combat_epochs",
        "applied_damage_receipts",
        "checked_planning_epochs",
        "printed_receipts",
    ):
        value = fields[name]
        if type(value) is not list:
            raise ValueError("native Ornn serialized receipt array differs")
        if name.endswith("epochs"):
            for x in value:
                _integer(x, name)
        else:
            for x in value:
                _text(x, name)
        if len(set(value)) != len(value):
            raise ValueError("native Ornn serialized repeated receipt")
        fields[name] = frozenset(value)
    pending = fields["pending_print"]
    if pending is not None:
        _keys(pending, PendingForgePrint.__dataclass_fields__, "pending forge print")
        fields["pending_print"] = PendingForgePrint(**pending)
    return OwnedOrnnState(**fields)

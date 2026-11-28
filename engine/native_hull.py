"""Owned planning observations for the qualified Hull adjacency projection.

Board geometry/excluding-self and bench display are declared model boundaries.
Unknown bench eligibility never enters a combat as an inactive known effect.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType

from engine.native_artifacts import (
    NativeArtifactSourceContext,
    UnknownArtifactContext,
    effect_package,
    evaluate_hullcrusher_planning,
    freeze_json,
)

HISTORY_KEY = "planning_adjacency"
FAMILY = "adjacency_conditional_stats"


@dataclass(frozen=True)
class HullPlanningFact:
    item_id: str
    holder_uid: int
    known: bool
    phase: int | None
    phase_epoch: int | None
    level: int
    eligible: bool | None
    adjacent_count: int | None
    location: str
    modifiers: tuple


def _integer(value, *, optional=False, positive=False):
    if optional and value is None:
        return
    if type(value) is not int or value < (1 if positive else 0):
        raise ValueError("native Hull strict identity/level differs")


def parse_fact(profile, instance, raw):
    if raw is None:
        raise UnknownArtifactContext("native Hull planning observation is unknown")
    keys = {
        "version",
        "instance_uid",
        "source_contract_fingerprint",
        "holder_uid",
        "phase",
        "phase_epoch",
        "level",
        "eligible",
        "adjacent_count",
        "location",
        "effect_package",
    }
    if not isinstance(raw, Mapping) or set(raw) != keys:
        raise ValueError("native Hull planning fact fields differ")
    if type(raw["version"]) is not int or raw["version"] != 1:
        raise ValueError("native Hull planning fact version differs")
    if (
        profile.runtime_family != FAMILY
        or instance.item_id != profile.id
        or instance.location != "equipped"
        or raw["instance_uid"] != instance.instance_uid
        or raw["holder_uid"] != instance.holder_uid
        or raw["source_contract_fingerprint"] != profile.source_contract_fingerprint
        or raw["effect_package"]
        != effect_package(profile, "GE_Artifact_Hullcrusher_Buff")
    ):
        raise ValueError("native Hull physical planning ownership/source differs")
    _integer(raw["instance_uid"])
    _integer(raw["holder_uid"])
    _integer(raw["phase"], optional=True)
    _integer(raw["phase_epoch"], optional=True)
    _integer(raw["level"], positive=True)
    if raw["level"] > 4 or raw["location"] not in ("board", "bench"):
        raise ValueError("native Hull planning level/location differs")
    known = raw["eligible"] is not None
    if not known:
        if raw["adjacent_count"] is not None:
            raise ValueError("native Hull unknown eligibility cannot claim a cohort")
        modifiers = ()
    else:
        if (
            type(raw["eligible"]) is not bool
            or raw["location"] != "board"
            or raw["phase_epoch"] is None
        ):
            raise ValueError("native Hull known board observation differs")
        _integer(raw["adjacent_count"])
        if raw["adjacent_count"] > 6 or raw["eligible"] != (raw["adjacent_count"] == 0):
            raise ValueError("native Hull axial neighbor observation differs")
        # Eligibility is the only cohort-dependent source operation; one opaque
        # witness suffices for the nonempty branch without inventing identities.
        cohort = () if raw["eligible"] else (object(),)
        evaluation = evaluate_hullcrusher_planning(
            profile,
            NativeArtifactSourceContext(phase=raw["phase"]),
            cohort,
            level=raw["level"],
        )
        if evaluation is None:
            raise ValueError("native Hull fact was not observed in an eligible phase")
        modifiers = evaluation.modifiers
    return HullPlanningFact(
        instance.item_id,
        instance.holder_uid,
        known,
        raw["phase"],
        raw["phase_epoch"],
        raw["level"],
        raw["eligible"],
        raw["adjacent_count"],
        raw["location"],
        tuple(modifiers),
    )


def _owned_uid(unit):
    original = getattr(unit, "source", unit)
    return getattr(original, "native_owned_actor_id", None)


def project_ledger(player, ledger, *, board, units):
    """Pure proposed observation; actual caller owns planning/transaction entry."""
    catalog = player.data.native_artifacts
    if catalog is None or ledger is None or not ledger.known:
        return ledger
    selected = [
        row
        for row in ledger.instances.values()
        if catalog.profiles[row.item_id].runtime_family == FAMILY
    ]
    if not selected:
        return ledger
    from engine.hexgrid import Hex, distance
    from engine.native_context import current_owner_context

    context = current_owner_context(player)
    prepared = dict(ledger.instances)
    for item in selected:
        profile = catalog.profiles[item.item_id]
        history = dict(item.history)
        if item.location != "equipped":
            history.pop(HISTORY_KEY, None)
        else:
            if context is None or context.phase is None:
                continue
            # An empty cohort check only discovers the authored phase gate.
            if evaluate_hullcrusher_planning(profile, context, (), level=1) is None:
                continue
            if (
                board is None
                or not isinstance(board, Mapping)
                or any(type(h) is not Hex for h in board)
            ):
                raise UnknownArtifactContext(
                    "native Hull projected planning board is unknown"
                )
            matches = [unit for unit in units if _owned_uid(unit) == item.holder_uid]
            if len(matches) != 1:
                raise ValueError("native Hull actual projected holder differs")
            unit = matches[0]
            locations = [h for h, u in board.items() if u is unit]
            if len(locations) > 1:
                raise ValueError("native Hull repeated board holder")
            location = "board" if locations else "bench"
            cohort = None
            if locations and context.phase_epoch is not None:
                cohort = tuple(
                    u
                    for h, u in board.items()
                    if u is not unit and distance(locations[0], h) == 1
                )
            evaluation = (
                None
                if cohort is None
                else evaluate_hullcrusher_planning(
                    profile, context, cohort, level=unit.star_level
                )
            )
            history[HISTORY_KEY] = {
                "version": 1,
                "instance_uid": item.instance_uid,
                "source_contract_fingerprint": profile.source_contract_fingerprint,
                "holder_uid": item.holder_uid,
                "phase": context.phase,
                "phase_epoch": context.phase_epoch,
                "level": unit.star_level,
                "eligible": None if evaluation is None else evaluation.eligible,
                "adjacent_count": None if cohort is None else len(cohort),
                "location": location,
                "effect_package": effect_package(
                    profile, "GE_Artifact_Hullcrusher_Buff"
                ),
            }
            parse_fact(profile, item, history[HISTORY_KEY])
        if history != item.history:
            prepared[item.instance_uid] = replace(item, history=history)
    return (
        replace(ledger, instances=prepared)
        if any(prepared[k] is not v for k, v in ledger.instances.items())
        else ledger
    )


def observe_planning(player):
    ledger = player.native_artifact_ledger
    projected = project_ledger(
        player, ledger, board=player.board, units=tuple(player.all_units)
    )
    player.native_artifact_ledger = projected
    for unit in player.all_units:
        unit._invalidate()
    return projected


def facts_for_unit(player, unit):
    ledger = player.native_artifact_ledger
    result = {}
    for item, uid in zip(unit.items, unit.native_artifact_refs, strict=True):
        if (
            item.native_artifact is None
            or item.native_artifact.runtime_family != FAMILY
        ):
            continue
        if ledger is None or not ledger.known or uid is None:
            raise UnknownArtifactContext(
                "native Hull physical planning history is unknown"
            )
        instance = ledger.instances.get(uid)
        if instance is not None and not instance.known:
            raise UnknownArtifactContext(
                "native Hull physical instance history is unknown"
            )
        if (
            instance is None
            or instance.item_id != item.id
            or instance.holder_uid != unit.native_owned_actor_id
            or instance.owner_army_uid != player.player_id
            or instance.location != "equipped"
        ):
            raise ValueError("native Hull planning provider physical holder differs")
        result[uid] = instance.history.get(HISTORY_KEY)
    return MappingProxyType(result)


def capture_unit_facts(unit):
    if not any(
        item.native_artifact is not None
        and item.native_artifact.runtime_family == FAMILY
        for item in unit.items
    ):
        return None
    provider = getattr(unit, "native_artifact_planning_fact_provider", None)
    if provider is None:
        return None
    values = provider()
    if values is None:
        return None
    if not isinstance(values, Mapping):
        raise ValueError("native Hull planning provider must return observed facts")
    return MappingProxyType({uid: freeze_json(raw) for uid, raw in values.items()})


def modifiers_for_unit(unit):
    selected = [
        (item, uid)
        for item, uid in zip(unit.items, unit.native_artifact_refs, strict=True)
        if item.native_artifact is not None
        and item.native_artifact.runtime_family == FAMILY
    ]
    if not selected:
        return ()
    combat = unit._native_artifact_combat
    facts = (
        unit._native_artifact_combat_planning_facts
        if combat
        else capture_unit_facts(unit)
    )
    modifiers = []
    for item, uid in selected:
        raw = None if facts is None else facts.get(uid)
        if raw is None:
            if combat:
                raise UnknownArtifactContext(
                    "native Hull combat requires observed board planning fact"
                )
            continue  # Explicit unverified planning display; never combat credit.
        from types import SimpleNamespace

        # A readonly stats occurrence descriptor carries no mint/grant authority.
        instance = SimpleNamespace(
            instance_uid=uid,
            item_id=item.id,
            holder_uid=unit.native_owned_actor_id,
            location="equipped",
        )
        fact = parse_fact(item.native_artifact, instance, raw)
        if not fact.known:
            if combat:
                raise UnknownArtifactContext(
                    "native Hull combat eligibility is unknown"
                )
            continue
        modifiers.extend(fact.modifiers)
    return tuple(modifiers)


def validate_ledger_facts(catalog, ledger):
    if catalog is None or ledger is None:
        return
    for instance in ledger.instances.values():
        profile = catalog.profiles[instance.item_id]
        if profile.runtime_family == FAMILY and HISTORY_KEY in instance.history:
            parse_fact(profile, instance, instance.history[HISTORY_KEY])


def readonly_facts_for_unit(ledger, unit):
    if ledger is None or not ledger.known:
        return None
    result = {}
    for item, uid in zip(unit.items, unit.native_artifact_refs, strict=True):
        if (
            item.native_artifact is None
            or item.native_artifact.runtime_family != FAMILY
        ):
            continue
        instance = ledger.instances.get(uid)
        if (
            instance is None
            or instance.item_id != item.id
            or instance.holder_uid != unit.native_owned_actor_id
            or not instance.known
        ):
            raise UnknownArtifactContext(
                "native Hull readonly physical snapshot differs"
            )
        result[uid] = instance.history.get(HISTORY_KEY)
    return MappingProxyType(result)

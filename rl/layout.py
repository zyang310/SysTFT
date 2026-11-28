"""Capability-derived checkpoint identity (doc 99 entry 161.48).

Historical capability-absent models retain their original compatibility checks.
A newly widened model records both factual formulas and its actual spaces.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import numpy as np


def layout_descriptor(encoder):
    base = getattr(encoder, "base", encoder)
    rewards = bool(base.spec.wisp_combat_rewards_width)
    shop = base._shop_offer_capabilities.enabled
    effects = bool(base.spec.wisp_combat_effects_width)
    ownership = base._wisp_ownership_capabilities.enabled
    fae = bool(base.spec.fae_width)
    riders = base.spec.sprykin_riders
    grants = bool(base.spec.native_trait_grants)
    teemo = base.spec.native_teemo
    levels = base.data.native_unit_levels is not None
    artifacts = base.data.native_artifacts is not None
    lucky_choices = base.spec.lucky_chest_choices
    elderwood_slots = base.spec.elderwood_slots
    if not any((base.spec.rival_width, rewards, shop, effects, ownership, fae, riders, grants,
                teemo, levels, artifacts, lucky_choices, elderwood_slots)):
        return None
    space = encoder.observation_space
    rival = base._rival_capability
    rival_descriptor = None
    if rival is not None:
        rival_descriptor = asdict(rival)
        if not rival.count_initial_stack and not rival.native_dual_providers:
            rival_descriptor.pop("count_initial_stack")
            rival_descriptor.pop("native_dual_providers")
        rival_descriptor = json.loads(json.dumps(rival_descriptor))

    def bounds(box):
        def values(array):
            return [
                "+inf" if np.isposinf(v) else "-inf" if np.isneginf(v) else float(v)
                for v in array.reshape(-1)
            ]

        return {
            "shape": list(box.shape),
            "dtype": str(box.dtype),
            "low": values(box.low),
            "high": values(box.high),
        }

    result = {
        "schema": "owned-state-v6" if base.spec.wisp_commerce else "owned-state-v5" if ownership else "owned-state-v4" if effects else "owned-state-v3" if shop else "owned-state-v2" if rewards else "rival-owner-v1",
        "options": encoder.layout_settings(),
        "sections": [list(row) for row in base.spec.describe()
                     if (rewards or row[0] != "wisp_combat_rewards")
                     and (shop or row[0] != "shop_guarantee")
                     and (effects or row[0] != "wisp_combat_effects")],
        "formula": [
            "known",
            "count/threshold",
            "(count%interval)/interval",
            "current-eligible-conditional-team-AD",
        ],
        "capability": rival_descriptor,
        "vocabulary": {
            "champions": list(base.champion_ids),
            "traits": list(base.trait_ids),
            "augments": list(base.augment_ids),
            "items": sorted(base.data.items),
        },
        "bounds": (
            {key: bounds(box) for key, box in sorted(space.spaces.items())}
            if hasattr(space, "spaces")
            else bounds(space)
        ),
    }

    if rewards:
        result["formula"] = {
            "rival_progress": result["formula"] if base.spec.rival_width else [],
            "wisp_combat_rewards": ["known", "armedPayday", "armedSlowStudy", "armedRolyPolys"],
        }
        result["capability"] = {
            "rival_progress": result["capability"],
            "wisp_combat_rewards": {
                key: asdict(value) for key, value in sorted(base._wisp_reward_capabilities.items())
            },
        }
    if shop:
        if not rewards:
            result["formula"] = {"rival_progress": result["formula"]}
            result["capability"] = {"rival_progress": result["capability"]}
        result["formula"]["shop_offers"] = {
            "tier": "canonical champion cost / max canonical cost",
            "index_star": "offer star / max source-authored offer star",
            "features": "actual offer star / 3 and star-scaled champion base stats",
            "purchase_price": "canonical cost * 3**(offer star - 1); qualified assembly-cost convention",
        }
        result["formula"]["shop_guarantee"] = ["history_known", "active-current-round"]
        result["capability"]["shop_offers"] = {
            "starred": {k: asdict(v) for k, v in sorted(base._shop_offer_capabilities.starred.items())},
            "guarantees": {k: asdict(v) for k, v in sorted(base._shop_offer_capabilities.guarantees.items())},
        }
    if effects:
        if not rewards and not shop:
            result["formula"] = {"rival_progress": result["formula"]}
            result["capability"] = {"rival_progress": result["capability"]}
        result["formula"]["wisp_combat_effects"] = ["history_known", *base._wisp_effect_types]
        result["capability"]["wisp_combat_effects"] = {
            key: {"definition_id": cap.definition_id, "effect_id": cap.effect_id,
                  "semantic_type": cap.semantic_type, "params": dict(cap.params),
                  "price_gold": cap.price_gold}
            for key, cap in sorted(base._wisp_effect_capabilities.items())
        }
    if ownership:
        if not isinstance(result["formula"], dict):
            result["formula"] = {"rival_progress": result["formula"]}
            result["capability"] = {"rival_progress": result["capability"]}
        caps = base._wisp_ownership_capabilities
        result["formula"]["wisp_ownership"] = {
            "owner": ["history_known", "remaining-deaths histogram ascending1..threshold; unbounded counts", "earned FIFO count", "head_open", "head component IDs or zero"],
            "unit": ["temporary_known", "temporary_native", "temporary Belt count / source count"],
            "item_identity": "0 empty; (sorted canonical ItemDef index + 1)/(N + 1)",
            "flat_item_slots": [base.spec.ordered_item_slots, base.spec.bag_item_slots],
            "canonical_temporary_suffix": True,
            "actions": {"append": "CHOOSE_COMPONENT_ANVIL", "count": caps.choices_per_anvil or 0, "old_indices_unchanged": True},
        }
        result["capability"]["wisp_ownership"] = {
            "blood_threshold": caps.blood_threshold,
            "choices_per_anvil": caps.choices_per_anvil,
            "belt_count": caps.belt_count,
            "definitions": {key: {"effect_id": cap.effect_id, "price_gold": cap.price_gold, "params":dict(cap.params)} for key,cap in sorted(caps.definitions.items())},
        }
    if base.spec.wisp_commerce:
        result["formula"]["wisp_commerce"] = ["purchases/2", "base-no-modifiers-known", "Blossom-context-known", "upgrade-eligibility-known", "upgrade-eligible", "purchase-definition-history-complete", "first-definition-index", "second-definition-index"]
        result["capability"]["wisp_commerce"] = {
            "definitions": {key: {"variant": d.variant, "effect_id": d.effect_id, "price_gold": d.price_gold, "params": dict(d.params)} for key,d in sorted(base.data.wisps.items())},
            "Blossom": [{"count": b.count, "params": dict(b.params)} for b in base.data.traits["DA_18_Blossom"].breakpoints],
            "active_offer_policy": "unsupported; reject before inference",
        }
    if fae:
        result["schema"] = "owned-state-v8" if base.spec.fae_progress == 2 else "owned-state-v7"
        if not isinstance(result["formula"], dict):
            result["formula"] = {"rival_progress": result["formula"]}
            result["capability"] = {"rival_progress": result["capability"]}
        result["formula"]["fae_progress"] = ([
            "known", "attraction/first-threshold", "explicit-ordinary-pixies/ordinary-band-count",
            "explicit-golden-pixies/golden-band-count", "golden-paid/supported-golden-band-count",
        ] if base.spec.fae_progress == 2 else [
            "known", "attraction/first-threshold", "ordinary-pixies/ordinary-band-count",
            "golden-paid/supported-golden-band-count",
        ])
        result["capability"]["fae_progress"] = json.loads(json.dumps(asdict(base._fae_capability)))
    if riders:
        result["schema"] = "owned-state-v8"
        if not isinstance(result["formula"], dict):
            result["formula"] = {"rival_progress": result["formula"]}
            result["capability"] = {"rival_progress": result["capability"]}
        result["formula"]["sprykin_riders"] = {"owner": ["history_known"],
            "owned_unit": ["explicit-ordinary-selected", "explicit-augment-selected"],
            "transport": "version1 owned board slot selections; new UIDs resolved after rebuild",
            "opponents": "private selections absent",
            "actions": {"append": "SET_SPRYKIN_RIDER", "enum": 13,
                        "modes": ["ordinary", "augment"],
                        "targets": "owned board slots followed by explicit clear; no bench",
                        "count": 2 * (base.spec.board_slots + 1),
                        "append_after": "CHOOSE_COMPONENT_ANVIL",
                        "old_indices_unchanged": True}}
        trait = base.data.traits["DA_18_Sprykin"]
        augment = base.data.augments.get("DA_18_SprykinAugment")
        result["capability"]["sprykin_riders"] = {
            "tiers": [{"count": bp.count, "native": bp.params["SprykinNative"]} for bp in trait.breakpoints],
            "augment": augment.params.get("SprykinAugmentNative") if augment else None}
        result["capability"]["sprykin_riders"] = json.loads(json.dumps(result["capability"]["sprykin_riders"]))
    if grants:
        from engine.native_trait_grants import catalog
        result["schema"] = "owned-state-v8"
        if not isinstance(result["formula"], dict):
            result["formula"] = {"rival_progress": result["formula"]}
            result["capability"] = {"rival_progress": result["capability"]}
        result["formula"]["native_trait_grants"] = ["history_known", "reservation_outcome_known",
            *[key+" pending/source-max" for key,maximum in base._native_grant_catalog]]
        result["capability"]["native_trait_grants"] = {
            "requests": {key:[asdict(request) for request in requests] for key,requests in catalog(base.data).items()},
            "catalog": [list(pair) for pair in base._native_grant_catalog],
            "policy": "pool-conserving pending retry; inflight unknown outcome blocks replay; unknown import inert"}
    if teemo or levels or artifacts:
        if not isinstance(result["formula"], dict):
            result["formula"] = {"rival_progress": result["formula"]}
            result["capability"] = {"rival_progress": result["capability"]}
    if teemo:
        from engine.set18_teemo import native_profile

        result["schema"] = "owned-state-v9"
        result["formula"]["native_teemo"] = ["max-known", "max/(1+max)", "missing/max",
            "history-known", "economic-identities-known", "green-budget-remaining/source-cap",
            "native-rerolls/(1+count)", "pending-red/(1+count)", "pending-green/(1+count)",
            "pending-yellow/(1+count)", "fulfilled/(1+count)", "unknown-outcomes/(1+count)",
            "issued/(1+count)"]
        result["capability"]["native_teemo"] = json.loads(json.dumps(native_profile(base.data)))
    if levels:
        result["schema"] = "owned-state-v10"
        result["formula"]["native_unit_levels"] = "Owned-level native source health/ordinary damage; temporary combat levels stay separate"
        result["capability"]["native_unit_levels"] = {
            "profiles": {key: asdict(profile) for key, profile in sorted(base.data.native_unit_levels.profiles.items())},
            "programs": {key: asdict(program) for key, program in sorted(base.data.native_unit_levels.programs.items())},
        }
    if artifacts:
        result["schema"] = "owned-state-v12"
        result["capability"]["native_artifacts"] = {
            "source_contract_fingerprint": base.data.native_artifacts.source_contract_fingerprint,
            "item_ids": sorted(base.data.native_artifacts.profiles),
            "stat_projection": "legacy baseline then native op/channel layer; explicit native current setters; qualified L5",
        }
        from engine.native_artifacts import thaw_json
        dimensions=base._native_armory_dimensions
        result["formula"]["native_armory"]={
            "owner":["history-known","sampling-known","progressions-known","selection-history-known",
                "active-offer","timed-offer","seconds-remaining","queued-count",
                "bench-key-presence peractualslot","source-choice itemIDs"],
            "item_identity":"0 empty; canonical sorted ItemDef index+1 dividedbyN+1",
            "bag_projection":"headless full-holder bound = item_holder_capacity * max explicit stack_limit; nativeUI separate",
            "bag_action_slots":dimensions.bag_slots,"native_ui_slots":dimensions.ui_slots,
            "holder_capacity":dimensions.holder_capacity,
            "actions":{"enum":14,"kind":"CHOOSE_NATIVE_ARTIFACT","count":dimensions.choices,
                "append_after":"SET_SPRYKIN_RIDER","legacy_absent_unchanged":True},
            "key_action":"SELL onactualbenchkeyopensarmory; noordinaryunit/gold/pool sale",
            "budget":"afterordinarybudget onlyexplicitrequiredchoices, no timerless auto-timeout",
        }
        result["capability"]["native_armory"]={
            "source_contract_fingerprint":base.data.native_armories.source_contract_fingerprint,
            "sampling_model":"independent serialized engine PythonMT channel, missingimportunknown",
            "native_defaults":thaw_json(base.data.native_armories.native_defaults),
            "pick_count":dimensions.choices,
        }
    if lucky_choices:
        result["schema"] = "owned-state-v13"
        result["formula"]["lucky_chest"] = {
            "choices": "0 empty; canonical sorted ItemDef index plus 1 divided by vocabulary size plus 1",
            "actions": {"enum": 15, "kind": "CHOOSE_LUCKY_CHEST", "count": lucky_choices},
        }
        result["capability"]["lucky_chest"] = base.data.native_lucky_chests
    if "wisp_combat_trophy_hunter" in base._wisp_effect_types:
        result["schema"] = "owned-state-v14"
    if elderwood_slots:
        from engine.native_artifacts import thaw_json
        from engine.set18_elderwood import placement_program

        result["schema"] = "owned-state-v15"
        result["formula"]["elderwood_placements"] = {
            "slots": "active roster cells followed by remembered roster cells",
            "coordinate": "0 absent; sorted home hex index plus 1 divided by board size plus 1",
            "actions": {"enum": 16, "kind": "MOVE_ELDERWOOD_PLANT", "count": elderwood_slots * base.spec.board_slots},
        }
        result["capability"]["elderwood_placements"] = thaw_json(placement_program(base.data)["Summons"])
    return result


def stamp_model_layout(model, encoder):
    descriptor = layout_descriptor(encoder)
    if descriptor is not None:
        # SB3 includes custom model attributes in its saved data dictionary.
        model.tft_observation_layout = descriptor


def validate_model_layout(model, encoder, *, metadata=None):
    expected = layout_descriptor(encoder)
    if expected is None:
        return
    saved = getattr(model, "tft_observation_layout", None)
    sidecar = None if metadata is None else metadata.get("observation_layout")
    records = [record for record in (saved, sidecar) if record is not None]
    if not records or any(record != expected for record in records):
        raise ValueError(
            "observation layout incompatible or missing for source-enabled Rival model"
        )


def validate_checkpoint_layout(path, encoder, *, model=None):
    if layout_descriptor(encoder) is None:
        return
    path = Path(path)
    sidecar = path.parent / "metadata.json"
    metadata = json.loads(sidecar.read_text()) if sidecar.exists() else None
    if model is None:
        # Inspect saved metadata without constructing a policy or using its weights.
        from types import SimpleNamespace

        from stable_baselines3.common.save_util import load_from_zip_file

        data, _parameters, _variables = load_from_zip_file(path, device="cpu")
        model = SimpleNamespace(
            tft_observation_layout=(data or {}).get("tft_observation_layout")
        )
    validate_model_layout(model, encoder, metadata=metadata)


def apply_checkpoint_parameters(model, path, encoder, *, device):
    """Keep architecture admission before the first mutable weight operation."""
    validate_checkpoint_layout(path, encoder)
    model.set_parameters(str(path), device=device)

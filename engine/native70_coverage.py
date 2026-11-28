"""Bounded principal reporting; source descriptors and actual hooks both matter."""

from types import SimpleNamespace

from engine import effects


def _ornn_missing(data, champion):
    """Installed capability checks, independent of executed migration certificates."""
    from engine import (
        native_armory,
        native_armory_planning,
        native_item_grants,
        set18_active_leaves,
        set18_ornn,
    )
    from engine.match import Match
    from engine.native_artifacts import RUNTIME_PROGRAM_FAMILIES, NativeArtifactCatalog
    from engine.native_ornn_match import OrnnCoordinator

    missing = []
    ability = champion.ability
    try:
        rules, catalog, armories = data.native_ornn, data.native_artifacts, data.native_armories
        if (type(rules) is not set18_ornn.NativeOrnnRules
                or type(catalog) is not NativeArtifactCatalog
                or type(armories) is not native_armory.NativeArmoryRules):
            raise ValueError("complete typed forge/artifact/armory catalogs absent")
        fingerprint = rules.source_contract_fingerprint
        if (catalog.source_contract_fingerprint != fingerprint
                or armories.source_contract_fingerprint != fingerprint
                or type(ability.params["OrnnNative"]["SchemaVersion"]) is not int
                or ability.params["OrnnNative"] != {
                    "SchemaVersion": 1, "ProgramID": "native_ornn",
                    "SourceContractFingerprint": fingerprint,
                }):
            raise ValueError("forge descriptor/catalog source binding differs")
        set18_active_leaves._validate(SimpleNamespace(
            source=SimpleNamespace(champion=champion), params=ability.params))
        program = rules.forge_program
        exports = program["source_exports"]
        prefix = "/Set_18/Champions/Ornn/"
        rows = next(e["Rows"] for e in exports[prefix + "CT_18_Ornn"]
                    if e["Type"] == "CurveTable")
        for parameter, curve in (("Shield", "ShieldAmount"), ("Damage", "MagicDamage")):
            keys = rows[curve]["Keys"]
            expected = tuple(next(k["Value"] for k in keys if k["Time"] == level)
                             for level in (1, 2, 3))
            if tuple(ability.params[parameter]) != expected:
                raise ValueError("ordinary " + parameter + " differs from retained source")
        if (not rows["ShieldDuration"]["Keys"]
                or any(k["Value"] != ability.params["ShieldDuration"]
                       for k in rows["ShieldDuration"]["Keys"])):
            raise ValueError("ordinary ShieldDuration differs from retained source")
        for parameter, curve in (
            ("threshold_initial", "DamageTakenRewardThreshold"),
            ("threshold_second_increment", "DamageTakenSecondThreshold"),
            ("threshold_later_increment", "DamageTakenThirdThreshold"),
            ("damage_multiplier", "DamageTaken3StarScalar"),
        ):
            if (not rows[curve]["Keys"]
                    or any(k["Value"] != program[parameter] for k in rows[curve]["Keys"])):
                raise ValueError("forge " + parameter + " differs from retained source")
        craft = exports[prefix + "Chrono/CD_18_Ornn_Craft"]
        duration = next(e["Properties"]["DefaultPhaseFlow"]["PhaseDurations"][0]["Value"]
                        for e in craft if e["Type"] == "ChronoDef")
        marker = next(e["Properties"]["PlayPoint"] for e in craft
                      if e["Type"] == "EventChronoModule"
                      and e["Properties"]["EventName"] == "Forge")
        if (program["craft_duration"] != duration
                or program["forge_marker_fraction"] != marker["RelativeOffset"]
                or marker["AnchorType"] != "EChronoModulePointAnchorType::Percent"):
            raise ValueError("forge craft marker differs from retained source")
        key = armories.character_keys[program["key_data_id"]]
        armory = armories.armories[key["armory_id"]]
        pool = armory["source_pool"]
        if (set(row["item_id"] for row in pool) != set(catalog.profiles)
                or program["grant_policy"] != armories.grant_policies["forge"]):
            raise ValueError("forge key/anvil pool/grant linkage incomplete")
        choice = next(e["Properties"]["DataTableChoices"][0]
                      for e in armory["source_exports"] if e["Type"] == "TFTDataTableArmoryData")
        if (armory["pick_count"] != choice["PickCount"]
                or armory["cost"] != choice["CostAmount"]
                or choice["TablePickStrategy"].rsplit("::", 1)[-1] != armory["strategy"]):
            raise ValueError("anvil offer differs from retained source")
        for row in pool:
            identity = row["item_id"]
            profile = catalog.profiles[identity]
            if (data.items[identity].native_artifact is not profile
                    or profile.source_contract_fingerprint != fingerprint
                    or profile.raw["identity"]["runtime_family"] not in RUNTIME_PROGRAM_FAMILIES
                    or row["raw_row"]["Data"]["ObjectPath"].rsplit(".", 1)[0]
                    != profile.raw["identity"]["native_package"]
                    or row["weight"] != row["weight_object"]["Properties"]["Weight"]):
                raise ValueError("anvil pool requires exact live source-bound artifact profiles")
    except (ValueError, TypeError, KeyError, IndexError, OverflowError, AttributeError, StopIteration) as error:
        missing.append("native Ornn source/data closure incomplete: " + str(error))
    if (effects.EFFECTS.get(ability.effect_id) is not set18_active_leaves.ornn
            or effects.hooks_for(ability.effect_id, effects.EffectTrigger.ON_CAST)
            != [set18_active_leaves.ornn]):
        missing.append("native Ornn ordinary production cast closure incomplete")
    # Presence is capability only. Executed source-bound semantic certificates
    # cover these production routes separately; reporting never reads proof files.
    seams = (
        (Match, ("_simulate", "_planning_phase")),
        (OrnnCoordinator, ("bind_combat", "_on_damage", "enter_planning",
                           "prepare_settlement", "validate_settlement", "commit_settlement")),
        (set18_ornn, ("capture_forge_damage", "settle_forge_damage",
                       "prepare_forge_print", "advance_forge_print")),
        (native_armory, ("mint_key_orb", "collect_key_orb", "eligible_artifacts",
                         "open_key_armory", "plan_armory_selection", "apply_armory_selection")),
        (native_armory_planning, ("open_native_armory_key", "prepare_choose_native_artifact",
                                  "commit_native_artifact_choice", "enter_progression", "advance_clock")),
        (native_item_grants, ("preflight_grant_to_bag", "grant_to_bag")),
    )
    if any(not callable(getattr(owner, name, None)) for owner, names in seams for name in names):
        missing.append("native Ornn owned Match/forge/planning/anvil production capability incomplete")
    return missing


def principal_coverage(data, champion):
    ability = champion.ability
    if ability is None:
        return None
    key = {
        "ability_DA_18_Teemo": "TeemoNative",
        "ability_DA_18_Kayle": "KayleNative",
        "ability_DA_18_Ornn": "OrnnNative",
    }.get(ability.effect_id)
    if key is None or key not in ability.params:
        return None
    missing = []
    if key == "OrnnNative":
        missing.extend(_ornn_missing(data, champion))
        required = (effects.EffectTrigger.ON_CAST,)
        params = (key, "Shield", "Damage", "ShieldDuration")
        scope = (
            "Ordinary1–3star AP shield/cone plus owned forge/anvil capability; instantaneous "
            "ordinary chronology, planar cone and hidden-inclusive committed cohorts are qualified. "
            "No fourth-star principal credit; executed native30 item certificates remain a separate gate"
        )
    elif key == "TeemoNative":
        from engine import native_teemo_integration as integration
        from engine.set18_teemo import validate_teemo_parameters

        required = (effects.EffectTrigger.ON_CAST,)
        params = (key, "NativeOwnedCastLock")
        scope = "Native1–3star principal; source-owned Match economics only, no fourth-star credit"
        try:
            for level in (1, 2, 3):
                validate_teemo_parameters(ability.params, level)
        except (ValueError, TypeError, KeyError, IndexError, OverflowError) as error:
            missing.append("native Teemo parameters invalid: " + str(error))
        if (
            effects.EFFECTS.get(ability.effect_id) is not integration.cast
            or effects.hooks_for(ability.effect_id, required[0]) != [integration.cast]
            or effects._PARAMETER_VALIDATORS.get(ability.effect_id) is not integration.validate_parameters
            or effects._CAST_ADMISSIONS.get(ability.effect_id) is not integration.cast_admission
        ):
            missing.append("native Teemo production cast/validator/admission closure incomplete")
    else:
        from engine import native_kayle_integration as integration
        from engine import native_levels
        from engine.set18_kayle_native import parse_parameters

        required = (
            effects.EffectTrigger.ON_ATTACK_PREPARE,
            effects.EffectTrigger.ON_COMBAT_START,
            effects.EffectTrigger.PERIODIC,
            effects.EffectTrigger.ON_DEATH,
        )
        params = (key, "NativeFourthPrincipal")
        scope = "Owned1–3star principal plus source-authorized temporary Solar nativelevel4 only"
        try:
            descriptor = parse_parameters(ability.params)
            catalog = data.native_unit_levels
            profile = champion.native_level_profile
            if (
                catalog is None or profile is None
                or catalog.profiles.get(champion.id) is not profile
                or descriptor["DataID"] != champion.id
                or tuple(profile.ordinary_damage_by_level) != tuple(descriptor["OrdinaryDamageByLevel"])
            ):
                missing.append("native Kayle exact level catalog/profile/source binding incomplete")
            if (
                native_levels._FOURTH_PRINCIPALS.get(ability.effect_id) is not integration.fourth_supported
                or not native_levels._fourth_principal_approved(SimpleNamespace(champion=champion))
            ):
                missing.append("native Kayle code-owned fourth authority/hook closure incomplete")
        except (ValueError, TypeError, KeyError, IndexError, OverflowError) as error:
            missing.append("native Kayle parameters invalid: " + str(error))
    return dict(
        audit=dict(status="partial" if missing else "audited", missing=missing,
                   required_params=params, scope=scope),
        required=required,
        caveat=(
            "Native principal70 uses complete source-gated descriptors and original-actor hooks. "
            "Owned history, callback/phase ordering, physics and planar geometry remain qualified "
            "engine projections; no native-client conformance or global four-star credit. " + scope
        ),
    )

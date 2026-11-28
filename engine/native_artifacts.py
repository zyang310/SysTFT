"""Typed native artifact programs and source-unit magnitude evaluation.

Doc 99 entry 161.70. Native modifier operators/channels stay explicit; callers
supply native attribute units. Engine attribute projection is a shared adapter.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from math import floor, isfinite
from types import MappingProxyType

from engine.native_damage import tag_matches


class UnknownArtifactContext(ValueError):
    """An actual source capture is unknown; evaluation cannot invent it."""


def _keys(value, expected, name):
    if not isinstance(value, Mapping) or set(value) != set(expected):
        raise ValueError(f"native artifact {name} fields differ")


def _number(value, name, *, minimum=None):
    try:
        valid = type(value) in (int, float) and isfinite(value)
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError(f"native artifact {name} must be finite numeric")
    if minimum is not None and value < minimum:
        raise ValueError(f"native artifact {name} is below minimum")
    return float(value)


def _integer(value, name, *, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f"native artifact {name} must be an integer")
    return value


def _text(value, name):
    if type(value) is not str or not value:
        raise ValueError(f"native artifact {name} must be nonempty text")
    return value


def _fingerprint(value):
    if (
        type(value) is not str
        or len(value) != 64
        or any(c not in "0123456789abcdef" for c in value)
    ):
        raise ValueError("native artifact source fingerprint differs")
    return value


def freeze_json(value):
    """Defensively freeze JSON, including nested objects inside mapping proxies."""
    if isinstance(value, Mapping):
        if any(type(k) is not str for k in value):
            raise ValueError("native artifact JSON keys must be text")
        return MappingProxyType({k: freeze_json(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze_json(v) for v in value)
    if value is None or type(value) in (str, bool):
        return value
    if type(value) in (int, float):
        _number(value, "JSON value")
        return value
    raise ValueError("native artifact value is not finite JSON")


def thaw_json(value):
    if isinstance(value, Mapping):
        return {k: thaw_json(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [thaw_json(v) for v in value]
    return value


# Effect routing identities are source-contract symbols, not gameplay magnitudes.
SUPPORTED_FAMILY_EFFECTS = {
    "adjacency_conditional_stats": "native_artifact_adjacency_conditional_stats",
    "ally_pact_cast_mana_shield_death_buff": "native_artifact_ally_pact_cast_mana_shield_death_buff",
    "applied_stun_damage": "native_artifact_applied_stun_damage",
    "attack_adjacent_physical": "native_artifact_attack_adjacent_physical",
    "attack_execute_gold": "native_artifact_attack_execute_gold",
    "attack_hp_physical_missing_hp_as": "native_artifact_attack_hp_physical_missing_hp_as",
    "attack_stage_proc_magic_vamp": "native_artifact_attack_stage_proc_magic_vamp",
    "attack_stun_attack_speed_lock": "native_artifact_attack_stun_attack_speed_lock",
    "cast_armed_attack_stage_proc": "native_artifact_cast_armed_attack_stage_proc",
    "cast_max_mana_reduction": "native_artifact_cast_max_mana_reduction",
    "delayed_combat_stats": "native_artifact_delayed_combat_stats",
    "first_cast_mana_over_time": "native_artifact_first_cast_mana_over_time",
    "incoming_shield_conversion": "native_artifact_incoming_shield_conversion",
    "kill_overkill_projectiles": "native_artifact_kill_overkill_projectiles",
    "kill_range": "native_artifact_kill_range",
    "launch_attack_bounded_cashout": "native_artifact_launch_attack_bounded_cashout",
    "launch_attack_chain_magic": "native_artifact_launch_attack_chain_magic",
    "launch_attack_stat_stacks": "native_artifact_launch_attack_stat_stacks",
    "magic_damage_mr_shred_or_mana": "native_artifact_magic_damage_mr_shred_or_mana",
    "once_health_threshold_stasis": "native_artifact_once_health_threshold_stasis",
    "passive_stats": "native_artifact_passive_stats",
    "passive_stats_immunity": "native_artifact_passive_stats_immunity",
    "periodic_and_death_ally_shield": "native_artifact_periodic_and_death_ally_shield",
    "periodic_armor_steal_heal": "native_artifact_periodic_armor_steal_heal",
    "periodic_mr_steal_damage": "native_artifact_periodic_mr_steal_damage",
    "random_attack_target": "native_artifact_random_attack_target",
    "stored_hp_death_aoe": "native_artifact_stored_hp_death_aoe",
    "take_damage_stacks_periodic_gold": "native_artifact_take_damage_stacks_periodic_gold",
    "takedown_stats": "native_artifact_takedown_stats",
    "target_pull": "native_artifact_target_pull",
}
# Runtime capability is separate from the source catalog's typed routing domain.
# Pending families remain parseable for research but cannot be admitted inertly.
RUNTIME_PROGRAM_FAMILIES = frozenset(
    (
        "adjacency_conditional_stats",
        "ally_pact_cast_mana_shield_death_buff",
        "attack_execute_gold",
        "applied_stun_damage",
        "attack_adjacent_physical",
        "attack_hp_physical_missing_hp_as",
        "attack_stage_proc_magic_vamp",
        "attack_stun_attack_speed_lock",
        "cast_armed_attack_stage_proc",
        "cast_max_mana_reduction",
        "delayed_combat_stats",
        "first_cast_mana_over_time",
        "incoming_shield_conversion",
        "kill_range",
        "kill_overkill_projectiles",
        "launch_attack_bounded_cashout",
        "launch_attack_chain_magic",
        "launch_attack_stat_stacks",
        "magic_damage_mr_shred_or_mana",
        "once_health_threshold_stasis",
        "passive_stats",
        "passive_stats_immunity",
        "periodic_armor_steal_heal",
        "periodic_mr_steal_damage",
        "periodic_and_death_ally_shield",
        "random_attack_target",
        "take_damage_stacks_periodic_gold",
        "stored_hp_death_aoe",
        "takedown_stats",
        "target_pull",
    )
)
PROFILE_FIELDS = frozenset(
    (
        "identity",
        "equip_policy",
        "equipment_effects",
        "calculations",
        "curves",
        "ability_programs",
        "gameplay_effects",
        "chronos",
        "ownership",
        "source_refs",
    )
)


@dataclass(frozen=True)
class NativeArtifactSourceContext:
    stage: int | None = None
    round_in_stage: int | None = None
    phase: int | None = None
    phase_epoch: int | None = None
    world_time: float | None = None
    army_uid: int | None = None
    army_gold: float | None = None
    actual_pvp: bool | None = None
    combat_epoch: int | None = None

    def __post_init__(self):
        for name in (
            "stage",
            "round_in_stage",
            "phase",
            "phase_epoch",
            "army_uid",
            "combat_epoch",
        ):
            value = getattr(self, name)
            if value is not None:
                _integer(
                    value, name, minimum=1 if name in ("stage", "round_in_stage") else 0
                )
        for name in ("world_time", "army_gold"):
            value = getattr(self, name)
            if value is not None:
                _number(value, name, minimum=0)
        if self.actual_pvp is not None and type(self.actual_pvp) is not bool:
            raise ValueError("native artifact actual_pvp must be bool or unknown")

    @property
    def known_fields(self):
        return frozenset(
            name
            for name in self.__dataclass_fields__
            if getattr(self, name) is not None
        )


@dataclass(frozen=True)
class NativeArtifactProfile:
    raw: Mapping
    source_contract_fingerprint: str
    shared_curve_tables: Mapping | None = None
    constructor_defaults: Mapping | None = None
    shared_assets: Mapping | None = None
    model_geometry: Mapping | None = None

    def __post_init__(self):
        _keys(self.raw, PROFILE_FIELDS, "profile")
        if self.model_geometry is not None:
            _validate_geometry(self.model_geometry)
            object.__setattr__(self, "model_geometry", freeze_json(self.model_geometry))
        identity = self.raw["identity"]
        _keys(
            identity,
            (
                "id",
                "display_name",
                "native_package",
                "item_tags",
                "runtime_family",
                "effect_id",
            ),
            "identity",
        )
        _text(identity["id"], "id")
        family = _text(identity["runtime_family"], "runtime_family")
        if SUPPORTED_FAMILY_EFFECTS.get(family) != identity["effect_id"]:
            raise ValueError("native artifact identity/routing differs")
        _text(identity["display_name"], "display_name")
        if not _text(identity["native_package"], "native_package").startswith(
            "/Item_Shared/Item/"
        ):
            raise ValueError("native artifact native package differs")
        if not isinstance(identity["item_tags"], (list, tuple)) or any(
            type(t) is not str for t in identity["item_tags"]
        ):
            raise ValueError("native artifact item tags differ")
        if "Item.Equippable.Item.Artifact" not in identity["item_tags"]:
            raise ValueError("native artifact category tag missing")
        equip = self.raw["equip_policy"]
        _keys(
            equip, ("blocked_items", "item_slots_taken", "stack_limit"), "equip_policy"
        )
        _keys(equip["blocked_items"], ("serialized", "raw_value"), "blocked_items")
        for name in ("item_slots_taken", "stack_limit"):
            _keys(equip[name], ("serialized", "resolved_value"), name)
            if type(equip[name]["serialized"]) is not bool:
                raise ValueError("native artifact serialized presence differs")
            _integer(equip[name]["resolved_value"], name, minimum=1)
        blocked = equip["blocked_items"]
        if (
            type(blocked["serialized"]) is not bool
            or (
                blocked["serialized"]
                and not isinstance(blocked["raw_value"], (list, tuple))
            )
            or (not blocked["serialized"] and blocked["raw_value"] is not None)
        ):
            raise ValueError("native artifact blocked-items presence differs")
        if blocked["serialized"]:
            for ref in blocked["raw_value"]:
                _keys(ref, ("AssetPathName", "SubPathString"), "blocked item reference")
                path = _text(ref["AssetPathName"], "blocked item AssetPathName")
                if (
                    not path.startswith("/Item_Shared/Item/")
                    or "." not in path
                    or ref["SubPathString"] != ""
                ):
                    raise ValueError(
                        "native artifact blocked item soft reference differs"
                    )
        for name in (
            "curves",
            "ability_programs",
            "gameplay_effects",
            "chronos",
            "source_refs",
            "equipment_effects",
            "ownership",
        ):
            if not isinstance(self.raw[name], Mapping):
                raise ValueError(f"native artifact {name} must be an object")
        if not isinstance(self.raw["calculations"], (tuple, list)):
            raise ValueError("native artifact calculations must be an array")
        _keys(self.raw["ownership"], ("state_fields", "scope"), "ownership")
        _text(self.raw["ownership"]["scope"], "ownership scope")
        fields = self.raw["ownership"]["state_fields"]
        if (
            not isinstance(fields, (tuple, list))
            or any(type(x) is not str or not x for x in fields)
            or len(fields) != len(set(fields))
        ):
            raise ValueError("native artifact ownership fields differ")
        for package, witness in self.raw["source_refs"].items():
            _text(package, "source package")
            _keys(witness, ("sha256", "exports"), "source witness")
            _fingerprint(witness["sha256"])
            _integer(witness["exports"], "source exports", minimum=1)
        for table in self.raw["curves"].values():
            if not isinstance(table, Mapping):
                raise ValueError("native artifact curve table differs")
            for curve in table.values():
                validate_curve(curve)
        _fingerprint(self.source_contract_fingerprint)
        object.__setattr__(self, "raw", freeze_json(self.raw))
        if self.shared_curve_tables is not None:
            if not isinstance(self.shared_curve_tables, Mapping):
                raise ValueError("native artifact shared curve namespace differs")
            for table in self.shared_curve_tables.values():
                if not isinstance(table, Mapping):
                    raise ValueError("native artifact shared curve table differs")
                for curve in table.values():
                    validate_curve(curve)
            object.__setattr__(
                self, "shared_curve_tables", freeze_json(self.shared_curve_tables)
            )
        if self.constructor_defaults is not None:
            _validate_constructor_defaults(self.constructor_defaults)
            object.__setattr__(
                self, "constructor_defaults", freeze_json(self.constructor_defaults)
            )

    @property
    def assets(self):
        return MappingProxyType(
            {**(self.shared_assets or {}), **self.raw["gameplay_effects"]}
        )

    @property
    def id(self):
        return self.raw["identity"]["id"]

    @property
    def effect_id(self):
        return self.raw["identity"]["effect_id"]

    @property
    def runtime_family(self):
        return self.raw["identity"]["runtime_family"]

    @property
    def display_name(self):
        return self.raw["identity"]["display_name"]

    @property
    def native_package(self):
        return self.raw["identity"]["native_package"]

    @property
    def equip_policy(self):
        return self.raw["equip_policy"]

    @property
    def item_slots_taken(self):
        return self.raw["equip_policy"]["item_slots_taken"]["resolved_value"]

    @property
    def stack_limit(self):
        return self.raw["equip_policy"]["stack_limit"]["resolved_value"]

    @property
    def item_tags(self):
        return self.raw["identity"]["item_tags"]

    @property
    def blocked_item_ids(self):
        raw = self.raw["equip_policy"]["blocked_items"]["raw_value"] or ()
        return tuple(r["AssetPathName"].rsplit(".", 1)[-1] for r in raw)

    @property
    def context_needs(self):
        needs = set()

        def visit(value):
            if isinstance(value, Mapping):
                if value.get("ObjectName") == "Class'TFTStageMagnitude'":
                    needs.add("stage")
                if value.get("AttributeName") == "Gold":
                    needs.add("army_gold")
                for child in value.values():
                    visit(child)
            elif isinstance(value, tuple):
                for child in value:
                    visit(child)

        visit(self.raw["calculations"])
        visit(self.raw["gameplay_effects"])
        return frozenset(needs)

    @property
    def passive_stat_modifiers(self):
        return passive_stat_modifiers(self)


@dataclass(frozen=True)
class NativeArtifactCatalog:
    profiles: Mapping[str, NativeArtifactProfile]
    source_contract_fingerprint: str
    constructor_defaults: Mapping
    shared_assets: Mapping
    model_geometry: Mapping | None = None

    def __post_init__(self):
        if not isinstance(self.profiles, Mapping) or not self.profiles:
            raise ValueError("native artifact catalog profiles must be nonempty")
        _fingerprint(self.source_contract_fingerprint)
        if any(
            not isinstance(p, NativeArtifactProfile)
            or p.id != k
            or p.source_contract_fingerprint != self.source_contract_fingerprint
            for k, p in self.profiles.items()
        ):
            raise ValueError("native artifact catalog profiles differ")
        _validate_constructor_defaults(self.constructor_defaults)
        if self.model_geometry is not None:
            _validate_geometry(self.model_geometry)
            object.__setattr__(self, "model_geometry", freeze_json(self.model_geometry))
        object.__setattr__(self, "profiles", MappingProxyType(dict(self.profiles)))
        if not isinstance(self.shared_assets, Mapping):
            raise ValueError("native artifact shared assets must be an object")
        for package, body in self.shared_assets.items():
            _text(package, "shared package")
            if (
                not isinstance(body, (tuple, list))
                or not body
                or any(not isinstance(e, Mapping) for e in body)
            ):
                raise ValueError("native artifact shared asset body differs")
        object.__setattr__(self, "shared_assets", freeze_json(self.shared_assets))
        shared = self.curve_tables
        object.__setattr__(
            self,
            "profiles",
            MappingProxyType(
                {
                    k: replace(
                        p,
                        shared_curve_tables=shared,
                        constructor_defaults=self.constructor_defaults,
                        shared_assets=self.shared_assets,
                        model_geometry=self.model_geometry,
                    )
                    for k, p in self.profiles.items()
                }
            ),
        )
        object.__setattr__(
            self, "constructor_defaults", freeze_json(self.constructor_defaults)
        )

    @property
    def items(self):
        return self.profiles

    @property
    def curve_tables(self):
        tables = {}
        for profile in self.profiles.values():
            for package, rows in profile.raw["curves"].items():
                if package in tables and tables[package] != rows:
                    raise ValueError("native artifact conflicting shared curve source")
                tables[package] = rows
        for package, body in self.shared_assets.items():
            for export in body:
                if export.get("Type") == "CurveTable":
                    rows = export["Rows"]
                    if package in tables and tables[package] != rows:
                        raise ValueError(
                            "native artifact conflicting shared curve source"
                        )
                    for curve in rows.values():
                        validate_curve(curve)
                    tables[package] = rows
        return MappingProxyType(tables)


def _validate_constructor_defaults(raw):
    _keys(
        raw,
        (
            "ItemSlotsTaken",
            "StackLimit",
            "gameplay_effect",
            "calculation_attributes",
            "character_attributes",
            "item_attributes",
            "effect_components",
        ),
        "constructor defaults",
    )
    for name in ("ItemSlotsTaken", "StackLimit"):
        _integer(raw[name], name, minimum=1)
    _keys(raw["item_attributes"], ("Stack", "Stack2"), "fresh item attributes")
    for name, value in raw["item_attributes"].items():
        _number(value, "fresh item " + name)
    _keys(raw["effect_components"], ("execute",), "effect component defaults")
    execute = raw["effect_components"]["execute"]
    optional_execute = {"damage_source", "damage_crit_condition", "damage_tags"}
    _keys(
        execute,
        {"apply_damage"} | (set(execute) & optional_execute),
        "execute defaults",
    )
    if set(execute) & optional_execute:
        if not optional_execute <= set(execute):
            raise ValueError("native execute defaults are partial")
        if execute["damage_source"] is not None:
            _text(execute["damage_source"], "execute source tag")
        if execute["damage_crit_condition"] is not None:
            _text(execute["damage_crit_condition"], "execute crit condition")
        if not isinstance(execute["damage_tags"], (list, tuple)):
            raise ValueError("native execute default tag container differs")
        for tag in execute["damage_tags"]:
            _text(tag, "execute default tag")
    if type(raw["effect_components"]["execute"]["apply_damage"]) is not bool:
        raise ValueError("native execute apply_damage default must be bool")
    if (
        not isinstance(raw["calculation_attributes"], Mapping)
        or not raw["calculation_attributes"]
    ):
        raise ValueError("native artifact calculation constructor defaults missing")
    for name, value in raw["calculation_attributes"].items():
        _text(name, "calculation attribute")
        _number(value, "calculation attribute default")
    _keys(
        raw["character_attributes"],
        ("MovementSpeed",),
        "character constructor defaults",
    )
    if (
        _number(
            raw["character_attributes"]["MovementSpeed"],
            "movement normalization basis",
            minimum=0,
        )
        == 0
    ):
        raise ValueError(
            "native artifact movement normalization basis must be positive"
        )
    effect = raw["gameplay_effect"]
    _keys(
        effect,
        (
            "duration_policy",
            "magnitude_calculation_type",
            "scalable_float",
            "set_by_caller",
            *[
                key
                for key in (
                    "effect_tag_containers",
                    "ongoing_tag_requirements",
                    "application_tag_requirements",
                    "removal_tag_requirements",
                )
                if key in effect
            ],
        ),
        "effect constructor defaults",
    )
    if effect["duration_policy"] not in (
        "EGameplayEffectDurationType::Instant",
        "EGameplayEffectDurationType::Infinite",
        "EGameplayEffectDurationType::HasDuration",
    ):
        raise ValueError("native artifact duration policy default differs")
    if (
        effect["magnitude_calculation_type"]
        != "EGameplayEffectMagnitudeCalculation::ScalableFloat"
    ):
        raise ValueError("native artifact magnitude constructor type differs")
    scalable = effect["scalable_float"]
    _keys(scalable, ("Value", "Curve"), "scalable constructor defaults")
    _number(scalable["Value"], "scalable constructor Value")
    _keys(scalable["Curve"], ("CurveTable", "RowName"), "curve constructor defaults")
    if (
        scalable["Curve"]["CurveTable"] is not None
        or scalable["Curve"]["RowName"] != "None"
    ):
        raise ValueError("native artifact empty curve constructor differs")
    for field, keys in (
        (
            "effect_tag_containers",
            ("InheritableGameplayEffectTags", "InheritableOwnedTagsContainer"),
        ),
        ("ongoing_tag_requirements", ("RequireTags", "IgnoreTags")),
        ("application_tag_requirements", ("RequireTags", "IgnoreTags")),
        ("removal_tag_requirements", ("RequireTags", "IgnoreTags")),
    ):
        if field not in effect:
            continue
        _keys(effect[field], keys, field)
        for tags in effect[field].values():
            if not isinstance(tags, (list, tuple)):
                raise ValueError("native constructor tag container differs")
            for tag in tags:
                _text(tag, "constructor tag")
    caller = effect["set_by_caller"]
    _keys(caller, ("DataName", "DataTag"), "caller constructor defaults")
    _keys(caller["DataTag"], ("TagName",), "caller tag constructor defaults")
    if caller["DataName"] != "None" or caller["DataTag"]["TagName"] != "None":
        raise ValueError("native artifact caller constructor differs")


def parse_artifact_catalog(raw):
    _keys(
        raw,
        (
            "schema_version",
            "source_contract_fingerprint",
            "constructor_defaults",
            "shared_assets",
            "items",
            *(["model_geometry"] if "model_geometry" in raw else []),
        ),
        "catalog",
    )
    if type(raw["schema_version"]) is not int or raw["schema_version"] != 1:
        raise ValueError("native artifact schema_version differs")
    if not isinstance(raw["items"], Mapping) or not raw["items"]:
        raise ValueError("native artifact item map must be nonempty")
    fingerprint = _fingerprint(raw["source_contract_fingerprint"])
    return NativeArtifactCatalog(
        {k: NativeArtifactProfile(v, fingerprint) for k, v in raw["items"].items()},
        fingerprint,
        raw["constructor_defaults"],
        raw["shared_assets"],
        raw.get("model_geometry"),
    )


def validate_curve(curve):
    if (
        not isinstance(curve, Mapping)
        or "Keys" not in curve
        or not isinstance(curve["Keys"], (list, tuple))
        or not curve["Keys"]
    ):
        raise ValueError("native artifact curve keys differ")
    times = []
    for key in curve["Keys"]:
        if not isinstance(key, Mapping) or "Time" not in key or "Value" not in key:
            raise ValueError("native artifact curve key differs")
        times.append(_number(key["Time"], "curve time"))
        _number(key["Value"], "curve value")
    if times != sorted(set(times)):
        raise ValueError("native artifact curve times must increase")
    if curve.get("InterpMode") not in (
        "ERichCurveInterpMode::RCIM_Constant",
        "ERichCurveInterpMode::RCIM_Linear",
    ):
        raise ValueError("native artifact unsupported curve interpolation")


def evaluate_curve(curve, x):
    validate_curve(curve)
    points = curve["Keys"]
    values = {k["Value"] for k in points}
    if len(values) == 1:
        return float(next(iter(values)))
    if x is None:
        raise UnknownArtifactContext("native artifact variable curve input is unknown")
    x = _number(x, "curve input")
    if x <= points[0]["Time"]:
        return float(points[0]["Value"])
    if x >= points[-1]["Time"]:
        return float(points[-1]["Value"])
    for left, right in zip(points, points[1:], strict=False):
        if left["Time"] <= x < right["Time"]:
            if curve["InterpMode"].endswith("RCIM_Constant"):
                return float(left["Value"])
            return float(
                left["Value"]
                + (right["Value"] - left["Value"])
                * (x - left["Time"])
                / (right["Time"] - left["Time"])
            )
    raise ValueError("native artifact curve bracket differs")


def _package(ref):
    if ref is None:
        return None
    path = ref.get("ObjectPath") or ref.get("AssetPathName")
    return path.split(".", 1)[0] if path else None


def _curve_lookup(profile, ref, row, x, curve_tables=None):
    if ref is None or row == "None":
        return None
    package = _package(ref)
    try:
        tables = profile.raw["curves"]
        if package not in tables and curve_tables is not None:
            tables = curve_tables
        curve = tables[package][row]
    except KeyError as exc:
        raise UnknownArtifactContext(
            f"native artifact external curve unavailable: {package}:{row}"
        ) from exc
    return evaluate_curve(curve, x)


def _scalable(profile, raw, x, curve_tables=None):
    _number(raw["Value"], "scalable float")
    if raw.get("RegistryType", {}).get("Name", "None") != "None":
        raise UnknownArtifactContext(
            "native artifact external registry value unavailable"
        )
    curve = raw["Curve"]
    value = _curve_lookup(
        profile, curve["CurveTable"], curve["RowName"], x, curve_tables
    )
    return float(raw["Value"]) if value is None else float(raw["Value"]) * value


def _attribute(attributes, owner, name):
    key = f"{owner}.{name}"
    if key not in attributes:
        raise UnknownArtifactContext(f"native artifact capture unavailable: {key}")
    return _number(attributes[key], key)


def evaluate_magnitude(
    profile,
    magnitude,
    attributes,
    context,
    *,
    level=None,
    set_by_caller=None,
    custom_calculations=None,
    curve_tables=None,
):
    """Evaluate only the selected native branch; never invent a missing capture."""
    if curve_tables is None:
        curve_tables = profile.shared_curve_tables
    kind = magnitude["MagnitudeCalculationType"]
    if kind == "EGameplayEffectMagnitudeCalculation::ScalableFloat":
        return _scalable(
            profile, magnitude["ScalableFloatMagnitude"], level, curve_tables
        )
    if kind == "EGameplayEffectMagnitudeCalculation::SetByCaller":
        raw = magnitude["SetByCallerMagnitude"]
        key = (
            raw["DataTag"]["TagName"]
            if raw["DataTag"]["TagName"] != "None"
            else raw["DataName"]
        )
        if set_by_caller is None or key not in set_by_caller:
            raise UnknownArtifactContext(
                f"native artifact set-by-caller unavailable: {key}"
            )
        return _number(set_by_caller[key], key)
    if kind == "EGameplayEffectMagnitudeCalculation::AttributeBased":
        raw = magnitude["AttributeBasedMagnitude"]
        capture = raw["BackingAttribute"]
        name = capture["AttributeToCapture"]["AttributeName"]
        owner = capture["AttributeSource"].rsplit("::", 1)[-1]
        if name == "Gold" and owner == "Source" and context.army_gold is not None:
            base = float(context.army_gold)
        else:
            base = _attribute(attributes, owner, name)
        if (
            raw["AttributeCalculationType"]
            != "EAttributeBasedFloatCalculationType::AttributeMagnitude"
        ):
            raise UnknownArtifactContext(
                "native artifact non-magnitude attribute calculation needs explicit capture adapter"
            )
        curve_value = _curve_lookup(
            profile,
            raw["AttributeCurve"]["CurveTable"],
            raw["AttributeCurve"]["RowName"],
            base,
            curve_tables,
        )
        if curve_value is not None:
            base = curve_value
    elif kind == "EGameplayEffectMagnitudeCalculation::CustomCalculationClass":
        raw = magnitude["CustomMagnitude"]
        ref = raw["CalculationClassMagnitude"]
        name = ref["ObjectName"] if ref else ""
        if name == "Class'TFTStageMagnitude'":
            if context.stage is None:
                raise UnknownArtifactContext("native artifact source stage unknown")
            base = float(context.stage)
        else:
            key = _package(ref) or name
            if custom_calculations is not None and key in custom_calculations:
                base = _number(
                    custom_calculations[key](profile, attributes, context),
                    "custom result",
                )
            else:
                base = _native_custom_calculation(profile, key, attributes, context)
    else:
        raise ValueError("native artifact magnitude type differs")
    coefficient = _scalable(profile, raw["Coefficient"], level, curve_tables)
    before = _scalable(profile, raw["PreMultiplyAdditiveValue"], level, curve_tables)
    after = _scalable(profile, raw["PostMultiplyAdditiveValue"], level, curve_tables)
    result = coefficient * (base + before) + after
    if "FinalLookupCurve" in raw:
        curve = raw["FinalLookupCurve"]
        lookup = _curve_lookup(
            profile, curve["CurveTable"], curve["RowName"], result, curve_tables
        )
        if lookup is not None:
            result = lookup
    return _number(result, "magnitude result")


@dataclass(frozen=True)
class NativeModifier:
    effect_package: str
    attribute: str
    operation: str
    channel: str
    magnitude: Mapping
    attribute_owner: str | None = None


@dataclass(frozen=True)
class EvaluatedNativeModifier:
    effect_package: str
    attribute: str
    operation: str
    channel: str
    value: float
    attribute_owner: str | None = None


@dataclass(frozen=True)
class NativeArtifactLiveModifier:
    """Exact authored live magnitude; a bounded adapter supplies current captures."""

    profile: NativeArtifactProfile
    effect_package: str
    attribute: str
    operation: str
    channel: str | int
    magnitude: Mapping
    source_item_instance_uid: int
    attribute_owner: str
    level: float | None = None
    set_by_caller: Mapping | None = None
    qualified: bool = True

    def __post_init__(self):
        from engine.native_stats import NativeStatModifier

        if not isinstance(self.profile, NativeArtifactProfile):
            raise ValueError("native live modifier profile is not typed")
        _integer(self.source_item_instance_uid, "source item instance UID")
        _text(self.attribute_owner, "live modifier attribute owner")
        NativeStatModifier(
            self.attribute,
            self.operation,
            self.channel,
            0,
            qualified=self.qualified,
            attribute_owner=self.attribute_owner,
        )
        magnitude = freeze_json(self.magnitude)
        if (
            magnitude.get("MagnitudeCalculationType")
            != "EGameplayEffectMagnitudeCalculation::AttributeBased"
        ):
            raise ValueError("native live modifier is not AttributeBased")
        capture = magnitude["AttributeBasedMagnitude"]["BackingAttribute"]
        if capture.get("bSnapshot") is not False:
            raise ValueError("native live modifier requires explicit bSnapshot False")
        attribute_owner(capture["AttributeToCapture"])
        rows = effect_root(self.profile, self.effect_package)["Properties"].get(
            "Modifiers", ()
        )
        if not any(
            raw["Attribute"]["AttributeName"] == self.attribute
            and attribute_owner(raw["Attribute"]) == self.attribute_owner
            and raw["ModifierOp"] == self.operation
            and raw["EvaluationChannelSettings"]["Channel"] == self.channel
            and raw["ModifierMagnitude"] == magnitude
            for raw in rows
        ):
            raise ValueError("native live modifier is not bound to its authored row")
        if self.level is not None:
            _number(self.level, "live modifier level")
        if self.set_by_caller is not None:
            object.__setattr__(self, "set_by_caller", freeze_json(self.set_by_caller))
        object.__setattr__(self, "magnitude", magnitude)

    @property
    def raw_magnitude(self):
        return self.magnitude

    @property
    def capture_metadata(self):
        return self.magnitude["AttributeBasedMagnitude"]["BackingAttribute"]


def attribute_owner(attribute):
    ref = attribute.get("AttributeOwner")
    if not isinstance(ref, Mapping) or type(ref.get("ObjectName")) is not str:
        raise UnknownArtifactContext("native artifact attribute owner unavailable")
    name = ref["ObjectName"]
    if not name.startswith("Class'") or not name.endswith("'"):
        raise UnknownArtifactContext("native artifact attribute owner is unsupported")
    return name[len("Class'") : -1]


def calculation_modifiers(profile):
    """DA calculation prepass, with source operator/channel order preserved."""
    return tuple(
        NativeModifier(
            profile.raw["identity"]["native_package"],
            raw["Attribute"]["AttributeName"],
            raw["ModifierOp"],
            raw["EvaluationChannelSettings"]["Channel"],
            raw["ModifierMagnitude"],
            attribute_owner(raw["Attribute"]),
        )
        for component in profile.raw["calculations"]
        for raw in component.get("Properties", {}).get("Calculations", ())
    )


def evaluate_calculation_contributions(profile, attributes, context, **kwargs):
    return tuple(
        EvaluatedNativeModifier(
            m.effect_package,
            m.attribute,
            m.operation,
            m.channel,
            evaluate_magnitude(profile, m.magnitude, attributes, context, **kwargs),
            m.attribute_owner,
        )
        for m in calculation_modifiers(profile)
    )


def _native_math_expression(expression, variables):
    token = expression["Token"]
    if token in ("EX_DoubleConst", "EX_FloatConst", "EX_IntConst"):
        return _number(expression["Value"], "native expression constant")
    if token in ("EX_LocalVariable", "EX_LocalOutVariable"):
        name = expression["Variable"]["Property"]["Name"]
        if name not in variables:
            raise UnknownArtifactContext(
                f"native artifact expression local unavailable: {name}"
            )
        return _number(variables[name], name)
    if token == "EX_Cast":
        return _native_math_expression(expression["Target"], variables)
    if token in ("EX_FinalFunction", "EX_CallMath"):
        function = expression["Function"]["ObjectName"].split(":")[-1].rstrip("'")
        args = [_native_math_expression(v, variables) for v in expression["Parameters"]]
        unary = {"Conv_FloatToDouble", "Conv_DoubleToFloat"}
        if function in unary and len(args) == 1:
            return args[0]
        if len(args) == 2:
            a, b = args
            if function in ("Add_DoubleDouble", "Add_FloatFloat"):
                return a + b
            if function in ("Subtract_DoubleDouble", "Subtract_FloatFloat"):
                return a - b
            if function in ("Multiply_DoubleDouble", "Multiply_FloatFloat"):
                return a * b
            if function in ("Divide_DoubleDouble", "Divide_FloatFloat"):
                if b == 0:
                    raise UnknownArtifactContext(
                        "native artifact expression denominator is zero"
                    )
                return a / b
            if function == "FMax":
                return max(a, b)
            if function == "FMin":
                return min(a, b)
    raise UnknownArtifactContext(
        "native artifact expression needs unsupported native function"
    )


def curve_value(profile, row_name, *, x=None):
    matches = [
        table[row_name] for table in profile.raw["curves"].values() if row_name in table
    ]
    if len(matches) != 1:
        raise UnknownArtifactContext(
            f"native artifact curve row is not unique: {row_name}"
        )
    return evaluate_curve(matches[0], x)


def effect_package(profile, short_name):
    """Resolve one actual retained GE identity, never a guessed name fallback."""
    if short_name in profile.assets:
        return short_name
    matches = [p for p in profile.assets if p.rsplit("/", 1)[-1] == short_name]
    if len(matches) != 1:
        raise UnknownArtifactContext(
            f"native artifact effect identity unavailable: {short_name}"
        )
    return matches[0]


def effect_root(profile, package):
    package = effect_package(profile, package)
    roots = [e for e in profile.assets[package] if e["Name"].startswith("Default__GE_")]
    if len(roots) != 1:
        raise ValueError("native artifact effect root differs")
    return roots[0]


def _partial_duration_magnitude(profile, magnitude):
    """Resolve only native fields whose actual constructor writes are bound."""
    if not isinstance(magnitude, Mapping) or profile.constructor_defaults is None:
        raise UnknownArtifactContext(
            "native artifact duration constructor context unknown"
        )
    defaults = profile.constructor_defaults["gameplay_effect"]
    kind = magnitude.get(
        "MagnitudeCalculationType", defaults["magnitude_calculation_type"]
    )
    if kind == "EGameplayEffectMagnitudeCalculation::ScalableFloat":
        explicit = magnitude.get("ScalableFloatMagnitude", {})
        if not isinstance(explicit, Mapping):
            raise ValueError("native artifact scalable duration differs")
        base = thaw_json(defaults["scalable_float"])
        base.update(thaw_json(explicit))
        if "Curve" in explicit:
            curve = thaw_json(defaults["scalable_float"]["Curve"])
            curve.update(thaw_json(explicit["Curve"]))
            base["Curve"] = curve
        return {"MagnitudeCalculationType": kind, "ScalableFloatMagnitude": base}
    if kind == "EGameplayEffectMagnitudeCalculation::SetByCaller":
        explicit = magnitude.get("SetByCallerMagnitude", {})
        if not isinstance(explicit, Mapping):
            raise ValueError("native artifact caller duration differs")
        base = thaw_json(defaults["set_by_caller"])
        base.update(thaw_json(explicit))
        if "DataTag" in explicit:
            tag = thaw_json(defaults["set_by_caller"]["DataTag"])
            tag.update(thaw_json(explicit["DataTag"]))
            base["DataTag"] = tag
        return {"MagnitudeCalculationType": kind, "SetByCallerMagnitude": base}
    # Complete non-default branches are supported by the regular evaluator;
    # missing AttributeBased/Custom constructor fields are not invented here.
    branch_name = {
        "EGameplayEffectMagnitudeCalculation::AttributeBased": "AttributeBasedMagnitude",
        "EGameplayEffectMagnitudeCalculation::CustomCalculationClass": "CustomMagnitude",
    }.get(kind)
    if branch_name is None or branch_name not in magnitude:
        raise UnknownArtifactContext(
            "native artifact duration magnitude branch is unsupported"
        )
    required = {"Coefficient", "PreMultiplyAdditiveValue", "PostMultiplyAdditiveValue"}
    required |= (
        {"BackingAttribute", "AttributeCurve", "AttributeCalculationType"}
        if branch_name == "AttributeBasedMagnitude"
        else {"CalculationClassMagnitude", "FinalLookupCurve"}
    )
    if not required <= set(magnitude[branch_name]):
        raise UnknownArtifactContext(
            "native artifact partial AttributeBased/Custom constructor is unbound"
        )
    return magnitude


@dataclass(frozen=True)
class NativeEffectLifetime:
    policy: str
    duration: float | None
    serialized_max_duration: float | None


def effect_lifetime(profile, package, attributes, context, **kwargs):
    package = effect_package(profile, package)
    root = effect_root(profile, package)
    props = root.get("Properties", {})
    needs_defaults = (
        "DurationPolicy" not in props
        or props.get("DurationPolicy") == "EGameplayEffectDurationType::HasDuration"
    )
    if needs_defaults:
        cls = next(
            e for e in profile.assets[package] if e["Type"] == "BlueprintGeneratedClass"
        )
        if root.get("Template") is not None or cls.get("SuperStruct") != {
            "ObjectName": "Class'TFTGameplayEffect'",
            "ObjectPath": "/Script/TFTAbility",
        }:
            raise UnknownArtifactContext(
                "native artifact duration inheritance is not source-bound"
            )
        if profile.constructor_defaults is None:
            raise UnknownArtifactContext("native artifact effect defaults unavailable")
    policy = props.get("DurationPolicy")
    if policy is None:
        policy = profile.constructor_defaults["gameplay_effect"]["duration_policy"]
    if policy == "EGameplayEffectDurationType::Instant":
        return NativeEffectLifetime(policy, None, None)
    if policy == "EGameplayEffectDurationType::Infinite":
        return NativeEffectLifetime(policy, None, None)
    if policy != "EGameplayEffectDurationType::HasDuration":
        raise ValueError("native artifact effect duration policy differs")
    if "DurationMagnitude" not in props:
        raise UnknownArtifactContext("native artifact duration magnitude unavailable")
    duration = evaluate_magnitude(
        profile,
        _partial_duration_magnitude(profile, props["DurationMagnitude"]),
        attributes,
        context,
        **kwargs,
    )
    maximum = None
    if "MaxDurationMagnitude" in props:
        maximum = evaluate_magnitude(
            profile,
            _partial_duration_magnitude(profile, props["MaxDurationMagnitude"]),
            attributes,
            context,
            **kwargs,
        )
    return NativeEffectLifetime(policy, duration, maximum)


def _native_custom_calculation(profile, package, attributes, context):
    if package not in profile.raw["ability_programs"]:
        raise UnknownArtifactContext(
            f"native artifact custom calculation unavailable: {package}"
        )
    if package.rsplit("/", 1)[-1] != "MMC_HellfireHatchet_AttackSpeed":
        raise UnknownArtifactContext(
            f"native artifact custom calculation needs runtime captures: {package}"
        )
    body = profile.raw["ability_programs"][package]
    cdo = next(e for e in body if e["Name"].startswith("Default__"))
    captures = cdo["Properties"]["RelevantAttributesToCapture"]
    values = {}
    for capture in captures:
        name = capture["AttributeToCapture"]["AttributeName"]
        owner = capture["AttributeSource"].rsplit("::", 1)[-1]
        values[name] = _attribute(attributes, owner, name)
    maximum = values["HealthMax"]
    ratio = values["Health"] / maximum if maximum != 0 else 0.0  # native SafeDivide
    function = next(e for e in body if e["Name"] == "CalculateBaseMagnitude")
    assignment = next(
        s
        for s in function["ScriptBytecode"]
        if s["Token"] == "EX_Let"
        and s["Variable"].get("Variable", {}).get("Property", {}).get("Name")
        == "K2Node_MathExpression_ReturnValue"
    )
    variables = {
        "CallFunc_SafeDivide_ReturnValue": ratio,
        "MissingHealthInterval": curve_value(profile, "MissingHealthInterval"),
        "AttackSpeedPerMissingHealthPercent": curve_value(
            profile, "AttackSpeedPerMissingHealthPercent"
        ),
    }
    return _number(
        _native_math_expression(assignment["Expression"], variables),
        "custom calculation result",
    )


def passive_stat_modifiers(profile):
    result = []
    for entry in profile.raw["equipment_effects"]["effects"]:
        package = _package(entry["Effect"])
        if package not in profile.raw["gameplay_effects"]:
            raise UnknownArtifactContext(
                f"native artifact initial effect unavailable: {package}"
            )
        root = next(
            e for e in profile.assets[package] if e["Name"].startswith("Default__")
        )
        # Authored phase restrictions (including delayed Talisman activation)
        # belong to runtime, rather than unconditional equipment preview stats.
        if any(
            e.get("Type") == "TFTRestrictToPhaseGameplayEffectComponent"
            for e in profile.assets[package]
        ):
            continue
        for raw in root.get("Properties", {}).get("Modifiers", ()):
            result.append(
                NativeModifier(
                    package,
                    raw["Attribute"]["AttributeName"],
                    raw["ModifierOp"],
                    raw["EvaluationChannelSettings"]["Channel"],
                    raw["ModifierMagnitude"],
                    attribute_owner(raw["Attribute"]),
                )
            )
    return tuple(result)


def evaluate_stat_contributions(profile, attributes, context, **kwargs):
    return tuple(
        EvaluatedNativeModifier(
            m.effect_package,
            m.attribute,
            m.operation,
            m.channel,
            evaluate_magnitude(profile, m.magnitude, attributes, context, **kwargs),
            m.attribute_owner,
        )
        for m in passive_stat_modifiers(profile)
    )


def resolve_native_crit(
    packet_tags,
    *,
    can_spell_crit,
    chance,
    draw=None,
    spec_tags=(),
):
    """Native positive-condition resolver. None/Never are not unconditional vetoes."""
    for values in (packet_tags, spec_tags):
        if not isinstance(values, (set, frozenset, tuple, list)) or any(
            type(t) is not str for t in values
        ):
            raise ValueError("native artifact crit tags differ")
    if type(can_spell_crit) is not bool:
        raise ValueError("native artifact crit flags differ")
    chance = _number(chance, "crit chance")

    def matches(tags, required):
        return any(t == required or t.startswith(required + ".") for t in tags)

    crit = matches(packet_tags, "Damage.CritCondition.Always")
    should_roll = not crit and (
        matches(packet_tags, "Damage.CritCondition.RollAlways")
        or (
            matches(packet_tags, "Damage.CritCondition.RollIfCanSpellCrit")
            and can_spell_crit
        )
    )
    if should_roll:
        if draw is None:
            raise UnknownArtifactContext("native artifact crit draw unavailable")
        crit = chance > _number(draw(), "crit draw")
    return crit or (
        matches(packet_tags, "Damage.CritCondition.PassInCritResult")
        and matches(spec_tags, "Damage.CritCondition.PassInCritResult")
    )


def ability_properties(profile, package=None):
    """Resolve the actual serialized property bag over the generated CDO."""
    candidates = [
        p
        for p, body in profile.raw["ability_programs"].items()
        if any(e["Name"].startswith("Default__GA_") for e in body)
    ]
    if package is None:
        if len(candidates) != 1:
            raise UnknownArtifactContext(
                "native artifact ability identity is not unique"
            )
        package = candidates[0]
    if package not in candidates:
        raise UnknownArtifactContext("native artifact ability is unavailable")
    body = profile.raw["ability_programs"][package]
    root = next(e for e in body if e["Name"].startswith("Default__GA_"))
    values = dict(root.get("Properties", {}))
    for entry in profile.raw["equipment_effects"]["data_subobjects"]:
        if entry["Type"] != "TFTGameplayAbilityRef":
            continue
        props = entry.get("Properties", {})
        if _package(props.get("Ability")) != package:
            continue
        bag = props.get("Parameters")
        overrides = props.get("ParameterOverrides", ())
        if not bag:
            if overrides:
                raise UnknownArtifactContext(
                    "native artifact parameter overrides are unbound"
                )
            continue
        if bag.get("ValuesFullyConsumed") is not True:
            raise UnknownArtifactContext(
                "native artifact parameter values are incomplete"
            )
        descriptors = bag["PropertyDescs"]
        by_id = {d["ID"]: d["Name"] for d in descriptors}
        if any(key not in by_id for key in overrides):
            raise UnknownArtifactContext(
                "native artifact override descriptor is missing"
            )
        for key in overrides:
            name = by_id[key]
            if name not in bag["Values"]:
                raise UnknownArtifactContext(
                    "native artifact override value is missing"
                )
            values[name] = bag["Values"][name]
    return freeze_json(values)


def ability_value(profile, name, *, package=None, level=None):
    values = ability_properties(profile, package)
    curve = values.get(name + "_CT")
    if isinstance(curve, Mapping) and curve.get("CurveTable") is not None:
        result = _curve_lookup(
            profile,
            curve["CurveTable"],
            curve["RowName"],
            level,
            profile.shared_curve_tables,
        )
        if result is not None:
            return result
    if name not in values:
        raise UnknownArtifactContext(
            f"native artifact ability value unavailable: {name}"
        )
    return _number(values[name], name)


def effect_tag_channels(profile, package):
    """Actual explicit definition channels, or source-bound constructor empties.

    Missing/inherited/component-overridden metadata stays None. It must never
    become a guessed empty set merely to permit an immunity query.
    """
    package = effect_package(profile, package)
    body = profile.assets[package]
    root = effect_root(profile, package)
    props = root.get("Properties", {})
    defaults = (
        (profile.constructor_defaults or {})
        .get("gameplay_effect", {})
        .get("effect_tag_containers", {})
    )
    classes = [e for e in body if e.get("Type") == "BlueprintGeneratedClass"]
    direct = (
        len(classes) == 1
        and root.get("Template") is None
        and classes[0].get("SuperStruct")
        in (
            {
                "ObjectName": "Class'TFTGameplayEffect'",
                "ObjectPath": "/Script/TFTAbility",
            },
            {
                "ObjectName": "Class'GameplayEffect'",
                "ObjectPath": "/Script/GameplayAbilities",
            },
        )
    )

    def resolve(name, component_type):
        container = props.get(name)
        if container is not None:
            if not isinstance(container, Mapping):
                raise ValueError("native effect tag container differs")
            if "CombinedTags" in container:
                tags = container["CombinedTags"]
                if not isinstance(tags, (tuple, list)) or any(
                    type(tag) is not str or not tag for tag in tags
                ):
                    raise ValueError("native effect explicit tags differ")
                return tuple(tags)
            if container.get("Added") or container.get("Removed"):
                return None
        if (
            not direct
            or name not in defaults
            or any(e.get("Type") == component_type for e in body)
        ):
            return None
        tags = defaults[name]
        if not isinstance(tags, (tuple, list)) or any(
            type(tag) is not str or not tag for tag in tags
        ):
            raise ValueError("native effect constructor tag default differs")
        return tuple(tags)

    return (
        resolve("InheritableGameplayEffectTags", "AssetTagsGameplayEffectComponent"),
        resolve("InheritableOwnedTagsContainer", "TargetTagsGameplayEffectComponent"),
    )


def effect_modifiers(
    profile, package, attributes, context, *, level=None, set_by_caller=None
):
    package = effect_package(profile, package)
    root = effect_root(profile, package)
    return tuple(
        EvaluatedNativeModifier(
            package,
            raw["Attribute"]["AttributeName"],
            raw["ModifierOp"],
            raw["EvaluationChannelSettings"]["Channel"],
            evaluate_magnitude(
                profile,
                raw["ModifierMagnitude"],
                attributes,
                context,
                level=level,
                set_by_caller=set_by_caller,
            ),
            attribute_owner(raw["Attribute"]),
        )
        for raw in root.get("Properties", {}).get("Modifiers", ())
    )


@dataclass(frozen=True)
class NativeArtifactActor:
    original_object: object
    combat_uid: int
    generation: int
    owned_uid: int | None
    army_uid: int
    alive: bool
    targetable: bool
    is_hero: bool
    is_summon: bool
    location: str
    position: object
    attributes: Mapping
    tags: frozenset[str]
    identity_scope: str | None = None

    def __post_init__(self):
        for name in ("combat_uid", "generation", "army_uid"):
            _integer(getattr(self, name), name)
        if self.owned_uid is not None:
            _integer(self.owned_uid, "owned_uid")
        if self.identity_scope not in (None, "owned", "combat"):
            raise ValueError("native artifact actor identity scope differs")
        if (self.identity_scope == "owned" and self.owned_uid is None) or (
            self.identity_scope == "combat" and self.owned_uid is not None
        ):
            raise ValueError("native artifact actor identity scope conflicts")
        if self.original_object is None:
            raise ValueError("native artifact actor original is missing")
        for name in ("alive", "targetable", "is_hero", "is_summon"):
            if type(getattr(self, name)) is not bool:
                raise ValueError("native artifact actor flags must be bool")
        _text(self.location, "location")
        if not isinstance(self.attributes, Mapping):
            raise ValueError("native artifact actor attributes must be an object")
        for key, value in self.attributes.items():
            _text(key, "attribute")
            _number(value, key)
        if not isinstance(self.tags, frozenset) or any(
            type(t) is not str or not t for t in self.tags
        ):
            raise ValueError("native artifact actor tags must be explicit")
        object.__setattr__(self, "attributes", freeze_json(self.attributes))


@dataclass(frozen=True)
class NativeArtifactCommand:
    kind: str
    command_uid: str
    item_instance_uid: int
    holder_combat_uid: int
    holder_original_object: object
    holder_generation: int
    combat_epoch: int
    target_combat_uid: int | None
    target_original_object: object | None
    payload: Mapping
    authority_event: object | None = None
    amount_resolver: object | None = None
    arrival_callback: object | None = None
    on_target_invalid: object | None = None

    def __post_init__(self):
        if self.amount_resolver is not None and not callable(self.amount_resolver):
            raise ValueError("native artifact command amount resolver must be callable")
        for callback in (self.arrival_callback, self.on_target_invalid):
            if callback is not None and not callable(callback):
                raise ValueError("native artifact projectile callback must be callable")
        _text(self.kind, "command kind")
        _text(self.command_uid, "command UID")
        for name in (
            "item_instance_uid",
            "holder_combat_uid",
            "holder_generation",
            "combat_epoch",
        ):
            _integer(getattr(self, name), name)
        if self.target_combat_uid is not None:
            _integer(self.target_combat_uid, "target_combat_uid")
        if (self.target_combat_uid is None) != (self.target_original_object is None):
            raise ValueError("native artifact command target identity is partial")
        object.__setattr__(self, "payload", freeze_json(self.payload))


class NativeArtifactRuntime:
    """Physical-item programs over original-actor primitive ports.

    The port supplies actual actor snapshots and synchronous shared-core mutation.
    Neither an integer UID nor a copied event authenticates an application.
    """

    def __init__(self, sim, catalog, instance_views, port):
        from engine.native_artifact_ownership import ArtifactCombatView

        if not isinstance(catalog, NativeArtifactCatalog):
            raise ValueError("native artifact runtime catalog is not typed")
        required = (
            "actor",
            "actor_for_owned_uid",
            "execute",
            "query",
            "schedule_at",
            "cancel",
            "random",
            "randint",
        )
        if any(not callable(getattr(port, name, None)) for name in required):
            raise ValueError("native artifact primitive port is incomplete")
        views = tuple(instance_views)
        if any(not isinstance(v, ArtifactCombatView) for v in views):
            raise ValueError("native artifact runtime views are not typed")
        ids = [v.instance.instance_uid for v in views]
        if len(ids) != len(set(ids)):
            raise ValueError("native artifact runtime repeated physical instance")
        self.sim, self.catalog, self.port = sim, catalog, port
        self.views = {}
        self.profiles = {}
        self.holders = {}
        self.state = {}
        self.commands = []
        self.handles = []
        self._sequence = 0
        self._closed = False
        self._active_command = None
        self._preflighting = False
        self._seen = set()
        self._target_bus = None
        self._target_callbacks = []
        self._target_change_callbacks = []
        self._initial_snapshots = {}
        self._takedown_windows = {}
        # Validate every binding before installing any observer or effect.
        for view in views:
            item = view.instance
            if not item.known or item.item_id not in catalog.profiles:
                raise ValueError("native artifact runtime unknown physical profile")
            actor = port.actor_for_owned_uid(item.holder_uid)
            if actor is None:
                continue  # Actual nonparticipating bench holder is inactive.
            if (
                not isinstance(actor, NativeArtifactActor)
                or actor.owned_uid != item.holder_uid
                or actor.army_uid != item.owner_army_uid
            ):
                raise ValueError(
                    "native artifact runtime original holder ownership differs"
                )
            actual = port.actor(actor.combat_uid)
            if not self._same(actor, actual):
                raise ValueError("native artifact runtime original holder is stale")
            if (
                catalog.profiles[item.item_id].runtime_family
                not in RUNTIME_PROGRAM_FAMILIES
            ):
                raise UnknownArtifactContext(
                    "native artifact runtime family is not implemented"
                )
            uid = item.instance_uid
            self.views[uid], self.holders[uid], self.profiles[uid] = (
                view,
                actor,
                catalog.profiles[item.item_id],
            )
            self.state[uid] = {"AttackCount": 0}
        validator = getattr(port, "preflight_command", None)
        if validator is not None and not callable(validator):
            raise ValueError("native artifact preflight validator must be callable")
        # Evaluate every initial effect, including delayed ones, without publishing
        # handles, observers or timers. Capability rejection must precede mutation.
        self._preflighting = True
        try:
            self._start(preflight=True)
        finally:
            self._preflighting = False
            self._sequence = 0
        if any(
            p.runtime_family in (FISHBONES_PROGRAM_ID, "target_pull")
            for p in self.profiles.values()
        ):
            self._target_bus = getattr(sim, "native_targeting", None)
            if self._target_bus is None or any(
                not callable(getattr(self._target_bus, name, None))
                for name in ("subscribe", "unsubscribe", "commit", "is_active_event")
            ):
                raise UnknownArtifactContext(
                    "native Fishbones target request port unavailable"
                )
        if any(p.runtime_family == "target_pull" for p in self.profiles.values()):
            if any(
                not callable(getattr(self._target_bus, name, None))
                for name in (
                    "subscribe_changes",
                    "unsubscribe_changes",
                    "is_active_change",
                )
            ):
                raise UnknownArtifactContext(
                    "native Indomitable target-change port unavailable"
                )
        binder = getattr(port, "bind_runtime", None)
        if binder is not None:
            if not callable(binder):
                raise ValueError("native artifact runtime binder must be callable")
            binder(self)
        self._damage_callback = self.on_damage
        self._shield_callback = self.on_shield
        self._launch_callback = self.on_launch_attack
        self._gameplay_callback = self.on_gameplay_event
        self._gameplay_bus = getattr(sim, "native_events", None)
        sim.native_damage.subscribe(self._damage_callback)
        sim.native_shields.subscribe(self._shield_callback)
        sim.native_attacks.subscribe(self._launch_callback)
        if self._gameplay_bus is not None:
            self._gameplay_bus.subscribe(self._gameplay_callback)
        try:
            for uid, profile in self.profiles.items():
                if profile.runtime_family == FISHBONES_PROGRAM_ID:
                    holder = self._holder(uid)
                    if holder is not None and holder.alive:

                        def callback(event, uid=uid):
                            self.on_target_request(uid, event)

                        self._target_bus.subscribe(holder.original_object, callback)
                        self._target_callbacks.append(
                            (holder.original_object, callback)
                        )
            self._start()
        except Exception:
            self.close()
            raise

    @staticmethod
    def _same(expected, actual):
        return (
            isinstance(actual, NativeArtifactActor)
            and actual.original_object is expected.original_object
            and actual.combat_uid == expected.combat_uid
            and actual.generation == expected.generation
            and actual.owned_uid == expected.owned_uid
            and actual.army_uid == expected.army_uid
            and actual.identity_scope == expected.identity_scope
        )

    def _holder(self, uid):
        holder = self.holders[uid]
        actual = self.port.actor(holder.combat_uid)
        return actual if self._same(holder, actual) else None

    def _target(self, identity):
        if identity is None:
            return None
        actor = self.port.actor(identity.uid)
        return (
            actor
            if (
                isinstance(actor, NativeArtifactActor)
                and actor.original_object is identity.original
                and actor.generation == identity.generation
            )
            else None
        )

    def _captures(self, source, target, *, uid=None):
        captures = {
            **{"Source." + k: v for k, v in source.attributes.items()},
            **{"Target." + k: v for k, v in target.attributes.items()},
        }
        if uid is not None:
            # Item captures belong to the physical item ASC, not a similarly
            # named holder attribute. Only selected authored magnitudes request
            # values; missing imported item history stays unknown.
            names = set()

            def collect(value):
                if isinstance(value, Mapping):
                    if value.get("MagnitudeCalculationType") == (
                        "EGameplayEffectMagnitudeCalculation::AttributeBased"
                    ):
                        backing = value["AttributeBasedMagnitude"]["BackingAttribute"]
                        attribute = backing["AttributeToCapture"]
                        if attribute_owner(attribute) == "TFTItemAttributes":
                            if backing["AttributeSource"] != (
                                "EGameplayEffectAttributeCaptureSource::Source"
                            ):
                                raise UnknownArtifactContext(
                                    "native target item capture is unsupported"
                                )
                            names.add(attribute["AttributeName"])
                    for child in value.values():
                        collect(child)
                elif isinstance(value, (tuple, list)):
                    for child in value:
                        collect(child)

            collect(self.profiles[uid].raw["gameplay_effects"])
            if names:
                captures.update(
                    {
                        "Source." + name: value
                        for name, value in self._item_attributes(uid, names).items()
                        if name in names
                    }
                )
            # Native scratch attributes belong to this physical item's ASC.
            # Ordinary holder captures remain the declared adapter projection.
            scratch = evaluate_calculation_attributes(
                (self.profiles[uid],), captures, self._context(uid)
            )
            captures.update({"Source." + k: v for k, v in scratch.items()})
        return captures

    def _context(self, uid):
        view = self.views[uid]
        getter = getattr(self.port, "source_context", None)
        if getter is None:
            return view.source_context
        if not callable(getter):
            raise ValueError("native artifact source context provider must be callable")
        context = getter(uid, instance_view=view)
        if not isinstance(context, NativeArtifactSourceContext):
            raise UnknownArtifactContext("native artifact source context is not typed")
        return context

    def _initial_snapshot(self, uid, package):
        key = uid, package
        if key in self._initial_snapshots:
            return self._initial_snapshots[key]
        holder = self._holder(uid)
        captures = self._captures(holder, holder, uid=uid)
        fields = {}

        def collect(value):
            if isinstance(value, Mapping):
                if (
                    value.get("MagnitudeCalculationType")
                    == "EGameplayEffectMagnitudeCalculation::AttributeBased"
                ):
                    backing = value["AttributeBasedMagnitude"]["BackingAttribute"]
                    if backing.get("bSnapshot") is True:
                        name = (
                            backing["AttributeSource"].split("::")[-1]
                            + "."
                            + backing["AttributeToCapture"]["AttributeName"]
                        )
                        if name not in captures:
                            raise UnknownArtifactContext(
                                "native initial snapshot capture is unknown"
                            )
                        fields[name] = captures[name]
                for child in value.values():
                    collect(child)
            elif isinstance(value, (list, tuple)):
                for child in value:
                    collect(child)

        collect(self.profiles[uid].assets[package])
        self._initial_snapshots[key] = freeze_json(fields)
        return self._initial_snapshots[key]

    def _item_attributes(self, uid, names):
        getter = getattr(self.port, "item_attributes", None)
        if not callable(getter):
            raise UnknownArtifactContext("native physical item attributes unavailable")
        values = getter(
            uid, required=tuple(sorted(names)), instance_view=self.views[uid]
        )
        if not isinstance(values, Mapping) or any(name not in values for name in names):
            raise UnknownArtifactContext("native physical item capture is unknown")
        return {name: _number(values[name], "physical item " + name) for name in names}

    def _command(
        self,
        uid,
        kind,
        target,
        payload,
        authority=None,
        amount_resolver=None,
        arrival_callback=None,
        on_target_invalid=None,
    ):
        holder = self._holder(uid)
        if self._closed or holder is None:
            return None
        if target is not None and not self._same(
            target, self.port.actor(target.combat_uid)
        ):
            return None
        self._sequence += 1
        view = self.views[uid]
        command = NativeArtifactCommand(
            kind,
            f"artifact:{view.combat_epoch}:{uid}:{self._sequence}",
            uid,
            holder.combat_uid,
            holder.original_object,
            holder.generation,
            view.combat_epoch,
            target.combat_uid if target else None,
            target.original_object if target else None,
            payload,
            authority,
            amount_resolver,
            arrival_callback,
            on_target_invalid,
        )
        if self._preflighting:
            validator = getattr(self.port, "preflight_command", None)
            if validator is not None:
                validator(command, instance_view=self.views[uid])
            return None
        previous = self._active_command
        self._active_command = command
        try:
            result = self.port.execute(command)
        finally:
            self._active_command = previous
        self.commands.append(command)
        return result

    def is_active_command(self, command):
        return not self._closed and self._active_command is command

    def _apply_effect(
        self,
        uid,
        name,
        target=None,
        *,
        level=None,
        caller=None,
        authority=None,
        duration_override=None,
        include_modifiers=True,
        snapshot_captures=None,
    ):
        holder = self._holder(uid)
        if holder is None:
            return ()
        if target is None:
            target = holder
        profile = self.profiles[uid]
        package = effect_package(profile, name)
        effect_asset_tags, effect_granted_tags = effect_tag_channels(profile, package)
        admission = getattr(self.port, "can_apply_effect", None)
        if admission is not None:
            if not callable(admission):
                raise ValueError("native effect admission port must be callable")
            admission_kwargs = {
                "asset_tags": effect_asset_tags,
                "granted_tags": effect_granted_tags,
            }
            requirements = effect_root(profile, package)["Properties"].get(
                "ApplicationTagRequirements"
            )
            if requirements is not None:
                admission_kwargs["application_requirements"] = requirements
            admitted = admission(target.combat_uid, **admission_kwargs)
            if type(admitted) is not bool:
                raise UnknownArtifactContext("native effect admission is unobserved")
            if not admitted:
                return ()
        captures = self._captures(holder, target, uid=uid)
        if snapshot_captures is not None:
            captures.update(snapshot_captures)
        context = self._context(uid)
        life = effect_lifetime(
            profile, package, captures, context, level=level, set_by_caller=caller
        )
        duration = (
            life.duration
            if duration_override is None
            else _number(duration_override, "duration override", minimum=0)
        )
        results = []
        if include_modifiers:
            for modifier, raw in zip(
                effect_modifiers(
                    profile,
                    package,
                    captures,
                    context,
                    level=level,
                    set_by_caller=caller,
                ),
                effect_root(profile, package)["Properties"].get("Modifiers", ()),
                strict=True,
            ):
                results.append(
                    self._command(
                        uid,
                        "modifier",
                        target,
                        {
                            "effect_package": package,
                            "attribute": modifier.attribute,
                            "attribute_owner": modifier.attribute_owner,
                            "effect_asset_tags": effect_asset_tags,
                            "effect_granted_tags": effect_granted_tags,
                            "operation": modifier.operation,
                            "channel": modifier.channel,
                            "value": modifier.value,
                            "raw_magnitude": raw["ModifierMagnitude"],
                            "application_requirements": effect_root(profile, package)[
                                "Properties"
                            ].get("ApplicationTagRequirements"),
                            "removal_requirements": effect_root(profile, package)[
                                "Properties"
                            ].get("RemovalTagRequirements"),
                            "ongoing_requirements": effect_root(profile, package)[
                                "Properties"
                            ].get("OngoingTagRequirements"),
                            "level": level,
                            "set_by_caller": caller,
                            "duration_policy": life.policy,
                            "duration": duration,
                            "max_duration": life.serialized_max_duration,
                        },
                        authority,
                    )
                )
        root = effect_root(profile, package)["Properties"]
        granted = root.get("InheritableOwnedTagsContainer", {}).get("CombinedTags", ())
        blocked = root.get("InheritableBlockedAbilityTagsContainer", {}).get(
            "CombinedTags", ()
        )
        immunity_queries = tuple(
            query
            for component in profile.assets[package]
            if component.get("Type") == "ImmunityGameplayEffectComponent"
            for query in component.get("Properties", {}).get("ImmunityQueries", ())
        )
        cancel_components = tuple(
            component
            for component in profile.assets[package]
            if component.get("Type") == "TFTCancelAbilitiesWithTagEffectComponent"
        )
        if root.get("GrantedApplicationImmunityQuery") and not immunity_queries:
            raise UnknownArtifactContext(
                "native legacy immunity conversion is not source-bound"
            )
        if granted or blocked or immunity_queries or cancel_components:
            results.append(
                self._command(
                    uid,
                    "status",
                    target,
                    {
                        "effect_package": package,
                        "effect_asset_tags": effect_asset_tags,
                        "effect_granted_tags": effect_granted_tags,
                        "granted_tags": tuple(granted),
                        "blocked_ability_tags": tuple(blocked),
                        "application_immunity_queries": immunity_queries,
                        "cancel_ability_components": cancel_components,
                        "duration_policy": life.policy,
                        "duration": duration,
                        "application_requirements": root.get(
                            "ApplicationTagRequirements"
                        ),
                        "ongoing_requirements": root.get("OngoingTagRequirements"),
                        "removal_requirements": root.get("RemovalTagRequirements"),
                    },
                    authority,
                )
            )
        for component in profile.assets[package]:
            props = component.get("Properties", {})
            if component.get("Type") == "TFTExecuteEffectComponent":
                defaults = profile.constructor_defaults["effect_components"]["execute"]
                if not {
                    "apply_damage",
                    "damage_source",
                    "damage_crit_condition",
                    "damage_tags",
                } <= set(defaults):
                    raise UnknownArtifactContext(
                        "native execute defaults are incomplete"
                    )
                self._command(
                    uid,
                    "execute",
                    target,
                    {
                        "effect_package": package,
                        "apply_damage": props.get(
                            "bApplyDamage", defaults["apply_damage"]
                        ),
                        "application": {
                            "DamageSource": props.get(
                                "DamageSource", {"TagName": defaults["damage_source"]}
                            ),
                            "DamageType": {"TagName": "Damage.Type.True"},
                            "DamageTags": props.get(
                                "DamageTags", defaults["damage_tags"]
                            ),
                            "DamageCritCondition": props.get(
                                "DamageCritCondition",
                                {
                                    "TagName": defaults["damage_crit_condition"]
                                    or "None"
                                },
                            ),
                        },
                    },
                    authority,
                )
            for key, kind in (
                ("DamageApplications", "damage"),
                ("HealApplications", "heal"),
                ("ShieldApplication", "shield"),
                ("ManaApplication", "mana"),
            ):
                if key not in props:
                    continue
                if root.get("Period", {}).get("Value", 0) != 0:
                    raise UnknownArtifactContext(
                        "native artifact periodic GE requires its source schedule"
                    )
                apps = (
                    props[key]
                    if key in ("DamageApplications", "HealApplications")
                    else (props[key],)
                )
                for app in apps:
                    calculation_key = kind.title() + "Calculation"
                    if calculation_key not in app:
                        raise UnknownArtifactContext(
                            "native artifact application calculation unavailable"
                        )
                    original_source, original_target = holder, target

                    def resolve(
                        app=app,
                        calculation_key=calculation_key,
                        original_source=original_source,
                        original_target=original_target,
                    ):
                        source_now = self._holder(uid)
                        target_now = self.port.actor(original_target.combat_uid)
                        if (
                            source_now is None
                            or not self._same(original_source, source_now)
                            or not self._same(original_target, target_now)
                        ):
                            raise ValueError(
                                "native artifact lazy application original actor is stale"
                            )
                        live_captures = self._captures(source_now, target_now, uid=uid)
                        if snapshot_captures is not None:
                            live_captures.update(snapshot_captures)
                        return evaluate_application(
                            profile,
                            app[calculation_key],
                            live_captures,
                            self._context(uid),
                            level=level,
                            set_by_caller=caller,
                        )

                    payload = {
                        "effect_package": package,
                        "application": app,
                        "duration_policy": life.policy,
                        "duration": duration,
                    }
                    if kind in ("damage", "shield"):
                        results.append(
                            self._command(
                                uid, kind, target, payload, authority, resolve
                            )
                        )
                    else:
                        payload["amount"] = resolve()
                        results.append(
                            self._command(uid, kind, target, payload, authority)
                        )
        return tuple(results)

    def _start(self, *, preflight=False):
        for uid, profile in self.profiles.items():
            if profile.runtime_family == "adjacency_conditional_stats":
                from engine.native_hull import HullPlanningFact

                getter = getattr(self.port, "planning_fact", None)
                if not callable(getter):
                    raise UnknownArtifactContext(
                        "native Hull planning fact provider unavailable"
                    )
                fact = getter(uid, instance_view=self.views[uid])
                if not isinstance(fact, HullPlanningFact) or not fact.known:
                    raise UnknownArtifactContext(
                        "native Hull combat planning fact is unknown"
                    )
                # Shared Unit/stat projection already consumes fact.modifiers once.
                # Initial granted tags below are separate from passive modifiers.
            # Passive attributes are supplied exactly once by the shared stats adapter.
            # Application immunity/granted tags are a separate authored GE behavior.
            for entry in profile.raw["equipment_effects"]["effects"]:
                package = _package(entry["Effect"])
                if package not in profile.raw["gameplay_effects"]:
                    continue
                snapshot = self._initial_snapshot(uid, package)
                restrictions = [
                    e.get("Properties", {})
                    for e in profile.assets[package]
                    if e.get("Type") == "TFTRestrictToPhaseGameplayEffectComponent"
                ]
                if not restrictions:
                    self._apply_effect(uid, package, include_modifiers=False)
                    continue
                if len(restrictions) != 1:
                    raise UnknownArtifactContext(
                        "native initial effect phase restriction is not unique"
                    )
                restriction = restrictions[0]
                context = self._context(uid)
                if context.phase is None:
                    raise UnknownArtifactContext(
                        "native artifact initial effect phase is unknown"
                    )
                if not restriction["ActivePhases"] & (1 << context.phase):
                    continue
                delay = (
                    _scalable(
                        profile,
                        restriction["TimeIntoPhase"],
                        None,
                        profile.shared_curve_tables,
                    )
                    if "TimeIntoPhase" in restriction
                    else 0.0
                )
                if delay < 0:
                    raise UnknownArtifactContext(
                        "native artifact phase delay is invalid"
                    )
                if delay == 0 or preflight:
                    self._apply_effect(uid, package, snapshot_captures=snapshot)
                else:
                    self._schedule(
                        uid,
                        self.sim.t + delay,
                        lambda uid=uid, package=package, snapshot=snapshot: (
                            self._apply_effect(uid, package, snapshot_captures=snapshot)
                        ),
                        require_alive=False,
                    )
            if profile.runtime_family in (
                "periodic_armor_steal_heal",
                "periodic_mr_steal_damage",
            ):
                cadence = self._aegis_cadence(uid)
                context = self._context(uid)
                if context.phase is None or context.stage is None:
                    raise UnknownArtifactContext("native Aegis phase/stage is unknown")
                if context.phase == 9 and not preflight:
                    self._schedule(
                        uid, self.sim.t + cadence, lambda uid=uid: self._aegis_tick(uid)
                    )
            elif profile.runtime_family == "kill_overkill_projectiles":
                self._luden_start(uid, preflight=preflight)
            elif profile.runtime_family == "target_pull":
                self._indomitable_start(uid, preflight=preflight)
            elif profile.runtime_family == "periodic_and_death_ally_shield":
                self._lightshield_start(uid, preflight=preflight)
            elif profile.runtime_family == "stored_hp_death_aoe":
                self._void_start(uid, preflight=preflight)
            elif profile.runtime_family == FISHBONES_PROGRAM_ID:
                getter = getattr(self.port, "item_program_state", None)
                if not callable(getter):
                    raise UnknownArtifactContext(
                        "native Fishbones physical program state unavailable"
                    )
                raw = parse_fishbones_program_state(
                    getter(
                        uid,
                        FISHBONES_PROGRAM_ID,
                        required=("current_target",),
                        instance_view=self.views[uid],
                    )
                )
                count = program_constant(
                    profile, 163, function_name="GetRandomTarget", token="EX_IntConst"
                )
                if count < 0 or int(count) != count:
                    raise UnknownArtifactContext(
                        "native Fishbones pick count is invalid"
                    )
                if not preflight:
                    self.state[uid]["ProgramState"] = raw
                    self.state[uid]["PickCount"] = int(count)
                    self.state[uid]["CachedTargetOriginal"] = None
            elif profile.runtime_family == "ally_pact_cast_mana_shield_death_buff":
                holder = self._holder(uid)
                allies = []
                for actor_uid in dict.fromkeys(
                    self.port.query("all_allies", holder.combat_uid)
                ):
                    ally = self.port.actor(actor_uid)
                    if (
                        ally is None
                        or ally.army_uid != holder.army_uid
                        or ally.original_object is holder.original_object
                        or not ally.alive
                    ):
                        raise UnknownArtifactContext(
                            "native Eternal ally query lacks original eligibility"
                        )
                    allies.append(ally)
                # Native source sorts by HealthMax descending. Prepared-order ties
                # are the explicit deterministic board/target projection.
                chosen = max(
                    allies,
                    key=lambda actor: actor.attributes["HealthMax"],
                    default=None,
                )
                period = curve_value(
                    profile,
                    "Frequency",
                    x=program_constant(profile, 922, token="EX_FloatConst"),
                )
                count = int(program_constant(profile, 1761, token="EX_IntConst"))
                if period <= 0 or count < 1:
                    raise UnknownArtifactContext(
                        "native Eternal repeat clock is invalid"
                    )
                self.state[uid]["PactedAlly"] = chosen
                if chosen is not None and not preflight:
                    self._schedule(
                        uid,
                        self.sim.t + period,
                        lambda uid=uid, count=count, period=period: (
                            self._eternal_shield_tick(uid, count, period)
                        ),
                        require_alive=False,
                    )
            elif profile.runtime_family == "take_damage_stacks_periodic_gold":
                # Native startup Round reads the physical Stack. Fresh source
                # values and authored increments are integral; fractional imported
                # histories use the declared nearest-half-up numeric projection.
                current = floor(self._item_attributes(uid, ("Stack",))["Stack"] + 0.5)
                self.state[uid]["CurrentStacks"] = current
                self._apply_effect(uid, "GE_Artifact_MogulsMail_StackingStats")
            elif profile.runtime_family == GAMBLER_PROGRAM_ID:
                getter = getattr(self.port, "item_program_state", None)
                if not callable(getter):
                    raise UnknownArtifactContext(
                        "native Gambler physical program state unavailable"
                    )
                raw = parse_gambler_program_state(
                    getter(
                        uid,
                        GAMBLER_PROGRAM_ID,
                        required=GAMBLER_STATE_FIELDS,
                        instance_view=self.views[uid],
                    )
                )
                # No transition or draw belongs to startup preflight.
                _gambler_configuration(profile)
                if not preflight:
                    self.state[uid]["ProgramState"] = (
                        roll_gambler_cashout(profile, raw, self.port.randint)
                        if raw["NextCashout"] == 0
                        else raw
                    )

    def _pacted_ally(self, uid):
        original = self.state[uid].get("PactedAlly")
        if original is None:
            return None
        actual = self.port.actor(original.combat_uid)
        return actual if self._same(original, actual) else None

    def _eternal_shield_tick(self, uid, remaining, period):
        ally = self._pacted_ally(uid)
        if ally is None:
            return
        self._apply_effect(uid, "GE_Artifact_EternalPact_Shield", ally)
        if remaining > 1:
            self._schedule(
                uid,
                self.sim.t + period,
                lambda uid=uid, remaining=remaining - 1, period=period: (
                    self._eternal_shield_tick(uid, remaining, period)
                ),
                require_alive=False,
            )

    def _eternal_gameplay(self, uid, event):
        ally = self._pacted_ally(uid)
        if ally is None:
            return
        if (
            event.kind == "cast"
            and event.source is ally.original_object
            and event.source_effects_allowed
        ):
            if event.ability_tags is not None and tag_matches(
                event.ability_tags, "Combat.Casting"
            ):
                self._apply_effect(
                    uid, "GE_Artifact_EternalPact_AllyCastMana", authority=event
                )
        elif (
            event.kind == "death"
            and event.target is ally.original_object
            and not self.state[uid].get("PactDeathConsumed", False)
        ):
            # Target-owned reaction is independent of killer offensive eligibility.
            self.state[uid]["PactDeathConsumed"] = True
            self._apply_effect(
                uid, "GE_Artifact_EternalPact_AllyDeath", authority=event
            )

    def _mogul_take_damage(self, uid, event):
        if event.phase != "PostApply" or not any(
            tag_matches(event.packet_tags, required)
            for required in (
                "Damage.Specifiers.AppliesOnAttack",
                "Damage.Specifiers.AppliesOnSpell",
            )
        ):
            return
        context = self._context(uid)
        if context.phase is None:
            raise UnknownArtifactContext("native Mogul source phase is unknown")
        profile, state = self.profiles[uid], self.state[uid]
        maximum = curve_value(profile, "MaxStacks")
        if (
            context.phase != int(program_constant(profile, 755, token="EX_ByteConst"))
            or state["CurrentStacks"] >= maximum
        ):
            return
        self._apply_effect(uid, "GE_Artifact_MogulsMail_ItemStack", authority=event)
        # The authored GetStacks function uses FTrunc after the actual GE update.
        state["CurrentStacks"] = int(self._item_attributes(uid, ("Stack",))["Stack"])
        if state["CurrentStacks"] >= maximum:
            period = curve_value(profile, "GoldFrequency")
            count = int(program_constant(profile, 216, token="EX_IntConst"))
            if period <= 0 or count < 1:
                raise UnknownArtifactContext("native Mogul repeat clock is invalid")
            self._mogul_gold_tick(uid, count, period)

    def _mogul_gold_tick(self, uid, remaining, period):
        holder, profile = self._holder(uid), self.profiles[uid]
        if holder is None:
            return
        in_combat = self.port.query("IsActorInCombat", holder.combat_uid)
        if type(in_combat) is not bool:
            raise UnknownArtifactContext("native Mogul combat participation is unknown")
        if in_combat:
            self._command(
                uid,
                "spawn_gold_coins",
                holder,
                {
                    "count": int(program_constant(profile, 1400, token="EX_IntConst")),
                    "collection_timing": int(
                        program_constant(profile, 1400, token="EX_ByteConst")
                    ),
                },
            )
            self._apply_effect(
                uid,
                _package(ability_properties(profile)["IncrementGoldGeneratedEffect"]),
            )
        if remaining > 1:
            self._schedule(
                uid,
                self.sim.t + period,
                lambda uid=uid, remaining=remaining - 1, period=period: (
                    self._mogul_gold_tick(uid, remaining, period)
                ),
                require_alive=False,
            )

    def _aegis_cadence(self, uid):
        profile, holder = self.profiles[uid], self._holder(uid)
        dawn = profile.runtime_family == "periodic_armor_steal_heal"
        if holder is None:
            raise UnknownArtifactContext("native Aegis counterpart binding unavailable")
        counterpart = _package(
            program_operand(
                profile,
                30,
                function_name="CheckAndUpdateHasDusk"
                if dawn
                else "CheckAndUpdateHasDawn",
                token="EX_ObjectConst",
            )
        )
        paired = self.port.query(
            "ActorHasItemWithItemData",
            holder.combat_uid,
            params={"ItemData": counterpart},
        )
        if type(paired) is not bool:
            raise UnknownArtifactContext("native Aegis actual equipment is unknown")
        cadence = curve_value(
            profile,
            ("DuskBonusFrequency" if dawn else "DawnFrequency")
            if paired
            else ("AOEFrequency" if dawn else "Frequency"),
        )
        if cadence <= 0:
            raise UnknownArtifactContext("native Aegis cadence must be positive")
        return cadence

    def _aegis_tick(self, uid):
        holder, profile = self._holder(uid), self.profiles[uid]
        if holder is None or not holder.alive:
            return
        dawn = profile.runtime_family == "periodic_armor_steal_heal"
        attribute = "Armor" if dawn else "MagicResist"
        name = "AegisOfDawn" if dawn else "AegisOfDusk"
        function = (
            "StealArmorFromEnemiesInRange" if dawn else "StealMRFromEnemiesInRange"
        )
        targets = self.port.query(
            "/Set_Shared/TargetRule/TR_Add/TR_Add_EnemiesWithinHexRange",
            holder.combat_uid,
            origin_uid=holder.combat_uid,
            params={"HexRange": program_constant(profile, 35, function_name=function)},
        )
        actors = []
        for target_uid in dict.fromkeys(targets):
            actor = self.port.actor(target_uid)
            if actor is not None and actor.alive and actor.army_uid != holder.army_uid:
                actors.append(actor)
        stolen = sum(
            min(
                actor.attributes[attribute],
                curve_value(profile, "ArmorSteal" if dawn else "MRSteal"),
            )
            for actor in actors
        )
        if stolen > 0:
            self._apply_effect(
                uid,
                f"GE_Artifact_{name}_AddTo{'Armor' if dawn else 'MR'}",
                caller={"Modifier.Magnitude": stolen},
            )
        for actor in actors:
            self._apply_effect(
                uid, f"GE_Artifact_{name}_{'Armor' if dawn else 'MR'}Steal", actor
            )
        current = self._holder(uid)
        stage = self._context(uid).stage
        if current is None or stage is None:
            return
        amount = (
            curve_value(
                profile,
                "StageScalingMultiplier" if dawn else "StageScalingModifier",
                x=stage,
            )
            * current.attributes[attribute]
        )
        if dawn:
            self._apply_effect(
                uid,
                "GE_Artifact_AegisOfDawn_HealSelf",
                caller={"ItemTags.AegisOfDawn.Heal": amount},
            )
        else:
            for actor in actors:
                self._apply_effect(
                    uid,
                    "GE_Artifact_AegisOfDusk_Damage",
                    actor,
                    caller={"ItemTags.AegisOfDusk.Damage": amount},
                )
        self._schedule(
            uid,
            self.sim.t + self._aegis_cadence(uid),
            lambda uid=uid: self._aegis_tick(uid),
        )

    def _event_once(self, bus, event, namespace, *, instance_uid=None):
        if self._closed or not bus.is_active_event(event):
            return False
        identity = (
            getattr(event, "event_id", None)
            if namespace in ("gameplay", "targeting")
            else getattr(event, "application_id", getattr(event, "launch_id", None))
        )
        phase = getattr(event, "phase", namespace)
        key = (namespace, instance_uid, identity, phase)
        if key in self._seen:
            return False
        self._seen.add(key)
        return True

    def on_target_request(self, uid, event):
        bus = self._target_bus
        holder = self._holder(uid)
        if (
            bus is None
            or holder is None
            or event.source is not holder.original_object
            or not self._event_once(bus, event, "targeting", instance_uid=uid)
        ):
            return
        if self._target(event.source_identity) is None:
            return
        candidates = []
        for unit in event.candidates:
            actor = self.port.actor(unit.uid)
            if actor is None or actor.original_object is not unit:
                raise UnknownArtifactContext(
                    "native Fishbones candidate original is unobserved"
                )
            candidates.append(actor)
        state = self.state[uid]
        reference = state["ProgramState"]["current_target"]
        cached = state["CachedTargetOriginal"]
        chosen = None
        if event.reason == "Target":
            if cached is not None:
                # Same-fight object replacement never inherits the prior cache.
                chosen = next(
                    (
                        actor
                        for actor in candidates
                        if self._same(cached, actor)
                        and any(
                            unit is actor.original_object for unit in event.in_range
                        )
                    ),
                    None,
                )
            elif reference is not None and reference["kind"] == "owned":
                matches = [
                    actor
                    for actor in candidates
                    if actor.army_uid == reference["army_uid"]
                    and actor.owned_uid == reference["owned_uid"]
                ]
                if len(matches) > 1:
                    raise UnknownArtifactContext(
                        "native Fishbones owned target is ambiguous"
                    )
                if not matches and any(
                    actor.army_uid == reference["army_uid"]
                    and actor.owned_uid is None
                    and actor.identity_scope != "combat"
                    for actor in candidates
                ):
                    raise UnknownArtifactContext(
                        "native Fishbones stored owned identity cannot be disproved"
                    )
                if matches and any(
                    unit is matches[0].original_object for unit in event.in_range
                ):
                    chosen = matches[0]
            elif (
                reference is not None
                and reference["kind"] == "combat"
                and reference["combat_epoch"] == self.views[uid].combat_epoch
            ):
                raise UnknownArtifactContext(
                    "native Fishbones imported combat cache lacks original witness"
                )
        if chosen is None:
            pool = [
                actor
                for actor in candidates
                if any(unit is actor.original_object for unit in event.in_range)
            ]
            count = self.state[uid]["PickCount"]
            if pool and count:
                if any(
                    actor.owned_uid is None and actor.identity_scope != "combat"
                    for actor in pool
                ):
                    raise UnknownArtifactContext(
                        "native Fishbones random target identity is unobserved"
                    )
                picks = []
                for _ in range(min(count, len(pool))):
                    index = self.port.randint(0, len(pool) - 1)
                    if type(index) is not int or not 0 <= index < len(pool):
                        raise ValueError("native Fishbones random index differs")
                    picks.append(pool.pop(index))
                chosen = picks[0]
            elif candidates:
                from engine.hexgrid import axial_to_offset

                # Explicit headless model for omitted Blueprint FarthestFirst:
                # nearest row, planar Euclidean distance, then stable board ties.
                def fallback_key(actor):
                    dq = actor.position.q - holder.position.q
                    dr = actor.position.r - holder.position.r
                    return (
                        abs(dr),
                        dq * dq + dq * dr + dr * dr,
                        *axial_to_offset(actor.position),
                        actor.combat_uid,
                    )

                chosen = min(candidates, key=fallback_key)
            else:
                return
        if chosen.owned_uid is None and chosen.identity_scope != "combat":
            raise UnknownArtifactContext(
                "native Fishbones selected target identity is unobserved"
            )
        if not bus.commit(event, chosen.original_object):
            return
        if chosen.owned_uid is not None:
            reference = {
                "kind": "owned",
                "army_uid": chosen.army_uid,
                "owned_uid": chosen.owned_uid,
            }
        else:
            reference = {
                "kind": "combat",
                "combat_epoch": self.views[uid].combat_epoch,
                "combat_uid": chosen.combat_uid,
                "generation": chosen.generation,
            }
        state["ProgramState"] = parse_fishbones_program_state(
            {"current_target": reference}
        )
        state["CachedTargetOriginal"] = chosen

    def on_launch_attack(self, event):
        if not self._event_once(self.sim.native_attacks, event, "launch"):
            return
        if not event.source_effects_allowed:
            return
        for uid, profile in self.profiles.items():
            holder = self._holder(uid)
            if (
                holder is None
                or not holder.alive
                or self._target(event.source_identity) is None
            ):
                continue
            if event.source is not holder.original_object:
                continue
            if (
                profile.runtime_family == "cast_armed_attack_stage_proc"
                and self.state[uid].get("ProcReady", False)
                and self.state[uid].get("LichWaitingForLaunch", False)
            ):
                self.state[uid]["LichWaitingForLaunch"] = False
                self.state[uid]["LichDamageListenerReady"] = True
            if profile.runtime_family == "launch_attack_stat_stacks":
                self._apply_effect(
                    uid,
                    "GE_Artifact_NavoriFlickerblade_StackingAttackSpeed",
                    authority=event,
                )
                self._apply_effect(
                    uid, "GE_KrakensFury_ItemStackCounter", authority=event
                )
                state = self.state[uid]
                state["AttackCount"] += 1
                if state["AttackCount"] >= ability_value(profile, "AttacksPerADAPBuff"):
                    state["AttackCount"] = 0
                    self._apply_effect(
                        uid,
                        "GE_Artifact_NavoriFlickerblade_StackingADAP",
                        authority=event,
                    )
            elif profile.runtime_family == "launch_attack_chain_magic":
                self.state[uid]["AttackCount"] += 1
                interval = program_constant(profile, 5876, token="EX_IntConst")
                if interval <= 0:
                    raise UnknownArtifactContext(
                        "native Statikk attack interval invalid"
                    )
                if self.state[uid]["AttackCount"] % interval == 0:
                    self._statikk_chain(uid, event)
            elif profile.runtime_family == GAMBLER_PROGRAM_ID:
                raw = dict(self.state[uid]["ProgramState"])
                raw["CurrentStacks"] += int(
                    program_constant(profile, 115, token="EX_IntConst")
                )
                cashout = raw["CurrentStacks"] >= raw["NextCashout"]
                if cashout:
                    raw["CurrentStacks"] = 0
                    raw = roll_gambler_cashout(profile, raw, self.port.randint)
                self.state[uid]["ProgramState"] = parse_gambler_program_state(raw)
                if cashout:
                    props = ability_properties(profile)
                    self._command(
                        uid,
                        "spawn_loot",
                        holder,
                        {
                            "loot_data": _package(
                                program_operand(profile, 511, token="EX_ObjectConst")
                            ),
                            "placement_params": props["Placement Params"],
                            "placement_mode": int(
                                program_constant(profile, 511, token="EX_ByteConst")
                            ),
                        },
                        event,
                    )
                    self._apply_effect(
                        uid,
                        _package(props["IncrementGoldGeneratedEffect"]),
                        authority=event,
                    )

    def program_state_updates(self):
        """Owned result snapshots only; foreign/ghost combat facts never settle."""
        return MappingProxyType(
            {
                uid: freeze_json(
                    {self.profiles[uid].runtime_family: state["ProgramState"]}
                )
                for uid, state in self.state.items()
                if "ProgramState" in state and self.views[uid].economic_authority
            }
        )

    def _statikk_chain(self, uid, event):
        holder, profile = self._holder(uid), self.profiles[uid]
        current = self.port.query("current_auto_attack_target", holder.combat_uid)
        if not current:
            return
        target = self.port.actor(current[0])
        if target is None or not target.alive:
            return
        enemies = self.port.query("all_enemies", holder.combat_uid)
        limit = int(curve_value(profile, "NumTargets"))
        count = min(len(enemies), limit)
        if count <= 0:
            return
        amount = (
            limit
            * (
                curve_value(profile, "BaseDamage")
                + (holder.attributes["AbilityPower"] - program_constant(profile, 783))
                * program_constant(profile, 829)
                * curve_value(profile, "APScalar")
            )
            / count
        )
        marked = set()
        mark_package = effect_package(profile, "GE_Artifact_StatikkShiv_TargetMark")
        mark_tags = effect_root(profile, mark_package)["Properties"][
            "InheritableOwnedTagsContainer"
        ]["CombinedTags"]
        for _ in range(count):
            if target is None:
                break
            self._apply_effect(
                uid,
                "GE_Artifact_StatikkShiv_Damage",
                target,
                caller={"ItemTags.StatikkShiv.Damage": amount},
                authority=event,
            )
            current = self.port.query("current_auto_attack_target", holder.combat_uid)
            candidates = self.port.query(
                "enemies_by_distance",
                holder.combat_uid,
                origin_uid=target.combat_uid,
                params={"farthest_first": True},
            )
            target = None
            for candidate in candidates:
                if candidate in current or candidate in marked:
                    continue
                actual = self.port.actor(candidate)
                if actual is not None and actual.alive:
                    target = actual
                    marked.add(candidate)
                    self._apply_effect(uid, mark_package, target, authority=event)
                    break
        # Source removes granted marks globally, irrespective of which physical
        # item's effect created them; per-item selection tests remain separate.
        for target_uid in self.port.query("all_enemies", holder.combat_uid):
            actual = self.port.actor(target_uid)
            if actual is not None and any(
                tag_matches(actual.tags, tag) for tag in mark_tags
            ):
                self._command(
                    uid, "remove_granted_tags", actual, {"tags": mark_tags}, event
                )

    def on_damage(self, event):
        if not self._event_once(self.sim.native_damage, event, "damage"):
            return
        target = self._target(event.target_identity)
        if target is None:
            return
        for uid, profile in self.profiles.items():
            holder = self._holder(uid)
            if holder is None:
                continue
            if (
                profile.runtime_family == "take_damage_stacks_periodic_gold"
                and event.target is holder.original_object
            ):
                self._mogul_take_damage(uid, event)
            if (
                profile.runtime_family == "once_health_threshold_stasis"
                and event.target is holder.original_object
                and not self.state[uid].get("ShouldProc", False)
            ):
                if event.phase == "PreApply":
                    if "Shield" not in holder.attributes:
                        raise UnknownArtifactContext(
                            "native Zhonya current Shield attribute unavailable"
                        )
                    projected = (
                        holder.attributes["Health"]
                        + holder.attributes["Shield"]
                        - event.amount
                    )
                    if projected <= holder.attributes["HealthMax"] * curve_value(
                        profile, "HealthRatioThreshold"
                    ):
                        self.state[uid]["ShouldProc"] = True
                        self._apply_effect(
                            uid,
                            "GE_Artifact_ZhonyasParadox_Invulnerable",
                            authority=event,
                        )
            if (
                event.source is not holder.original_object
                or not event.source_effects_allowed
            ):
                continue
            if profile.runtime_family == "takedown_stats" and event.phase == "PreCalculation":
                from engine.native_takedowns import NativeTakedownWindow

                if uid not in self._takedown_windows:
                    self._takedown_windows[uid] = NativeTakedownWindow(
                        self.sim, holder.original_object,
                        threshold=program_constant(profile, 286, token="EX_FloatConst"))
                self._takedown_windows[uid].observe(event)
            if (
                profile.runtime_family == "kill_overkill_projectiles"
                and event.phase == "PreApply"
            ):
                invulnerable = program_operand(
                    profile,
                    167,
                    function_name="ExecuteUbergraph_GA_Artifact_LudensTempest",
                    token="EX_NameConst",
                )
                excess = event.amount - target.attributes["Health"]
                if excess > 0 and not tag_matches(target.tags, invulnerable):
                    self.state[uid]["LudenOverkill"][target.combat_uid] = (
                        target,
                        excess,
                    )
            attack = tag_matches(event.packet_tags, "Damage.Specifiers.AppliesOnAttack")
            if (
                profile.runtime_family == "attack_adjacent_physical"
                and event.phase == "PreApply"
                and attack
            ):
                amount = _attribute(
                    self._captures(holder, target), "Source", "AttackDamage"
                ) * curve_value(profile, "PercentADBonusDamage") + holder.attributes[
                    "HealthMax"
                ] * curve_value(profile, "PercentHealthBonusDamage")
                targets = self.port.query(
                    "/Set_Shared/TargetRule/TR_Add/TR_Add_EnemiesWithinHexRange",
                    holder.combat_uid,
                    origin_uid=target.combat_uid,
                    params={"HexRange": program_constant(profile, 118)},
                )
                for target_uid in dict.fromkeys(targets):
                    secondary = self.port.actor(target_uid)
                    if secondary is not None:
                        self._apply_effect(
                            uid,
                            "GE_Artifact_TitanicHydra_BonusDamage",
                            secondary,
                            caller={"ItemTags.TitanicHydra.BonusDamage": amount},
                            authority=event,
                        )
                continue
            if event.phase != "PostApply":
                continue
            if profile.runtime_family == "attack_execute_gold":
                if not tag_matches(event.packet_tags, "Damage.Specifiers.Execute"):
                    self._collector_proc(uid, target, event)
            elif (
                profile.runtime_family == "magic_damage_mr_shred_or_mana"
                and tag_matches(event.packet_tags, "Damage.Type.Magic")
            ):
                self._blighting_proc(uid, target, event)
            elif (
                profile.runtime_family == "cast_armed_attack_stage_proc"
                and attack
                and self.state[uid].get("ProcReady", False)
                and self.state[uid].get("LichDamageListenerReady", False)
            ):
                self.state[uid]["ProcReady"] = False
                self.state[uid]["LichDamageListenerReady"] = False
                self._apply_effect(
                    uid, "GE_Artifact_LichBane_Damage", target, authority=event
                )
                for handle in self.state[uid].get("VFXHandle", ()):
                    if handle is not None:
                        self._command(
                            uid, "remove_modifier", holder, {"handle": handle}, event
                        )
                self.state[uid]["VFXHandle"] = ()
            elif (
                profile.runtime_family == "attack_hp_physical_missing_hp_as" and attack
            ):
                self._apply_effect(
                    uid,
                    "GE_Artifact_HellfireHatchet_OnHitDamage",
                    target,
                    caller={
                        "Damage.Source.Item.HellfireHatchet": holder.attributes[
                            "HealthMax"
                        ]
                        * curve_value(profile, "PercentHPDamage")
                    },
                    authority=event,
                )
            elif profile.runtime_family == "attack_stage_proc_magic_vamp":
                if attack:
                    self._apply_effect(
                        uid, "GE_Artifact_WitsEnd_OnHitDamage", target, authority=event
                    )
                if tag_matches(event.packet_tags, "Damage.Type.Magic"):
                    if event.post_apply_damage is None:
                        raise UnknownArtifactContext(
                            "native Wits End callback damage is unknown"
                        )
                    heal = (
                        event.post_apply_damage
                        * curve_value(profile, "MagicVampPercent")
                        / program_constant(profile, 29, function_name="Heal")
                    )
                    self._apply_effect(
                        uid,
                        "GE_WitsEnd_Heal",
                        holder,
                        caller={"ItemTags.EdgeOfNight.HealAmount": heal},
                        authority=event,
                    )
            elif (
                profile.runtime_family == "kill_range"
                and "Damage.Status.Dead" in target.tags
            ):
                self._apply_effect(
                    uid,
                    "GE_Artifact_RapidFireCannon_Artifact_RangeIncrease",
                    authority=event,
                )
            elif profile.runtime_family == "attack_stun_attack_speed_lock" and any(
                t == "Damage.Specifiers.AppliesOnAttack"
                or t.startswith("Damage.Specifiers.AppliesOnAttack.")
                for t in event.packet_tags
            ):
                self._apply_effect(
                    uid,
                    "/Set_Shared/Debuff/GE_Stun",
                    target,
                    caller={"Debuff.SetDuration": curve_value(profile, "StunDuration")},
                    duration_override=curve_value(profile, "StunDuration"),
                    authority=event,
                )

    def _indomitable_start(self, uid, *, preflight):
        profile = self.profiles[uid]
        service = getattr(self.port, "projectiles", None)
        if service is None or any(
            not callable(getattr(service, name, None))
            for name in ("consume_active_arrival", "consume_active_invalid")
        ):
            raise UnknownArtifactContext(
                "native Indomitable projectile authority unavailable"
            )
        projectile_chronography(profile, "CD_Artifact_TheIndomitable_Projectile")
        if preflight:
            holder = self._holder(uid)
            self._command(
                uid,
                "forced_coordinate",
                holder,
                {"destination": {"q": holder.position.q, "r": holder.position.r}},
            )
            duration = _program_float_argument(
                profile, 842, "MakeDebuffGameplayEffectSpecHandle", 3
            )
            self._apply_effect(
                uid,
                "/Set_Shared/Debuff/GE_Stun",
                holder,
                caller={"Debuff.SetDuration": duration},
                duration_override=duration,
            )
            return
        self._indomitable_attempt(uid)
        holder = self._holder(uid)

        def changed(event):
            if (
                self._closed
                or not self._target_bus.is_active_change(event)
                or event.source is not holder.original_object
                or self._holder(uid) is None
            ):
                return
            key = ("targetchange", uid, event.event_id)
            if key in self._seen:
                return
            self._seen.add(key)
            self._indomitable_attempt(uid, event)

        self._target_bus.subscribe_changes(holder.original_object, changed)
        self._target_change_callbacks.append((holder.original_object, changed))

    def _indomitable_attempt(self, uid, authority=None):
        from engine.hexgrid import distance

        state, holder, profile = self.state[uid], self._holder(uid), self.profiles[uid]
        if holder is None or state.get("IsPulling", False):
            return
        current = self.port.query("current_auto_attack_target", holder.combat_uid)
        if not current:
            current = self.port.query(
                "enemies_by_distance",
                holder.combat_uid,
                params={"farthest_first": False},
            )
        if not current:
            return
        target = self.port.actor(current[0])
        if (
            target is None
            or not target.alive
            or distance(holder.position, target.position)
            <= holder.attributes["AttackRange"]
        ):
            return
        state["IsPulling"] = True
        state["PullTarget"] = target
        package, travel = projectile_chronography(
            profile, "CD_Artifact_TheIndomitable_Projectile"
        )

        def invalid(handle, original):
            # The literal native handler does not clear IsPulling while busy.
            self.port.projectiles.consume_active_invalid(handle, original)

        def contact(handle, original):
            if not self.port.projectiles.consume_active_arrival(handle, original):
                return
            current_target = self.port.actor(target.combat_uid)
            if (
                self._closed
                or original is not target.original_object
                or not self._same(target, current_target)
            ):
                return
            dead = program_operand(profile, 3213, token="EX_NameConst")
            immune = program_operand(profile, 3298, token="EX_NameConst")
            if tag_matches(current_target.tags, dead) or tag_matches(
                current_target.tags, immune
            ):
                state["IsPulling"] = False
                return
            self._indomitable_pull(uid, current_target)

        self._command(
            uid,
            "projectile",
            target,
            {
                "chrono_package": package,
                "travel": travel,
                "source_position": {"q": holder.position.q, "r": holder.position.r},
            },
            authority,
            arrival_callback=contact,
            on_target_invalid=invalid,
        )

    def _indomitable_pull(self, uid, target):
        import math

        from engine.hexgrid import axial_to_offset, distance

        holder, profile, state = self._holder(uid), self.profiles[uid], self.state[uid]
        radius = int(
            program_constant(
                profile, 30, function_name="DeterminePullLocation", token="EX_IntConst"
            )
        )
        scale = profile.model_geometry["world_units_per_hex"]
        projection = (
            program_constant(
                profile,
                421,
                function_name="DeterminePullLocation",
                token="EX_FloatConst",
            )
            / scale
        )

        def point(position):
            return position.q + position.r / 2, math.sqrt(3) * position.r / 2

        hx, hy = point(holder.position)
        tx, ty = point(target.position)
        length = math.hypot(tx - hx, ty - hy)
        projected = (
            (hx + (tx - hx) * projection / length, hy + (ty - hy) * projection / length)
            if length
            else (hx, hy)
        )
        free = [
            hex_
            for hex_ in self.sim.board
            if distance(holder.position, hex_) <= radius
            and (hex_ not in self.sim.occupied or hex_ == target.position)
        ]
        if not free:
            state["IsPulling"] = False
            return

        def order(hex_):
            x, y = point(hex_)
            return (x - projected[0]) ** 2 + (y - projected[1]) ** 2, *axial_to_offset(
                hex_
            )

        destination = min(free, key=order)
        old_position = target.position
        self._command(
            uid,
            "forced_coordinate",
            target,
            {"destination": {"q": destination.q, "r": destination.r}},
        )
        duration = _program_float_argument(
            profile, 842, "MakeDebuffGameplayEffectSpecHandle", 3
        )
        state["StunHandles"] = self._apply_effect(
            uid,
            "/Set_Shared/Debuff/GE_Stun",
            target,
            caller={"Debuff.SetDuration": duration},
            duration_override=duration,
        )
        body = next(
            body
            for package, body in profile.raw["chronos"].items()
            if package.endswith("/CD_Artifact_TheIndomitable_Pull")
        )
        phase = next(
            entry["Properties"]["DefaultPhaseFlow"]["PhaseDurations"][0]["Value"]
            for entry in body
            if entry["Type"] == "ChronoDef"
        )
        speed = next(
            entry["Properties"]["MoveSpeed"]
            for entry in body
            if entry["Type"] == "TFTFixedSpeedMovement"
        )
        x, y = point(old_position)
        dx, dy = point(destination)
        stop_delay = max(phase, math.hypot(dx - x, dy - y) * scale / speed)

        def stop():
            current = self.port.actor(target.combat_uid)
            if not self._same(target, current):
                return
            for handle in state.get("StunHandles", ()):
                if handle is not None:
                    self._command(uid, "remove_modifier", current, {"handle": handle})
            state["StunHandles"] = ()
            state["IsPulling"] = False

        self._schedule(uid, self.sim.t + stop_delay, stop, require_alive=False)

    def _luden_start(self, uid, *, preflight):
        holder, profile = self._holder(uid), self.profiles[uid]
        service = getattr(self.port, "projectiles", None)
        if (
            service is None
            or any(
                not callable(getattr(service, name, None))
                for name in ("consume_active_arrival", "consume_active_invalid")
            )
            or not callable(getattr(self.port, "retarget_projectile", None))
        ):
            raise UnknownArtifactContext(
                "native Luden projectile authority unavailable"
            )
        count = curve_value(
            profile,
            "NumProjectiles",
            x=program_constant(
                profile,
                4875,
                function_name="ExecuteUbergraph_GA_Artifact_LudensTempest",
                token="EX_FloatConst",
            ),
        )
        if count < 0:
            raise UnknownArtifactContext("native Luden projectile count is invalid")
        # Native FTrunc; typed numeric missing Map_Find output is source-bound0.
        self.state[uid]["LudenCount"] = int(count)
        self.state[uid]["LudenOverkill"] = {}
        projectile_chronography(profile, "CD_Artifact_LudensTempest_Missile")
        if preflight:
            self._apply_effect(uid, "GE_Artifact_LudensTempest_TargetMark", holder)
            self._luden_launch(uid, holder, 0.0)
            self._apply_effect(
                uid,
                "GE_Artifact_LudensTempestDamage",
                holder,
                caller={"ItemTags.LudensTempest.Damage": 0.0},
            )

    def _luden_enemies(self, uid):
        holder = self._holder(uid)
        cohort = []
        for actor_uid in dict.fromkeys(
            self.port.query("all_enemies", holder.combat_uid)
        ):
            actor = self.port.actor(actor_uid)
            if actor is None or actor.army_uid == holder.army_uid or not actor.alive:
                raise UnknownArtifactContext("native Luden enemy original is unknown")
            cohort.append(actor)
        return cohort

    @staticmethod
    def _luden_distance_key(origin, actor):
        from engine.hexgrid import axial_to_offset

        dq, dr = actor.position.q - origin.q, actor.position.r - origin.r
        return (
            dq * dq + dq * dr + dr * dr,
            *axial_to_offset(actor.position),
            actor.combat_uid,
        )

    def _luden_kill(self, uid, event):
        dead = self._target(event.target_identity)
        if dead is None:
            return
        saved = self.state[uid]["LudenOverkill"].get(dead.combat_uid)
        # FDoubleProperty actual clear/default initializes missing map output to0;
        # replacement actors cannot inherit a prior original's numeric entry.
        excess = saved[1] if saved is not None and self._same(saved[0], dead) else 0.0
        targets = sorted(
            self._luden_enemies(uid),
            key=lambda actor: self._luden_distance_key(dead.position, actor),
        )
        for target in targets[: self.state[uid]["LudenCount"]]:
            self._apply_effect(
                uid, "GE_Artifact_LudensTempest_TargetMark", target, authority=event
            )
            self._luden_launch(
                uid, target, excess, origin=dead.position, authority=event
            )

    def _luden_launch(self, uid, target, excess, *, origin=None, authority=None):
        holder, profile = self._holder(uid), self.profiles[uid]
        package, travel = projectile_chronography(
            profile, "CD_Artifact_LudensTempest_Missile"
        )
        flight = {"target": target}
        targeted_tag = program_operand(
            profile,
            589,
            function_name="RetargetAndRefireProjectile",
            token="EX_NameConst",
        )

        def invalid(handle, original):
            if not self.port.projectiles.consume_active_invalid(handle, original):
                return
            if self._closed or original is not flight["target"].original_object:
                return
            cohort = self._luden_enemies(uid)
            if not cohort:
                return  # Explicit headless empty-retarget cancellation model.
            chosen = next(
                (
                    actor
                    for actor in cohort
                    if not tag_matches(actor.tags, targeted_tag)
                ),
                None,
            )
            if chosen is None:
                current_holder = self._holder(uid)
                if current_holder is None:
                    return
                chosen = min(
                    cohort,
                    key=lambda actor: self._luden_distance_key(
                        current_holder.position, actor
                    ),
                )
            # Authored retarget uses loose tags, not the initial target-mark GE.
            self._command(uid, "add_loose_tags", chosen, {"tags": (targeted_tag,)})
            if self.port.retarget_projectile(handle, chosen.original_object):
                flight["target"] = chosen

        def arrive(handle, original):
            if not self.port.projectiles.consume_active_arrival(handle, original):
                return
            target = flight["target"]
            current = self.port.actor(target.combat_uid)
            if (
                self._closed
                or original is not target.original_object
                or not self._same(target, current)
            ):
                return
            self._apply_effect(
                uid,
                "GE_Artifact_LudensTempestDamage",
                current,
                caller={
                    "ItemTags.LudensTempest.Damage": excess
                    * curve_value(profile, "OverkillDamageRatio")
                },
            )

        source = holder.position if origin is None else origin
        return self._command(
            uid,
            "projectile",
            target,
            {
                "chrono_package": package,
                "travel": travel,
                "source_position": {"q": source.q, "r": source.r},
            },
            authority,
            arrival_callback=arrive,
            on_target_invalid=invalid,
        )

    def _lightshield_start(self, uid, *, preflight):
        profile, holder = self.profiles[uid], self._holder(uid)
        service = getattr(self.port, "projectiles", None)
        if service is None or not callable(
            getattr(service, "consume_active_arrival", None)
        ):
            raise UnknownArtifactContext(
                "native Lightshield projectile callback authority unavailable"
            )
        cadence = curve_value(profile, "ShieldFrequency")
        if cadence <= 0:
            raise UnknownArtifactContext("native Lightshield interval is invalid")
        projectile_chronography(profile, "CD_Artifact_LightshieldCrest_ShieldPeriodic")
        if preflight:
            self._lightshield_launch(uid, holder)
            self._lightshield_apply(uid, holder)
            return
        self.state[uid]["LightshieldTimer"] = self._schedule(
            uid, self.sim.t + cadence, lambda: self._lightshield_tick(uid)
        )

    def _lightshield_tick(self, uid):
        holder, profile = self._holder(uid), self.profiles[uid]
        allies = [
            self.port.actor(actor_uid)
            for actor_uid in self.port.query("all_allies", holder.combat_uid)
        ]
        if any(actor is None for actor in allies):
            raise UnknownArtifactContext("native Lightshield ally original is unknown")
        if allies:
            target = min(
                allies,
                key=lambda actor: (
                    actor.attributes["Health"] / actor.attributes["HealthMax"]
                    if actor.attributes["HealthMax"]
                    else 0.0
                ),
            )
            self._lightshield_launch(uid, target)
        self.state[uid]["LightshieldTimer"] = self._schedule(
            uid,
            self.sim.t + curve_value(profile, "ShieldFrequency"),
            lambda: self._lightshield_tick(uid),
        )

    def _lightshield_death(self, uid, event):
        state, holder = self.state[uid], self._holder(uid)
        if state.get("LightshieldDead", False):
            return
        state["LightshieldDead"] = True
        state["LightshieldDeathStats"] = {
            name: holder.attributes[name] for name in ("Armor", "MagicResist")
        }
        timer = state.get("LightshieldTimer")
        if timer is not None:
            self.port.cancel(timer)
        for actor_uid in self.port.query("all_allies", holder.combat_uid):
            target = self.port.actor(actor_uid)
            if target is not None:
                self._lightshield_launch(uid, target, authority=event)

    def _lightshield_launch(self, uid, target, *, authority=None):
        holder, profile = self._holder(uid), self.profiles[uid]
        package, travel = projectile_chronography(
            profile, "CD_Artifact_LightshieldCrest_ShieldPeriodic"
        )

        def arrive(handle, original):
            if not self.port.projectiles.consume_active_arrival(handle, original):
                return
            current = self.port.actor(target.combat_uid)
            if (
                self._closed
                or original is not target.original_object
                or not self._same(target, current)
            ):
                return
            self._lightshield_apply(uid, current)

        return self._command(
            uid,
            "projectile",
            target,
            {
                "chrono_package": package,
                "travel": travel,
                "source_position": {"q": holder.position.q, "r": holder.position.r},
            },
            authority,
            arrival_callback=arrive,
        )

    def _lightshield_apply(self, uid, target):
        holder, profile = self._holder(uid), self.profiles[uid]
        death = self.state[uid].get("LightshieldDeathStats", {})
        scale = curve_value(profile, "PercentHealthShield")
        caller = {}
        for name, statement in (("Armor", 1809), ("MagicResist", 1330)):
            saved = death.get(name)
            amount = (
                saved if saved is not None and saved > 0 else holder.attributes[name]
            )
            tag = program_operand(
                profile,
                statement,
                function_name="ExecuteUbergraph_GA_Artifact_LightshieldCrest_MainBuff",
                token="EX_NameConst",
            )
            caller[tag] = amount * scale
        self._apply_effect(
            uid, "GE_Artifact_LightshieldCrest_AllyShield", target, caller=caller
        )

    def _void_start(self, uid, *, preflight):
        holder, profile = self._holder(uid), self.profiles[uid]
        interval = curve_value(profile, "HealthStoreInterval")
        count = int(program_constant(profile, 2474, token="EX_IntConst"))
        if interval <= 0 or count < 1:
            raise UnknownArtifactContext("native Void repeat domain differs")
        inline_damage_application(profile, 1257)
        # MaxTime is deliberately not a repeat cap: the authored graph only reads
        # it, while Repeat receives the literal source count.
        if preflight:
            self._command(
                uid,
                "damage",
                holder,
                {
                    "application": inline_damage_application(profile, 1257),
                    "amount": 0.0,
                },
                amount_resolver=lambda: 0.0,
            )
            return
        self.state[uid]["StoredExplosionDamage"] = holder.attributes[
            "HealthMax"
        ] * curve_value(profile, "HealthStoreInitial")
        self._void_tick(uid, 0, count, interval)

    def _void_tick(self, uid, action, count, interval):
        holder, profile = self._holder(uid), self.profiles[uid]
        if holder is None:
            return
        self.state[uid]["StoredExplosionDamage"] += holder.attributes[
            "HealthMax"
        ] * curve_value(profile, "HealthStoreTickAmount")
        self.state[uid]["VoidActions"] = action + 1
        if action + 1 < count:
            self._schedule(
                uid,
                self.sim.t + interval,
                lambda: self._void_tick(uid, action + 1, count, interval),
                require_alive=False,
            )

    def _void_death(self, uid, event):
        holder, profile = self._holder(uid), self.profiles[uid]
        if self.state[uid].get("VoidExploded", False):
            return
        self.state[uid]["VoidExploded"] = True
        allies = self.port.query("all_allies", holder.combat_uid)
        if not allies:
            return
        targets = self.port.query(
            "/Set_Shared/TargetRule/TR_Add/TR_Add_EnemiesWithinHexRange",
            holder.combat_uid,
            params={"HexRange": program_constant(profile, 267, token="EX_DoubleConst")},
        )
        divisor = max(
            len(targets), int(program_constant(profile, 1103, token="EX_IntConst"))
        )
        amount = self.state[uid]["StoredExplosionDamage"] / divisor
        application = inline_damage_application(profile, 1257)
        for target_uid in dict.fromkeys(targets):
            target = self.port.actor(target_uid)
            if target is not None:
                self._command(
                    uid,
                    "damage",
                    target,
                    {"application": application, "amount": amount},
                    event,
                    amount_resolver=lambda amount=amount: amount,
                )

    def _collector_proc(self, uid, target, event):
        profile = self.profiles[uid]
        maximum = target.attributes["HealthMax"]
        ratio = target.attributes["Health"] / maximum if maximum else 0.0
        if ratio > curve_value(profile, "ExecuteThreshold"):
            return
        self._apply_effect(
            uid, "GE_Artifact_GoldCollector_Execute", target, authority=event
        )
        actual = self.port.actor(target.combat_uid)
        if not self._same(target, actual) or not tag_matches(
            actual.tags, "Damage.Status.Dead"
        ):
            return
        if self.port.random() > curve_value(profile, "GoldDropChance"):
            return
        self._command(
            uid,
            "spawn_gold_coins",
            self._holder(uid),
            {
                "count": int(program_constant(profile, 238, token="EX_IntConst")),
                "collection_timing": int(
                    program_constant(profile, 238, token="EX_ByteConst")
                ),
            },
            event,
        )
        self._apply_effect(
            uid,
            _package(ability_properties(profile)["IncrementGoldGeneratedEffect"]),
            authority=event,
        )

    def _blighting_proc(self, uid, target, event):
        profile = self.profiles[uid]
        cooldown_tag = program_operand(profile, 167, token="EX_NameConst")
        if tag_matches(target.tags, cooldown_tag):
            return
        resistance = target.attributes["MagicResist"]
        self._apply_effect(
            uid, "GE_BlightingJewel_TargetCooldown", target, authority=event
        )
        if resistance <= program_constant(profile, 682, token="EX_DoubleConst"):
            self._apply_effect(
                uid,
                _package(ability_properties(profile)["BlightingJewelManaEffect"]),
                authority=event,
            )
        else:
            self._apply_effect(
                uid,
                "GE_BlightingJewel_ShredProc",
                target,
                level=curve_value(
                    profile,
                    "MagicResistShred",
                    x=program_constant(profile, 1759, token="EX_FloatConst"),
                ),
                caller={
                    "Debuff.SetDuration": program_constant(
                        profile, 866, token="EX_FloatConst"
                    )
                },
                authority=event,
            )

    def on_shield(self, event):
        if not self._event_once(self.sim.native_shields, event, "shield"):
            return
        target = self._target(event.target_identity)
        if target is None:
            return
        for uid, profile in self.profiles.items():
            holder = self._holder(uid)
            if (
                holder is None
                or target.original_object is not holder.original_object
                or profile.runtime_family != "incoming_shield_conversion"
            ):
                continue
            if event.phase == "PreCalculation":
                self.state[uid]["IncomingShieldModifierHandle"] = self._apply_effect(
                    uid,
                    "GE_Artifact_ForbiddenIdol_IncomingShieldModifier",
                    authority=event,
                )
            elif event.phase == "PreApply":
                self._apply_effect(
                    uid,
                    "GE_Artifact_ForbiddenIdol_MaxHP",
                    caller={
                        "ItemTags.ForbiddenIdol.MaxHP": min(
                            event.amount, ability_value(profile, "MaximumHPGainValue")
                        )
                    },
                    authority=event,
                )
            elif event.phase == "PostApply":
                for handle in self.state[uid].get("IncomingShieldModifierHandle", ()):
                    if handle is not None:
                        self._command(
                            uid, "remove_modifier", holder, {"handle": handle}, event
                        )

    def _schedule(self, uid, deadline, callback, *, require_alive=True):
        def guarded():
            holder = self._holder(uid)
            if self._closed or holder is None or (require_alive and not holder.alive):
                return
            callback()

        handle = self.port.schedule_at(
            _number(deadline, "deadline", minimum=0), guarded
        )
        self.handles.append(handle)
        return handle

    def on_gameplay_event(self, event):
        if self._gameplay_bus is None or not self._event_once(
            self._gameplay_bus, event, "gameplay"
        ):
            return
        for uid, profile in self.profiles.items():
            holder = self._holder(uid)
            if holder is None:
                continue
            family = profile.runtime_family
            if family == "ally_pact_cast_mana_shield_death_buff":
                self._eternal_gameplay(uid, event)
            elif (
                family == "stored_hp_death_aoe"
                and event.kind == "death"
                and event.target is holder.original_object
            ):
                self._void_death(uid, event)
            if (
                family == "periodic_and_death_ally_shield"
                and event.kind == "death"
                and event.target is holder.original_object
            ):
                self._lightshield_death(uid, event)
            if family == "takedown_stats" and event.kind == "death":
                window = self._takedown_windows.get(uid)
                if window is not None and window.consume(event):
                    self._apply_effect(
                        uid, _package(ability_properties(profile)["TakedownEffect"]), authority=event)
                    self._apply_effect(uid, "GE_Artifact_SeekersArmguard_Stack", authority=event)
            if not event.source_effects_allowed:
                continue
            if event.kind == "cast" and event.source is holder.original_object:
                tags = event.ability_tags
                if tags is None or not tag_matches(tags, "Combat.Casting"):
                    continue
                if family == "cast_armed_attack_stage_proc" and not self.state[uid].get(
                    "ProcReady", False
                ):
                    self.state[uid]["ProcReady"] = True
                    melee = holder.attributes["AttackRange"] == program_constant(
                        profile, 1369
                    )
                    self.state[uid]["LichWaitingForLaunch"] = not melee
                    self.state[uid]["LichDamageListenerReady"] = melee
                    self.state[uid]["VFXHandle"] = self._apply_effect(
                        uid, "GE_Artifact_LichBane_ProcVFX", authority=event
                    )
                elif family == "cast_max_mana_reduction":
                    maximum = holder.attributes["ManaMax"]
                    reduction = min(
                        maximum
                        * curve_value(profile, "ReductionOnSpellcastPercent")
                        / program_constant(profile, 233),
                        maximum - curve_value(profile, "MinimumMana"),
                    )
                    self._apply_effect(
                        uid,
                        "GE_Artifact_DawncoreManaReductionFromSpellcasts",
                        caller={
                            "ItemTags.Dawncore.FlatMaxManaReduction": reduction
                            * program_constant(profile, 504)
                        },
                        authority=event,
                    )
                elif family == "first_cast_mana_over_time" and not self.state[uid].get(
                    "CastConsumed", False
                ):
                    self.state[uid]["CastConsumed"] = True
                    self.state[uid]["TotalManaGiven"] = 0.0
                    period = curve_value(profile, "ManaGainPeriod")
                    total = curve_value(profile, "CastManaGain")
                    duration = curve_value(profile, "CastManaGainDuration")
                    if period <= 0 or duration <= 0:
                        raise UnknownArtifactContext(
                            "native Manazane timer period/duration is invalid"
                        )
                    per_tick = total / duration * period

                    def tick(uid=uid, total=total, period=period, per_tick=per_tick):
                        actual = self._holder(uid)
                        if actual is None:
                            return
                        if not tag_matches(actual.tags, "Mana.Locked"):
                            self._apply_effect(
                                uid,
                                "GE_Artifact_Manazane_ManaTick",
                                caller={"ItemTags.Manazane.ManaTick": per_tick},
                            )
                            self.state[uid]["TotalManaGiven"] += per_tick
                        if self.state[uid]["TotalManaGiven"] < total:
                            self._schedule(uid, self.sim.t + period, tick)

                    self._schedule(uid, self.sim.t + period, tick)
            elif (
                event.kind == "status"
                and family == "applied_stun_damage"
                and event.source is holder.original_object
            ):
                if not event.accepted or event.granted_tags is None:
                    continue
                stun_tags = ability_properties(profile)["StunTags"]
                if not any(
                    tag_matches(event.granted_tags, required) for required in stun_tags
                ):
                    continue
                target = self._target(event.target_identity)
                if target is not None and target.army_uid != holder.army_uid:
                    self._apply_effect(
                        uid, "GE_Artifact_HorizonFocus_Damage", target, authority=event
                    )
            elif (
                event.kind == "takedown"
                and family == "kill_overkill_projectiles"
                and event.source is holder.original_object
                and event.killer is holder.original_object
            ):
                self._luden_kill(uid, event)

    def close(self):
        if self._closed:
            return
        for window in self._takedown_windows.values():
            window.close()
        self._takedown_windows.clear()
        self._closed = True
        self.sim.native_damage.unsubscribe(self._damage_callback)
        self.sim.native_shields.unsubscribe(self._shield_callback)
        self.sim.native_attacks.unsubscribe(self._launch_callback)
        if self._gameplay_bus is not None:
            self._gameplay_bus.unsubscribe(self._gameplay_callback)
        if self._target_bus is not None:
            for source, callback in self._target_callbacks:
                self._target_bus.unsubscribe(source, callback)
            self._target_callbacks.clear()
            for source, callback in self._target_change_callbacks:
                self._target_bus.unsubscribe_changes(source, callback)
            self._target_change_callbacks.clear()
        for handle in self.handles:
            self.port.cancel(handle)
        self.handles.clear()


def create_runtime(sim, catalog, instance_views, port):
    if catalog is None and instance_views is None:
        return None
    return NativeArtifactRuntime(sim, catalog, instance_views, port)


def evaluate_application(
    profile, calculations, attributes, context, *, level=None, set_by_caller=None
):
    """Reduce an authored application array using the native channel reducer."""
    from engine.native_stats import NativeStatModifier, reduce_modifiers

    if not isinstance(calculations, (tuple, list)) or not calculations:
        raise UnknownArtifactContext("native artifact application array unavailable")
    modifiers = tuple(
        NativeStatModifier(
            "application",
            row["Operation"],
            row["EvaluationChannelSettings"]["Channel"],
            evaluate_magnitude(
                profile,
                row["Value"],
                attributes,
                context,
                level=level,
                set_by_caller=set_by_caller,
            ),
        )
        for row in calculations
    )
    return reduce_modifiers(0.0, modifiers)


def program_constant(
    profile, statement_index, *, function_name=None, token="EX_DoubleConst"
):
    """Read a bound source instruction operand instead of copying its magnitude."""
    return _number(
        program_operand(
            profile, statement_index, function_name=function_name, token=token
        ),
        "source operand",
    )


def program_operand(profile, statement_index, *, function_name=None, token):
    """Return one complete authored operand, preserving typed data references."""
    bodies = [
        e
        for exports in profile.raw["ability_programs"].values()
        for e in exports
        if (
            e["Name"] == function_name
            if function_name
            else e["Name"].startswith("ExecuteUbergraph_")
        )
    ]
    statements = [
        s
        for e in bodies
        for s in e.get("ScriptBytecode", ())
        if s.get("StatementIndex") == statement_index
    ]
    if len(statements) != 1:
        raise UnknownArtifactContext("native artifact source statement is not unique")
    values = []

    def visit(v):
        if isinstance(v, Mapping):
            if v.get("Token") == token:
                values.append(v["Value"])
            for child in v.values():
                visit(child)
        elif isinstance(v, tuple):
            for child in v:
                visit(child)

    visit(statements[0])
    if len(values) != 1:
        raise UnknownArtifactContext(
            "native artifact source instruction operand is not unique"
        )
    return freeze_json(values[0])


FISHBONES_PROGRAM_ID = "random_attack_target"


def parse_fishbones_program_state(raw):
    _keys(raw, ("current_target",), "Fishbones program state")
    target = raw["current_target"]
    if target is not None:
        if not isinstance(target, Mapping):
            raise ValueError("native Fishbones target reference must be tagged")
        kind = target.get("kind")
        if kind == "owned":
            _keys(target, ("kind", "army_uid", "owned_uid"), "Fishbones owned target")
        elif kind == "combat":
            _keys(
                target,
                ("kind", "combat_epoch", "combat_uid", "generation"),
                "Fishbones combat target",
            )
        else:
            raise ValueError("native Fishbones target reference kind differs")
        for name, value in target.items():
            if name != "kind":
                _integer(value, "Fishbones " + name)
    return freeze_json(raw)


GAMBLER_PROGRAM_ID = "launch_attack_bounded_cashout"
GAMBLER_STATE_FIELDS = frozenset(
    ("CurrentStacks", "NextCashout", "CurrentPeriod", "TotalAutosInCurrentPeriod")
)


def fresh_program_state(profile):
    """Mint-only fresh-zero projection; imported missing state stays unknown."""
    if not isinstance(profile, NativeArtifactProfile):
        raise ValueError("native artifact fresh program profile is not typed")
    if profile.runtime_family == FISHBONES_PROGRAM_ID:
        return freeze_json({FISHBONES_PROGRAM_ID: {"current_target": None}})
    if profile.runtime_family != GAMBLER_PROGRAM_ID:
        return MappingProxyType({})
    return freeze_json(
        {
            GAMBLER_PROGRAM_ID: {
                "CurrentStacks": 0,
                "NextCashout": 0,
                "CurrentPeriod": [],
                "TotalAutosInCurrentPeriod": 0,
            }
        }
    )


def parse_gambler_program_state(raw):
    _keys(raw, GAMBLER_STATE_FIELDS, "Gambler program state")
    for name in ("CurrentStacks", "NextCashout", "TotalAutosInCurrentPeriod"):
        _integer(raw[name], name)
    history = raw["CurrentPeriod"]
    if not isinstance(history, (tuple, list)):
        raise ValueError("native Gambler history must be an array")
    for value in history:
        _integer(value, "cashout history", minimum=1)
    return freeze_json(raw)


def roll_gambler_cashout(profile, raw, randint):
    """Literal authored history/reset flow, including the native invalid span."""
    state = dict(parse_gambler_program_state(raw))
    if profile.runtime_family != GAMBLER_PROGRAM_ID or not callable(randint):
        raise ValueError("native Gambler roll binding differs")
    history = list(state["CurrentPeriod"])
    size, total = len(history), state["TotalAutosInCurrentPeriod"]
    if size >= state["NextCashout"]:
        history, size, total = [], 0, 0
    total += sum(history)
    average, period, minimum, max_autos, one = _gambler_configuration(profile)
    if size == period - one:
        next_cashout = average * period - total
    else:
        remaining = period - size
        low = max(
            int(
                program_constant(
                    profile, 1068, function_name="RollNextCashout", token="EX_IntConst"
                )
            ),
            average * period - total - max_autos * (remaining - one),
        )
        high = min(max_autos, average * period - total - minimum * (remaining - one))
        # Native141e88cb0 takes this branch before touching its random provider.
        next_cashout = low if high - low + one <= 0 else randint(low, high)
        if type(next_cashout) is not int or (
            low <= high and not low <= next_cashout <= high
        ):
            raise ValueError("native Gambler random provider returned invalid integer")
        total = 0
    _integer(next_cashout, "next cashout", minimum=1)
    history.append(next_cashout)
    state.update(
        NextCashout=next_cashout, CurrentPeriod=history, TotalAutosInCurrentPeriod=total
    )
    return parse_gambler_program_state(state)


def _gambler_configuration(profile):
    average = int(curve_value(profile, "AverageAutosPerProc"))
    period = int(curve_value(profile, "CashoutAveragingPeriod"))
    minimum = int(ability_value(profile, "MinAutos"))
    max_autos = average * int(
        program_constant(profile, 1616, token="EX_IntConst")
    ) - int(program_constant(profile, 1658, token="EX_IntConst"))
    one = int(
        program_constant(
            profile, 552, function_name="RollNextCashout", token="EX_IntConst"
        )
    )
    if average <= 0 or period <= 0 or minimum <= 0:
        raise UnknownArtifactContext("native Gambler configured counters are invalid")
    return average, period, minimum, max_autos, one


def evaluate_calculation_attributes(profiles, attributes, context):
    """Source DA prepass values for runtime captures, preserving equipped order."""
    from engine.native_stats import reduce_modifiers

    profiles = tuple(profiles)
    grouped, defaults = {}, {}
    for profile in profiles:
        if (
            not isinstance(profile, NativeArtifactProfile)
            or profile.constructor_defaults is None
        ):
            raise UnknownArtifactContext(
                "native artifact source calculation defaults unavailable"
            )
        for name, value in profile.constructor_defaults[
            "calculation_attributes"
        ].items():
            if name in defaults and defaults[name] != value:
                raise UnknownArtifactContext(
                    "native artifact conflicting calculation defaults"
                )
            defaults[name] = value
        for modifier in evaluate_calculation_contributions(
            profile, attributes, context
        ):
            if modifier.attribute_owner != "TFTCalculationAttributes":
                raise UnknownArtifactContext(
                    "native artifact calculation owner differs"
                )
            grouped.setdefault(modifier.attribute, []).append(modifier)
    values = {}
    for name, modifiers in grouped.items():
        if name not in defaults:
            raise UnknownArtifactContext(
                "native artifact calculation fresh value unknown"
            )
        values[name] = reduce_modifiers(defaults[name], modifiers)
    return MappingProxyType(values)


@dataclass(frozen=True)
class HullPlanningEvaluation:
    item_id: str
    source_contract_fingerprint: str
    effect_package: str
    phase: int
    level: int
    eligible: bool
    modifiers: tuple[EvaluatedNativeModifier, ...]


def evaluate_hullcrusher_planning(
    profile, context, adjacent_ally_originals, *, level, attributes=None
):
    """Pure observed planning fact; callers own source-qualified cohort/projection.

    None means this phase does not observe or overwrite the prior planning fact.
    The caller explicitly projects the source world-distance rule onto its board;
    this function does not infer native IncludeSource/default/hero participation.
    """
    if (
        not isinstance(profile, NativeArtifactProfile)
        or profile.runtime_family != "adjacency_conditional_stats"
    ):
        raise ValueError("native Hull planning profile differs")
    if not isinstance(context, NativeArtifactSourceContext) or context.phase is None:
        raise UnknownArtifactContext("native Hull planning phase is unknown")
    _integer(level, "native Hull planning level", minimum=1)
    phases = {
        int(
            program_constant(
                profile,
                statement,
                function_name="CheckApplyStatsIfValidPhase",
                token="EX_ByteConst",
            )
        )
        for statement in (80, 125, 170, 215, 260)
    }
    if context.phase not in phases:
        return None
    if adjacent_ally_originals is None:
        raise UnknownArtifactContext("native Hull adjacent cohort is unknown")
    if not isinstance(adjacent_ally_originals, (list, tuple)):
        raise ValueError("native Hull adjacent cohort must be explicit originals")
    if any(
        unit is None or isinstance(unit, (str, int, float, bool, Mapping))
        for unit in adjacent_ally_originals
    ) or len({id(unit) for unit in adjacent_ally_originals}) != len(
        adjacent_ally_originals
    ):
        raise ValueError("native Hull adjacent originals differ")
    package = effect_package(profile, "GE_Artifact_Hullcrusher_Buff")
    eligible = not adjacent_ally_originals
    modifiers = (
        effect_modifiers(profile, package, attributes or {}, context, level=level)
        if eligible
        else ()
    )
    return HullPlanningEvaluation(
        profile.raw["identity"]["id"],
        profile.source_contract_fingerprint,
        package,
        context.phase,
        level,
        eligible,
        tuple(modifiers),
    )


def inline_damage_application(profile, statement_index, *, function_name=None):
    """Extract complete authored inline ApplyDamage tag operands, no label guesses."""
    functions = [
        entry
        for body in profile.raw["ability_programs"].values()
        for entry in body
        if (
            entry["Name"] == function_name
            if function_name
            else entry["Name"].startswith("ExecuteUbergraph_")
        )
    ]
    statements = [
        statement
        for entry in functions
        for statement in entry.get("ScriptBytecode", ())
        if statement.get("StatementIndex") == statement_index
    ]
    if len(statements) != 1:
        raise UnknownArtifactContext("native inline damage statement is not unique")
    statement = statements[0]
    if (
        statement.get("Token") != "EX_CallMath"
        or statement.get("Function", {}).get("ObjectName")
        != "Class'TFTDamageFunctionLibrary:ApplyDamage'"
    ):
        raise UnknownArtifactContext("native inline damage call binding differs")
    parameters = statement["Parameters"]
    if len(parameters) != 6:
        raise UnknownArtifactContext("native inline damage parameter count differs")

    def tag(value):
        if (
            value.get("Token") != "EX_StructConst"
            or value["Struct"]["ObjectName"] != "Class'GameplayTag'"
            or len(value["Properties"]) != 1
            or value["Properties"][0].get("Token") != "EX_NameConst"
        ):
            raise UnknownArtifactContext("native inline damage tag operand differs")
        return {"TagName": value["Properties"][0]["Value"]}

    container = parameters[4]
    if (
        container.get("Token") != "EX_StructConst"
        or container["Struct"]["ObjectName"] != "Class'GameplayTagContainer'"
        or len(container["Properties"]) != 1
        or container["Properties"][0].get("Token") != "EX_ArrayConst"
    ):
        raise UnknownArtifactContext("native inline damage tag container differs")
    return freeze_json(
        {
            "DamageType": tag(parameters[1]),
            "DamageSource": tag(parameters[2]),
            "DamageCritCondition": tag(parameters[3]),
            "DamageTags": [
                tag(value)["TagName"] for value in container["Properties"][0]["Values"]
            ],
        }
    )


def _validate_geometry(raw):
    _keys(
        raw,
        (
            "world_units_per_hex",
            "source_default_board",
            "coordinate_projection",
            "arena_override_proven",
        ),
        "artifact model geometry",
    )
    if _number(raw["world_units_per_hex"], "world units per hex", minimum=0) == 0:
        raise ValueError("artifact model geometry scale must be positive")
    _text(raw["source_default_board"], "geometry source board")
    if (
        raw["coordinate_projection"] != "planar_axial"
        or type(raw["arena_override_proven"]) is not bool
    ):
        raise ValueError("artifact model geometry projection differs")


def projectile_chronography(profile, short_name):
    """Source movement values with explicitly qualified planar phase projection."""
    matches = [
        (package, body)
        for package, body in profile.raw["chronos"].items()
        if package.rsplit("/", 1)[-1] == short_name
    ]
    if len(matches) != 1:
        raise UnknownArtifactContext("native projectile chrono is not unique")
    package, body = matches[0]
    definitions = [
        entry["Properties"] for entry in body if entry["Type"] == "ChronoDef"
    ]
    modules = [
        entry["Properties"]
        for entry in body
        if entry["Type"] == "TFTChronoModuleProjectile"
    ]
    if (
        len(definitions) != 1
        or len(modules) != 1
        or len(definitions[0]["DefaultPhaseFlow"]["PhaseDurations"]) != 1
    ):
        raise UnknownArtifactContext("native projectile phase structure is unsupported")
    duration = definitions[0]["DefaultPhaseFlow"]["PhaseDurations"][0]["Value"]
    module = modules[0]
    for point in (module["PlayPoint"], module["StopPoint"]):
        if (
            point["AnchorType"] != "EChronoModulePointAnchorType::Percent"
            or point["MarkerIndex"] != 0
        ):
            raise UnknownArtifactContext(
                "native projectile marker projection is unsupported"
            )
    # Missing RelativeOffset maps to the declared generic phase-zero convention,
    # not an asserted native struct constructor default.
    play, stop = (
        module["PlayPoint"].get("RelativeOffset", 0.0),
        module["StopPoint"].get("RelativeOffset", 0.0),
    )
    movement = module["ProjectileData"]["MovementMode"]
    reference = movement["ObjectPath"]
    if reference.rpartition(".")[0] != package:
        raise UnknownArtifactContext(
            "native projectile external movement data unavailable"
        )
    entry = body[int(reference.rpartition(".")[2])]
    props = entry.get("Properties", {})
    travel = {"phase_duration": duration, "play_percent": play, "stop_percent": stop}
    if entry["Type"] in ("TFTFixedSpeedMovement", "TFTFixedSpeedWithHeightMovement"):
        if profile.model_geometry is None:
            raise UnknownArtifactContext("native projectile world geometry is unknown")
        travel.update(
            mode="fixed_speed",
            speed_native=props["MoveSpeed"],
            world_units_per_hex=profile.model_geometry["world_units_per_hex"],
            height_native=props["Height"]
            if entry["Type"].endswith("WithHeightMovement")
            else 0.0,
        )
    elif entry["Type"] == "TFTFixedTimeWithHeightMovement":
        travel.update(
            mode="fixed_time",
            duration=duration * (stop - play),
            height_native=props["Height"],
        )
    else:
        raise UnknownArtifactContext("native projectile movement class is unsupported")
    return package, freeze_json(travel)


def _program_float_argument(profile, statement_index, function_suffix, argument_index):
    bodies = [
        entry
        for exports in profile.raw["ability_programs"].values()
        for entry in exports
        if entry["Name"].startswith("ExecuteUbergraph_")
    ]
    statements = [
        statement
        for entry in bodies
        for statement in entry.get("ScriptBytecode", ())
        if statement.get("StatementIndex") == statement_index
    ]
    if len(statements) != 1:
        raise UnknownArtifactContext("native typed call statement is not unique")
    calls = []

    def visit(value):
        if isinstance(value, Mapping):
            if value.get("Token") in ("EX_CallMath", "EX_FinalFunction") and value.get(
                "Function", {}
            ).get("ObjectName", "").endswith(":" + function_suffix + "'"):
                calls.append(value)
            for child in value.values():
                visit(child)
        elif isinstance(value, (tuple, list)):
            for child in value:
                visit(child)

    visit(statements[0])
    if len(calls) != 1 or not 0 <= argument_index < len(calls[0]["Parameters"]):
        raise UnknownArtifactContext("native typed call argument binding differs")
    argument = calls[0]["Parameters"][argument_index]
    if argument.get("Token") != "EX_FloatConst":
        raise UnknownArtifactContext("native typed float argument is not literal")
    return _number(argument["Value"], "native call float")

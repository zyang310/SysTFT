"""Source-bound fourth combat level values and generic fourth principals.

Owned star stays 1..3 (doc 99 entry 161.80). A unit reaches combat level 4
only through a native level provider, and the provider refuses unless the
champion's fourth principal is approved. Approval for a generic principal
needs both a complete source table (data) and a code-owned audit of the
engine module that implements the ability (``GENERIC_FOURTH_EFFECTS``).
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

# Effect IDs whose engine module was audited for fourth-level reads: per-level
# values come only through EffectContext.param on the ability's own params at
# the combat level, no owned-star read, and Level>=3 source branches are >=3.
# Each entry is approved only together with its level-4 cast test.
GENERIC_FOURTH_EFFECTS: frozenset[str] = frozenset({
    "ability_DA_18_ElderDragon",
    "ability_DA_18_Teemo",
    "ability_DA_Brambleback18",
    "ability_DA_CrimsonRaptor18",
    "ability_DA_Krug18",
    "ability_DA_Sentinel18",
    "ability_DA_18_Yorick",
    "ability_DA_18_Zyra",
    "ability_DA_18_Azir",
    "ability_DA_18_MasterYi_AD",
    "ability_DA_18_Alune",
    "ability_DA_18_LeBlanc",
    "ability_DA_18_Ornn",
    "ability_DA_18_Ahri",
    "ability_DA_18_Akali_AD",
    "ability_DA_18_Alistar",
    "ability_DA_18_Aphelios",
    "ability_DA_18_Ashe",
    "ability_DA_18_Caitlyn",
    "ability_DA_18_Camille",
    "ability_DA_18_Cassiopeia",
    "ability_DA_18_Diana",
    "ability_DA_18_Elise",
    "ability_DA_18_Ezreal",
    "ability_DA_18_GnarSmall",
    "ability_DA_18_Hecarim",
    "ability_DA_18_Ivern",
    "ability_DA_18_Kennen",
    "ability_DA_18_KhaZix",
    "ability_DA_18_Kobuko",
    "ability_DA_18_Leona",
    "ability_DA_18_Lillia",
    "ability_DA_18_Malphite",
    "ability_DA_18_Maokai",
    "ability_DA_18_Morgana",
    "ability_DA_18_Rakan",
    "ability_DA_18_Rammus",
    "ability_DA_18_RekSai",
    "ability_DA_18_Rengar",
    "ability_DA_18_Sejuani",
    "ability_DA_18_Sentry",
    "ability_DA_18_Sett",
    "ability_DA_18_Shen",
    "ability_DA_18_Sivir",
    "ability_DA_18_Soraka",
    "ability_DA_18_Tristana",
    "ability_DA_18_Varus",
    "ability_DA_18_Veigar",
    "ability_DA_18_Warwick",
    "ability_DA_18_Xayah",
    "ability_DA_18_Yunara",
    "ability_DA_Amumu18",
    "ability_DA_Cinderling18",
    "ability_DA_Draven18",
    "ability_DA_Fiddlesticks18",
    "ability_DA_Gromp18_AP",
    "ability_DA_Karma18",
    "ability_DA_KogMaw18_AD",
    "ability_DA_Lux18_Base",
    "ability_DA_Murkwolf18",
    "ability_DA_Nidalee18_AP",
    "ability_DA_Scuttlecrab18",
    "ability_DA_Taric18",
    "ability_DA_Vi18",
})

# Native LevelMax (doc 99 entry 161.70); owned star stays 1..3 (schema.STAR_LEVELS).
COMBAT_LEVEL_MAX = 4

_FIELDS = {"EffectID", "Values", "Rows", "NativeValues", "NativeRows", "Unresolved", "Unread"}


@dataclass(frozen=True)
class NativeFourthPrincipal:
    data_id: str
    effect_id: str
    values: Mapping[str, float]
    rows: Mapping[str, tuple[str, ...]]
    unresolved: tuple[str, ...]
    # Installed per-level params no engine code reads; they need no level-4 value.
    unread: tuple[str, ...] = ()
    # Level-4 values for 3-entry arrays inside an ability's native namespace.
    native_values: Mapping[str, Mapping[str, float]] = MappingProxyType({})
    native_rows: Mapping[str, Mapping[str, tuple[str, ...]]] = MappingProxyType({})

    def __post_init__(self):
        for name in (self.data_id, self.effect_id):
            if type(name) is not str or not name or name != name.strip():
                raise ValueError("fourth principal identity must be explicit")
        if not isinstance(self.values, Mapping) or not isinstance(self.rows, Mapping):
            raise ValueError("fourth principal values and rows must be mappings")
        if set(self.values) != set(self.rows):
            raise ValueError("every fourth value needs its source rows")
        for key, value in self.values.items():
            if type(key) is not str or type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f"fourth value {key!r} must be a finite number")
        for key, rows in self.rows.items():
            if (type(rows) is not tuple or not rows
                    or any(type(r) is not str or ":" not in r for r in rows)):
                raise ValueError(f"fourth value {key!r} needs package:row provenance")
        if (type(self.unresolved) is not tuple
                or any(type(k) is not str for k in self.unresolved)
                or len(set(self.unresolved)) != len(self.unresolved)):
            raise ValueError("unresolved fourth keys must be unique strings")
        if (type(self.unread) is not tuple or any(type(k) is not str for k in self.unread)
                or len(set(self.unread)) != len(self.unread)):
            raise ValueError("unread fourth keys must be unique strings")
        groups = (set(self.values), set(self.unresolved), set(self.unread))
        if any(a & b for i, a in enumerate(groups) for b in groups[i + 1:]):
            raise ValueError("a fourth key cannot be in more than one of values/unresolved/unread")
        if (not isinstance(self.native_values, Mapping) or not isinstance(self.native_rows, Mapping)
                or set(self.native_values) != set(self.native_rows)):
            raise ValueError("native fourth values need their namespace rows")
        frozen_values, frozen_rows = {}, {}
        for namespace, values in self.native_values.items():
            rows = self.native_rows[namespace]
            if (not isinstance(values, Mapping) or not isinstance(rows, Mapping)
                    or set(values) != set(rows) or not values):
                raise ValueError(f"native fourth namespace {namespace!r} malformed")
            for key, value in values.items():
                if type(value) not in (int, float) or not math.isfinite(value):
                    raise ValueError(f"native fourth value {namespace}.{key} must be finite")
                if type(rows[key]) is not tuple or not rows[key]:
                    raise ValueError(f"native fourth value {namespace}.{key} needs provenance")
            frozen_values[namespace] = MappingProxyType({k: float(v) for k, v in values.items()})
            frozen_rows[namespace] = MappingProxyType(dict(rows))
        object.__setattr__(self, "native_values", MappingProxyType(frozen_values))
        object.__setattr__(self, "native_rows", MappingProxyType(frozen_rows))
        object.__setattr__(self, "values", MappingProxyType({k: float(v) for k, v in self.values.items()}))
        object.__setattr__(self, "rows", MappingProxyType(dict(self.rows)))

    def __deepcopy__(self, memo):
        return self


@dataclass(frozen=True)
class NativeFourthCatalog:
    principals: Mapping[str, NativeFourthPrincipal]
    source_sha256: Mapping[str, str]

    def __deepcopy__(self, memo):
        return self


def parse_fourth_catalog(raw) -> NativeFourthCatalog:
    if not isinstance(raw, Mapping) or set(raw) != {"version", "basis", "source_epoch", "source_sha256", "principals"}:
        raise ValueError("fourth level catalog fields differ")
    if type(raw["version"]) is not int or raw["version"] != 1:
        raise ValueError("unsupported fourth level catalog version")
    sources = raw["source_sha256"]
    if (not isinstance(sources, Mapping) or not sources
            or any(type(v) is not str or len(v) != 64 for v in sources.values())):
        raise ValueError("fourth level catalog needs source hashes")
    principals = {}
    if not isinstance(raw["principals"], Mapping) or not raw["principals"]:
        raise ValueError("fourth level catalog needs principals")
    for ident, row in raw["principals"].items():
        if not isinstance(row, Mapping) or set(row) != _FIELDS:
            raise ValueError(f"fourth principal {ident} fields differ")
        if (not isinstance(row["Rows"], Mapping) or not isinstance(row["Unresolved"], list)
                or not isinstance(row["Unread"], list)):
            raise ValueError(f"fourth principal {ident} rows/unresolved malformed")
        for value in row["Values"].values() if isinstance(row["Values"], Mapping) else ():
            if type(value) is bool:
                raise ValueError(f"fourth principal {ident} has a boolean value")
        principals[ident] = NativeFourthPrincipal(
            ident, row["EffectID"], dict(row["Values"]),
            {k: tuple(v) if isinstance(v, list) else v for k, v in row["Rows"].items()},
            tuple(row["Unresolved"]), tuple(row["Unread"]),
            {ns: dict(v) for ns, v in row["NativeValues"].items()},
            {ns: {k: tuple(r) for k, r in v.items()} for ns, v in row["NativeRows"].items()})
    return NativeFourthCatalog(MappingProxyType(principals), MappingProxyType(dict(sources)))


def per_level_keys(params) -> set[str]:
    return {key for key, value in params.items()
            if isinstance(value, (list, tuple)) and len(value) == 3}


def principal_for(data, champion):
    """The loaded fourth principal for this champion ID and its current ability."""
    catalog = getattr(data, "native_fourth_levels", None)
    ability = champion.ability
    if catalog is None or ability is None:
        return None
    entry = catalog.principals.get(champion.id)
    if entry is None and getattr(champion, "pool_parent", None) is not None:
        from engine.set18_lux import approved_form

        parent = data.champions.get(champion.pool_parent)
        if approved_form(champion) and parent is not None and parent.ability == ability:
            entry = catalog.principals.get(parent.id)
    if entry is None or entry.effect_id != ability.effect_id:
        return None
    return entry


def native_per_level_keys(params) -> set[tuple[str, str]]:
    return {(namespace, key) for namespace, body in params.items() if isinstance(body, Mapping)
            for key, value in body.items()
            if isinstance(value, (list, tuple)) and len(value) == 3
            and all(type(x) in (int, float) for x in value)}


def generic_fourth_approved(champion, data) -> bool:
    entry = principal_for(data, champion)
    if (entry is None or entry.effect_id not in GENERIC_FOURTH_EFFECTS or entry.unresolved
            or champion.native_level_profile is None):
        return False
    if not per_level_keys(champion.ability.params) - set(entry.unread) <= set(entry.values):
        return False
    covered = {(ns, key) for ns, values in entry.native_values.items() for key in values}
    return native_per_level_keys(champion.ability.params) - DOMAIN_DECLARATIONS_KEYS <= covered


# Native-namespace arrays that declare a level domain rather than a magnitude.
DOMAIN_DECLARATIONS_KEYS = frozenset({("TeemoNative", "CombatLevels")})


def level_value(sim, unit, namespace, key, values, level):
    """One native-namespace magnitude at a combat level; never the 3-star value at 4."""
    from engine.native_levels import UnsupportedNativeLevel

    if type(level) is not int or not 1 <= level <= COMBAT_LEVEL_MAX:
        raise UnsupportedNativeLevel(f"combat level {level!r} outside 1..{COMBAT_LEVEL_MAX}")
    if level <= len(values):
        return values[level - 1]
    entry = principal_for(sim.data, unit.champion)
    if entry is not None:
        value = entry.native_values.get(namespace, {}).get(key)
        if value is not None:
            return value
    raise UnsupportedNativeLevel(f"{unit.champion.id} has no source fourth value for {namespace}.{key}")


def fourth_principal_approved(champion, data) -> bool:
    """Whether code and data admit this champion at combat level 4."""
    if generic_fourth_approved(champion, data):
        return True
    import engine.combat  # noqa: F401  (bespoke principals register on import)
    from engine.native_levels import _fourth_principal_approved
    from engine.unit import UnitInstance

    if champion.ability is None or champion.native_level_profile is None:
        return False
    return _fourth_principal_approved(UnitInstance(champion, star_level=3), data)


def fourth_param(ctx, key, value):
    """Level-4 read of one ability param; never falls back to the 3-star value."""
    from engine.native_levels import UnsupportedNativeLevel

    champion = ctx.source.champion
    ability = champion.ability
    entry = principal_for(ctx.sim.data, champion)
    if entry is not None and ctx.params is ability.params and key in entry.values:
        return entry.values[key]
    if isinstance(value, (list, tuple)):
        raise UnsupportedNativeLevel(f"{champion.id} has no source fourth value for {key}")
    return value

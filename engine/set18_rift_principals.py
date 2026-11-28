"""Native Rift1–3 principals with explicit161.69 geometry/lifecycle projection.

Plain exports only: legacy wrappers and shared hooks are owned by combat's
registry. Complete fourth source rows are validated and archived, never used
as implicit fourth-star runtime coverage.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from math import hypot, isfinite
from types import MappingProxyType

from engine.effects import consume_native_cast
from engine.native_fourth import level_value
from engine.offgrid_companions import hex_point, manager
from engine.stats import StatBonuses
from engine.unit import StatusEffect

NAMESPACES = ("SentinelNative", "KrugNative", "MamaNative")
COMMON = {
    "Version",
    "NativeDefaultBoardSlotSize",
    "APNormalizer",
    "DamageSourceTag",
    "DamageTags",
    "DamageCritCondition",
}
FIELDS = {
    "SentinelNative": COMMON
    | {
        "Shield",
        "Damage",
        "ShieldHealthRatio",
        "ShieldDuration",
        "RawKnockupDuration",
        "KnockupEffectLevel",
        "KnockupDuration",
        "ManaReaveFlat",
        "BlueManaRegen",
        "BlueStackLimit",
        "CastDuration",
        "WaveStartDelay",
        "CastUnlockDelay",
        "LineLength",
        "LineWidth",
        "ProjectileMoveSpeed",
        "ProjectileHalfLength",
        "ProjectileHalfWidth",
        "ProjectileLinger",
        "BlueIncludesSource",
        "BlueIncludesDead",
    },
    "KrugNative": COMMON
    | {
        "GrowthHP",
        "Damage",
        "NativeAttackDamageBase",
        "HealthDamageRatio",
        "CastDuration",
        "HitDelay",
        "CastUnlockDelay",
        "ChildDataID",
        "ChildCount",
        "ChildBaseHP",
        "ChildHealthRatio",
        "SlateShieldHealthRatio",
        "SlateTravelDelay",
        "SlateIncludesSource",
        "SlateIncludesDead",
    },
    "MamaNative": COMMON
    | {
        "Damage",
        "NativeAttackDamageBase",
        "ChildDataID",
        "ChildCount",
        "DurationAPCoefficient",
        "CastDuration",
        "SpawnDelay",
        "CastUnlockDelay",
        "CastSpeedClamp",
        "NativeMaximumAttackSpeed",
        "NativeBaseAttackSpeed",
        "AttackStartDelayFraction",
        "AttackLaunchFraction",
        "AttackPhaseDuration",
        "ProjectileMoveSpeed",
        "DespawnDelay",
        "ArmorReduction",
        "SummonerDamageMultByLevel",
        "AttackLoopCount",
        "ParentAttackLoopCount",
    },
}
TABLES = {
    "Shield",
    "Damage",
    "RawKnockupDuration",
    "GrowthHP",
    "NativeAttackDamageBase",
    "ChildBaseHP",
    "SummonerDamageMultByLevel",
}
BOOLS = {
    "BlueIncludesSource",
    "BlueIncludesDead",
    "SlateIncludesSource",
    "SlateIncludesDead",
}
INTS = {
    "Version",
    "KnockupEffectLevel",
    "BlueStackLimit",
    "ChildCount",
    "ParentAttackLoopCount",
}
TEXT = {"ChildDataID", "DamageSourceTag", "DamageCritCondition"}


def _number(value, *, positive=False):
    try:
        good = (
            type(value) in (int, float)
            and isfinite(value)
            and (value > 0 if positive else value >= 0)
        )
    except (OverflowError, ValueError):
        good = False
    if not good:
        raise ValueError("Rift native finite magnitude required")
    return float(value)


def _freeze(value):
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze(part) for key, part in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(part) for part in value)
    return value


def _native(params, namespace, star):
    if not isinstance(params, Mapping):
        raise ValueError("Rift native parameter mapping required")
    if namespace not in params:
        return None
    n = params[namespace]
    if params.get("NativeOwnedCastLock") is not True:
        raise ValueError("Rift runtime-owned cast lock marker required")
    # Combat level 4 is reachable only for an approved fourth principal (161.80).
    if type(star) is not int or star not in (1, 2, 3, 4):
        raise ValueError("Rift native runtime combat level domain is one through four")
    if not isinstance(n, Mapping) or set(n) != FIELDS[namespace]:
        raise ValueError("Rift complete native namespace required")
    if type(n["Version"]) is not int or n["Version"] != 1:
        raise ValueError("Rift native version required")
    for key, value in n.items():
        if key in TABLES:
            if not isinstance(value, (list, tuple)) or len(value) != 4:
                raise ValueError("Rift complete four-row source table required")
            for part in value:
                _number(part, positive=key == "NativeAttackDamageBase")
        elif key in BOOLS:
            if type(value) is not bool:
                raise ValueError("Rift source flags must be actual booleans")
        elif key in INTS:
            if type(value) is not int or value <= 0:
                raise ValueError("Rift positive integral source count required")
            _number(value, positive=True)
        elif key in TEXT:
            if type(value) is not str or not value.strip() or value != value.strip():
                raise ValueError("Rift native source identity required")
        elif key == "DamageTags":
            expected = (
                ("Damage.Specifiers.AppliesOnSpell", "Damage.Specifiers.AOE")
                if namespace == "SentinelNative"
                else ("Damage.Specifiers.AppliesOnSpell",)
            )
            if not isinstance(value, (list, tuple)) or tuple(value) != expected:
                raise ValueError("Rift native spell packet tags required")
        elif key == "CastSpeedClamp":
            if not isinstance(value, (list, tuple)) or len(value) != 2:
                raise ValueError("Rift cast speed bounds required")
            if _number(value[0], positive=True) > _number(value[1], positive=True):
                raise ValueError("Rift cast speed bounds reversed")
        elif key == "AttackLoopCount":
            if type(value) is not int or value != -1:
                raise ValueError(
                    "Rift source mini attack Chrono must loop indefinitely"
                )
        else:
            numeric = _number(
                value,
                positive=key.endswith(("Duration", "Delay", "Speed"))
                or key
                in (
                    "APNormalizer",
                    "NativeDefaultBoardSlotSize",
                    "LineLength",
                    "LineWidth",
                ),
            )
            if key.endswith(("Ratio", "Fraction")) and numeric > 1:
                raise ValueError("Rift native fraction outside zero through one")
    if (
        n["DamageSourceTag"] != "Damage.Source.Unit"
        or n["DamageCritCondition"] != "Damage.CritCondition.RollIfCanSpellCrit"
    ):
        raise ValueError("Rift native parent spell ownership required")
    if n["CastUnlockDelay"] > n["CastDuration"]:
        raise ValueError("Rift cast unlock exceeds source phase")
    delay = n.get("WaveStartDelay", n.get("HitDelay", n.get("SpawnDelay")))
    if delay > n["CastDuration"]:
        raise ValueError("Rift source event outside cast phase")
    return _freeze(n)


def validate_parameters(params, star_level):
    if not isinstance(params, Mapping):
        raise ValueError("Rift native parameter mapping required")
    present = [name for name in NAMESPACES if name in params]
    if len(present) > 1:
        raise ValueError("Rift source namespaces cannot share one principal")
    for namespace in present:
        _native(params, namespace, star_level)


def _identity(sim, unit, generation=None):
    return (
        type(unit.uid) is int
        and type(unit.team) is int
        and unit.team in (0, 1)
        and sim.by_uid.get(unit.uid) is unit
        and any(part is unit for part in sim.units)
        and any(part is unit for part in sim.teams[unit.team])
        and (generation is None or unit._combat_generation == generation)
    )


def _live(sim, unit, generation=None, serial=None):
    return (
        _identity(sim, unit, generation)
        and unit.alive
        and unit.current_hp > 0
        and unit.position in sim.board
        and (serial is None or sim._death_serials.get(unit.uid, 0) == serial)
    )


def _enemy(sim, source, target, *, hidden=False):
    return (
        target is not None
        and _live(sim, target)
        and target.team != source.team
        and (hidden or not target.is_untargetable)
    )


def _remove(unit, status):
    if status is not None and any(part is status for part in unit.status_effects):
        unit.status_effects = [
            part for part in unit.status_effects if part is not status
        ]
        unit._invalidate()


@dataclass
class _State:
    source: object
    generation: int
    namespace: str
    n: Mapping
    job: object | None = None
    cast_lock: StatusEffect | None = None
    mana_lock: StatusEffect | None = None
    growth: StatusEffect | None = None
    growth_coefficient: float = 0
    blue: dict = field(default_factory=dict)
    seen_deaths: set = field(default_factory=set)
    records: list = field(default_factory=list)
    streams: dict = field(default_factory=dict)
    retiring: bool = False


def _state(sim, source, namespace, n):
    states = getattr(sim, "_rift_principal_states", None)
    if states is None:
        states = sim._rift_principal_states = {}
    old = states.get(source.uid)
    if old is not None and (
        old.source is not source or old.generation != source._combat_generation
    ):
        _cancel(sim, old)
        old = None
    if old is None:
        old = _State(source, source._combat_generation, namespace, n)
        states[source.uid] = old
    if old.namespace != namespace or old.n != n:
        raise ValueError("Rift active source contract cannot change")
    return old


def _valid(sim, state, *, serial=None):
    return (
        _live(sim, state.source, state.generation, serial)
        and getattr(sim, "_rift_principal_states", {}).get(state.source.uid) is state
    )


def _paid(sim, state, serial):
    if (
        not _identity(sim, state.source, state.generation)
        or getattr(sim, "_rift_principal_states", {}).get(state.source.uid) is not state
    ):
        return False
    current = sim._death_serials.get(state.source.uid, 0)
    return (
        current == serial and state.source.alive and state.source.current_hp > 0
    ) or (
        current == serial + 1
        and not state.source.alive
        and state.source.current_hp <= 0
    )


def _lock(state, *, mana=True):
    state.cast_lock = StatusEffect("native_rift_cast", stun=True, action_lock=True)
    state.source.add_status(state.cast_lock)
    if mana:
        state.mana_lock = StatusEffect("native_rift_mana", mana_lock=True)
        state.source.add_status(state.mana_lock)


def _unlock(state, *, mana=True):
    _remove(state.source, state.cast_lock)
    state.cast_lock = None
    if mana:
        _remove(state.source, state.mana_lock)
        state.mana_lock = None


def _cancel(sim, state):
    state.job = None
    state.streams.clear()
    _unlock(state)
    if state.records:
        for record in tuple(state.records):
            manager(sim).remove(record)
        state.records.clear()
    state.retiring = False


def _ap(state):
    return _number(state.source.derived_stats().ability_power) / state.n["APNormalizer"]


def _ad(state):
    star = state.source.combat_level
    if type(star) is not int or star not in (1, 2, 3, 4):
        raise ValueError("Rift live source combat level domain differs")
    return (
        _number(state.source.derived_stats().attack_damage)
        / state.n["NativeAttackDamageBase"][star - 1]
    )


def cast_admission(sim, source):
    ability = source.champion.ability
    if ability is None or not any(name in ability.params for name in NAMESPACES):
        return True
    validate_parameters(ability.params, source.combat_level)
    if not _live(sim, source) or source.is_stunned:
        return False
    if "MamaNative" in ability.params:
        _summoner(sim, source, _native(ability.params, "MamaNative", source.combat_level))
    if "KrugNative" in ability.params:
        _krug_catalog(
            sim, source, _native(ability.params, "KrugNative", source.combat_level)
        )
    state = getattr(sim, "_rift_principal_states", {}).get(source.uid)
    own = (
        state is not None
        and state.source is source
        and state.generation == source._combat_generation
    )
    return (
        _live(sim, source) and not source.is_stunned and (not own or state.job is None)
    )


def combat_start(ctx):
    validate_parameters(ctx.params, ctx.star_level)
    for namespace in NAMESPACES:
        n = _native(ctx.params, namespace, ctx.star_level)
        if n is not None and _live(ctx.sim, ctx.source):
            _state(ctx.sim, ctx.source, namespace, n)
            if namespace == "MamaNative" and not getattr(
                ctx.sim, "_rift_mama_observer", False
            ):
                ctx.sim._attack_session_observers.append(_attack_session_started)
                ctx.sim._rift_mama_observer = True


def _entry(ctx, namespace):
    n = _native(ctx.params, namespace, ctx.star_level)
    if n is None:
        return None, False
    if not _live(ctx.sim, ctx.source) or ctx.source.is_stunned:
        return None, True
    state = _state(ctx.sim, ctx.source, namespace, n)
    if state.job is not None:
        return None, True
    return state, True


def _point(sim, unit, n):
    return hex_point(sim.board, unit.position, n["NativeDefaultBoardSlotSize"])


def _projection(point, origin, direction):
    x, y = point[0] - origin[0], point[1] - origin[1]
    return x * direction[0] + y * direction[1], abs(x * direction[1] - y * direction[0])


def _line(sim, state):
    source, n = state.source, state.n
    origin = _point(sim, source, n)
    enemies = sorted(
        (unit for unit in sim.enemies_of(source) if _enemy(sim, source, unit)),
        key=lambda unit: unit.uid,
    )
    candidates = []
    for target in enemies:
        point = _point(sim, target, n)
        length = hypot(point[0] - origin[0], point[1] - origin[1])
        if length <= 0:
            continue
        direction = ((point[0] - origin[0]) / length, (point[1] - origin[1]) / length)
        score = sum(
            0 <= along <= n["LineLength"] and across <= n["LineWidth"] / 2
            for along, across in (
                _projection(_point(sim, unit, n), origin, direction) for unit in enemies
            )
        )
        candidates.append((-score, length, target.uid, direction))
    return origin, min(candidates)[-1] if candidates else None


def _blue(ctx, state):
    if not ctx.source.alpha_active or not consume_native_cast(ctx):
        return
    n, sim = state.n, ctx.sim
    for target in sorted(sim.allies_of(ctx.source), key=lambda unit: unit.uid):
        if not _live(sim, target) or (
            target is ctx.source and not n["BlueIncludesSource"]
        ):
            continue
        old = state.blue.get(target.uid)
        if (
            old is None
            or old[0] is not target
            or old[1] != target._combat_generation
            or not any(part is old[2] for part in target.status_effects)
        ):
            status = StatusEffect("native_sentinel_blue", provider_uid=ctx.source.uid)
            target.add_status(status)
            count = 0
        else:
            _, _, status, count = old
        count = min(count + 1, n["BlueStackLimit"])
        status.bonuses = StatBonuses(
            {"mana_regen": _number(count * n["BlueManaRegen"])}
        )
        target._invalidate()
        state.blue[target.uid] = (target, target._combat_generation, status, count)


def sentinel_cast(ctx):
    from engine import resources
    from engine.combat import DamageType

    state, handled = _entry(ctx, "SentinelNative")
    if state is None:
        return handled
    sim, source, n = ctx.sim, ctx.source, state.n
    shield = _number(
        level_value(sim, source, "SentinelNative", "Shield", n["Shield"], ctx.star_level) * _ap(state)
        + n["ShieldHealthRatio"] * source.derived_stats().max_health
    )
    origin, direction = _line(sim, state)
    token, serial = object(), sim._death_serials.get(source.uid, 0)
    state.job = token
    sim.apply_shield(
        source, shield, n["ShieldDuration"], source_label="native_sentinel_shield"
    )
    _blue(ctx, state)
    _lock(state)

    def unlock():
        if state.job is token and _identity(sim, source, state.generation):
            state.job = None
            _unlock(state)

    def wave():
        if (
            not _valid(sim, state, serial=serial)
            or state.job is not token
            or direction is None
        ):
            return
        for target in sorted(sim.enemies_of(source), key=lambda unit: unit.uid):
            if not _enemy(sim, source, target, hidden=True):
                continue
            along, across = _projection(_point(sim, target, n), origin, direction)
            if not 0 <= along <= n["LineLength"] or across > n["LineWidth"] / 2:
                continue
            generation, target_serial = (
                target._combat_generation,
                sim._death_serials.get(target.uid, 0),
            )

            def impact(
                target=target, generation=generation, target_serial=target_serial
            ):
                if (
                    not _paid(sim, state, serial)
                    or not _live(sim, target, generation, target_serial)
                    or target.team == source.team
                ):
                    return
                along_now, across_now = _projection(
                    _point(sim, target, n), origin, direction
                )
                if (
                    not 0 <= along_now <= n["LineLength"]
                    or across_now > n["LineWidth"] / 2
                ):
                    return

                def connected(result):
                    if result.connected and _live(
                        sim, target, generation, target_serial
                    ):
                        sim.apply_stun(
                            target,
                            n["KnockupDuration"],
                            source_label="native_sentinel_knockup",
                        )
                        resources.apply_mana_reave(
                            sim, source, target, n["ManaReaveFlat"]
                        )

                sim.deal_damage(
                    source,
                    target,
                    _number(level_value(sim, source, "SentinelNative", "Damage", n["Damage"], ctx.star_level) * _ap(state)),
                    DamageType.MAGIC,
                    source_label="native_sentinel_wave",
                    can_crit=True,
                    is_attack=False,
                    damage_source_tag=n["DamageSourceTag"],
                    on_connected=connected,
                )

            sim.schedule_effect(along / n["ProjectileMoveSpeed"], impact)

    sim.schedule_effect(n["WaveStartDelay"], wave)
    sim.schedule_effect(n["CastUnlockDelay"], unlock)
    return True


def _refresh_growth(sim, state):
    if state.growth is None or not _identity(sim, state.source, state.generation):
        return
    amount = _number(state.growth_coefficient * _ap(state))
    if state.growth.bonuses.get("health") == amount:
        return
    before = state.source.derived_stats().max_health
    state.growth.bonuses = StatBonuses({"health": amount})
    state.source._invalidate()
    sim.allocate_max_health_delta(state.source, before)


def _krug_catalog(sim, source, n):
    from engine.combat_children import CombatChildCatalog

    catalog = getattr(sim.data, "combat_children", None)
    if not isinstance(catalog, CombatChildCatalog):
        raise ValueError("Rift Krug requires its typed physical child catalog")
    profile = catalog.profile(n["ChildDataID"])
    if (
        profile.parent_data_id != source.champion.id
        or sim.data.champions.get(profile.parent_data_id) is not source.champion
    ):
        raise ValueError("Rift Krug child catalog original parent binding differs")
    return profile


def krug_cast(ctx):
    from engine.combat import DamageType

    state, handled = _entry(ctx, "KrugNative")
    if state is None:
        return handled
    sim, source, n = ctx.sim, ctx.source, state.n
    _krug_catalog(sim, source, n)
    coefficient = _number(state.growth_coefficient
                          + level_value(sim, source, "KrugNative", "GrowthHP", n["GrowthHP"], ctx.star_level))
    _number(coefficient * _ap(state))
    if state.growth is None:
        state.growth = StatusEffect("native_krug_growth")
        source.add_status(state.growth)
    state.growth_coefficient = coefficient
    _refresh_growth(sim, state)
    token, serial = object(), sim._death_serials.get(source.uid, 0)
    state.job = token
    _lock(state)

    def hit():
        if state.job is not token or not _valid(sim, state, serial=serial):
            return
        _refresh_growth(sim, state)
        target = ctx.target
        if not _enemy(sim, source, target):
            target = sim._select_target(source)
        if _enemy(sim, source, target):
            amount = _number(
                level_value(sim, source, "KrugNative", "Damage", n["Damage"], ctx.star_level) * _ad(state)
                + n["HealthDamageRatio"] * source.derived_stats().max_health
            )
            sim.deal_damage(
                source,
                target,
                amount,
                DamageType.PHYSICAL,
                can_crit=True,
                is_attack=False,
                source_label="native_krug_strike",
                damage_source_tag=n["DamageSourceTag"],
            )

    def unlock():
        if state.job is token and _identity(sim, source, state.generation):
            state.job = None
            _unlock(state)

    sim.schedule_effect(n["HitDelay"], hit)
    sim.schedule_effect(n["CastUnlockDelay"], unlock)
    return True


def _slate(sim, source, generation, serial, n):
    for target in sorted(sim.allies_of(source), key=lambda unit: unit.uid):
        if not _live(sim, target) or (
            target is source and not n["SlateIncludesSource"]
        ):
            continue
        target_generation, target_serial = (
            target._combat_generation,
            sim._death_serials.get(target.uid, 0),
        )

        def arrival(
            target=target,
            target_generation=target_generation,
            target_serial=target_serial,
        ):
            if (
                not _identity(sim, source, generation)
                or source.alive
                or source.current_hp > 0
                or sim._death_serials.get(source.uid, 0) != serial
                or not _live(sim, target, target_generation, target_serial)
                or target.team != source.team
            ):
                return
            state = getattr(sim, "_rift_principal_states", {}).get(source.uid)
            if (
                state is not None
                and state.source is source
                and state.namespace == "KrugNative"
            ):
                _refresh_growth(sim, state)
            sim.apply_shield(
                target,
                _number(
                    source.derived_stats().max_health * n["SlateShieldHealthRatio"]
                ),
                None,
                source_label="native_krug_slate",
            )

        sim.schedule_effect(n["SlateTravelDelay"], arrival)


def _slate_child(sim, child, n):
    associations = getattr(sim, "_rift_slate_children", None)
    if associations is None:
        associations = sim._rift_slate_children = {}
    associations[child.uid] = (child, child._combat_generation, n, set())


def child_died(sim, child):
    association = getattr(sim, "_rift_slate_children", {}).get(child.uid)
    if association is None:
        return
    original, generation, n, seen = association
    serial = sim._death_serials.get(child.uid, 0)
    if (
        original is not child
        or not _identity(sim, child, generation)
        or child.alive
        or serial in seen
    ):
        return
    seen.add(serial)
    _slate(sim, child, generation, serial, n)


def periodic(ctx):
    for namespace in NAMESPACES:
        n = _native(ctx.params, namespace, ctx.star_level)
        if n is None or not _identity(ctx.sim, ctx.source):
            continue
        state = _state(ctx.sim, ctx.source, namespace, n)
        if namespace == "KrugNative":
            _refresh_growth(ctx.sim, state)
        elif namespace == "MamaNative":
            if not _valid(ctx.sim, state):
                _cancel(ctx.sim, state)
            else:
                for record in state.records:
                    if manager(ctx.sim).valid(record, include_retiring=True):
                        record.position = _point(ctx.sim, ctx.source, n)


def unit_died(ctx):
    from engine.combat_children import spawn_child

    for namespace in NAMESPACES:
        n = _native(ctx.params, namespace, ctx.star_level)
        if n is None or not _identity(ctx.sim, ctx.source):
            continue
        sim, source = ctx.sim, ctx.source
        state = _state(sim, source, namespace, n)
        serial = sim._death_serials.get(source.uid, 0)
        if source.alive or source.current_hp > 0 or serial in state.seen_deaths:
            continue
        state.seen_deaths.add(serial)
        _cancel(sim, state)
        if namespace == "KrugNative":
            _refresh_growth(sim, state)
            selected = source.alpha_active
            if selected:
                _slate(sim, source, state.generation, serial, n)
            for ordinal in range(n["ChildCount"]):
                _refresh_growth(sim, state)
                health = _number(
                    level_value(sim, source, namespace, "ChildBaseHP", n["ChildBaseHP"], ctx.star_level)
                    + n["ChildHealthRatio"] * source.derived_stats().max_health
                )

                def admitted(child, selected=selected, sim=sim, n=n):
                    if selected:
                        _slate_child(sim, child, n)

                spawn_child(
                    sim,
                    source,
                    data_id=n["ChildDataID"],
                    health=health,
                    # The child keeps the parent's owned star (P-child, 161.80).
                    star_level=source.star_level,
                    ordinal=ordinal,
                    on_admitted=admitted,
                    parent_death_serial=serial,
                )


def _summoner(sim, source, n):
    bp = sim.trait_states[source.team].active.get("DA_18_Summoner")
    if bp is None:
        return n["SummonerDamageMultByLevel"][0]
    value = bp.params.get("NativeChildSummoner")
    if (
        not isinstance(value, Mapping)
        or not {"Version", "DamageMult"} <= set(value)
        or set(value) - {"Version", "DamageMult", "YorickHealthMult"}
        or type(value.get("Version")) is not int
        or value["Version"] != 1
    ):
        raise ValueError("Rift source-bound native child Summoner required")
    result = _number(value.get("DamageMult"), positive=True)
    # Native levels include inactive0; count must bind one actual source tier.
    definition = sim.data.traits.get("DA_18_Summoner")
    tiers = definition.breakpoints if definition is not None else ()
    level = next(
        (
            i + 1
            for i, part in enumerate(tiers)
            if type(bp.count) is int and part.count == bp.count
        ),
        None,
    )
    if (
        level is None
        or level >= len(n["SummonerDamageMultByLevel"])
        or result != n["SummonerDamageMultByLevel"][level]
    ):
        raise ValueError("Rift native Summoner tier damage binding differs")
    if "YorickHealthMult" in value:
        reviewed = tiers[level - 1].params.get("NativeChildSummoner")
        if (
            not isinstance(reviewed, Mapping)
            or "YorickHealthMult" not in reviewed
            or _number(value["YorickHealthMult"], positive=True)
            != _number(reviewed["YorickHealthMult"], positive=True)
        ):
            raise ValueError("Rift adjacent native Summoner health binding differs")
    return result


def _mama_present(sim, state, record):
    return (
        _valid(sim, state)
        and not state.retiring
        and record in state.records
        and manager(sim).valid(record)
        and state.job is not None
    )


def _attack_session_started(sim, source, target, session):
    if not sim.attack_session_active(session) or session.source is not source:
        return
    ability = source.champion.ability
    if ability is None or "MamaNative" not in ability.params:
        return
    n = _native(ability.params, "MamaNative", source.combat_level)
    state = _state(sim, source, "MamaNative", n)
    if not _valid(sim, state) or state.retiring:
        return
    for record in tuple(state.records):
        if not _mama_present(sim, state, record):
            continue
        token = object()
        state.streams[record.serial] = token

        def valid(record=record, token=token):
            return (
                _mama_present(sim, state, record)
                and state.streams.get(record.serial) is token
                and sim.attack_session_active(session)
            )

        speed = _number(source.derived_stats().attack_speed, positive=True)

        def begin(record=record, valid=valid):
            if not valid():
                return
            period = 1 / _number(source.derived_stats().attack_speed, positive=True)

            def launch():
                if not valid():
                    return
                target_now = sim.current_attack_target(source)
                if _enemy(sim, source, target_now):
                    from engine.combat import DamageType

                    star = source.combat_level  # launch snapshot of a paid projectile
                    multiplier = _summoner(sim, source, n)
                    generation, target_serial = (
                        target_now._combat_generation,
                        sim._death_serials.get(target_now.uid, 0),
                    )
                    origin, point = record.position, _point(sim, target_now, n)

                    def impact():
                        # Paid projectile lifetime is association-owned, not a
                        # new action check; session end alone does not erase it.
                        if (
                            _mama_present(sim, state, record)
                            and _live(sim, target_now, generation, target_serial)
                            and target_now.team != source.team
                        ):
                            raw = _number(
                                level_value(sim, source, "MamaNative", "Damage", n["Damage"], star)
                                * _ad(state) * multiplier
                            )
                            sim.deal_damage(
                                source,
                                target_now,
                                raw,
                                DamageType.PHYSICAL,
                                can_crit=True,
                                is_attack=False,
                                source_label="native_mama_mini",
                                damage_source_tag=n["DamageSourceTag"],
                            )

                    sim.schedule_effect(
                        hypot(point[0] - origin[0], point[1] - origin[1])
                        / n["ProjectileMoveSpeed"],
                        impact,
                    )
                sim.schedule_effect(period, launch)

            sim.schedule_effect(n["AttackLaunchFraction"] * period, launch)

        sim.schedule_effect(n["AttackStartDelayFraction"] / speed, begin)


def mama_cast(ctx):
    state, handled = _entry(ctx, "MamaNative")
    if state is None:
        return handled
    sim, source, n = ctx.sim, ctx.source, state.n
    _summoner(sim, source, n)
    speed = _number(source.derived_stats().attack_speed, positive=True)
    low, high = n["CastSpeedClamp"]
    span = n["NativeMaximumAttackSpeed"] - n["NativeBaseAttackSpeed"]
    if span <= 0:
        raise ValueError("Rift native Mama AS map domain must be positive")
    playrate = low + (high - low) * max(
        0.0, min(1.0, (speed - n["NativeBaseAttackSpeed"]) / span)
    )
    token, serial = object(), sim._death_serials.get(source.uid, 0)
    state.job = token
    state.retiring = False
    _lock(state)

    def remove():
        if state.job is token and _identity(sim, source, state.generation):
            _cancel(sim, state)

    def retire():
        if state.job is not token or not _valid(sim, state, serial=serial):
            return
        state.retiring = True
        state.streams.clear()
        for record in state.records:
            manager(sim).retire(record)
        sim.schedule_effect(n["DespawnDelay"], remove)

    def spawn():
        if state.job is not token or not _valid(sim, state, serial=serial):
            return
        duration = _number(n["DurationAPCoefficient"] * _ap(state))
        for _ in range(n["ChildCount"]):
            state.records.append(
                manager(sim).create(source, n["ChildDataID"], _point(sim, source, n))
            )
        sim.schedule_effect(duration, retire)

    def unlock():
        if state.job is token and _identity(sim, source, state.generation):
            _unlock(state, mana=False)

    sim.schedule_effect(n["SpawnDelay"] / playrate, spawn)
    sim.schedule_effect(n["CastUnlockDelay"] / playrate, unlock)
    return True


def physical_post_apply(ctx):
    from engine.combat import DamageType

    n = _native(ctx.params, "MamaNative", ctx.star_level)
    if n is None:
        return False
    if (
        ctx.trigger_effects
        and ctx.source.alpha_active
        and _live(ctx.sim, ctx.source)
        and ctx.target is not None
        and _identity(ctx.sim, ctx.target)
        and ctx.target.team != ctx.source.team
        and ctx.damage_type is DamageType.PHYSICAL
    ):
        ctx.target.add_status(
            StatusEffect(
                "native_mama_orange",
                provider_uid=ctx.source.uid,
                bonuses=StatBonuses({"armor": -n["ArmorReduction"]}),
            )
        )
    return True


def attack_started(ctx, session):
    """Optional explicit session adapter; automatic start subscribes once."""
    _attack_session_started(ctx.sim, ctx.source, ctx.target, session)

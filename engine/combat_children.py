"""Source-typed combat-only physical children (doc 99 entry 161.69).

Nearest-free Hex ties, source ASC projection and synchronous admission are
explicit simulator conventions. These bodies never enter a player's pool or
inventory. A dead original parent is attribution, not a child lifetime fence.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from math import isfinite
from types import MappingProxyType

from engine.hexgrid import Hex, distance
from engine.schema import ChampionDef, ChampionStats
from engine.stats import StatBonuses
from engine.unit import StatusEffect

PARENTS = {"DA_Krug18_MiniKrug": "DA_Krug18", "DA_18_Yorick_Spirit": "DA_18_Yorick"}
PROFILE_FIELDS = frozenset(
    (
        "data_id",
        "parent_data_id",
        "display_name",
        "health_base_by_level",
        "attack_damage_by_level",
        "armor",
        "magic_resist",
        "attack_speed",
        "attack_range",
        "movement_speed",
        "crit_chance",
        "crit_damage",
        "mana_per_attack",
        "team_slots",
        "tactician_damage",
        "damage_source_tag",
        "manaless",
        "ignore_star_scaling",
        "native_attack_damage_base",
        "native_ability_power_base",
        "lifetime",
        "source_fourth_star_archived",
        "ceremony",
    )
)
CEREMONY_FIELDS = frozenset(
    (
        "owner",
        "phase_duration",
        "targetable_delay",
        "unlock_delay",
        "untargetable_safety_duration",
        "taunt_at_targetable",
        "action_lock",
    )
)
_PLAN_TOKEN = object()


def _number(value, name, *, positive=False):
    try:
        valid = type(value) in (int, float) and isfinite(value) and value >= 0
    except (ValueError, OverflowError):
        valid = False
    if not valid or (positive and value <= 0):
        raise ValueError(f"combat child {name} must be finite and valid")
    return float(value)


def _keys(value, expected, name):
    if not isinstance(value, Mapping) or set(value) != set(expected):
        raise ValueError(f"combat child {name} fields differ")


@dataclass(frozen=True)
class ChildCeremony:
    owner: str
    phase_duration: float
    targetable_delay: float | None
    unlock_delay: float
    untargetable_safety_duration: float | None
    taunt_at_targetable: bool
    action_lock: bool


@dataclass(frozen=True)
class CombatChildProfile:
    data_id: str
    parent_data_id: str
    display_name: str
    health_base_by_level: tuple[float, ...]
    attack_damage_by_level: tuple[float, ...]
    armor: float
    magic_resist: float
    attack_speed: float
    attack_range: int
    movement_speed: float
    crit_chance: float
    crit_damage: float
    mana_per_attack: float
    team_slots: int
    tactician_damage: float
    damage_source_tag: str
    manaless: bool
    ignore_star_scaling: bool
    native_attack_damage_base: float
    native_ability_power_base: float
    lifetime: str
    source_fourth_star_archived: bool
    ceremony: ChildCeremony

    def __post_init__(self):
        if (
            self.data_id not in PARENTS
            or self.parent_data_id != PARENTS[self.data_id]
            or type(self.display_name) is not str
            or not self.display_name
            or type(self.team_slots) is not int
            or self.team_slots != 0
            or type(self.attack_range) is not int
            or self.attack_range < 0
            or self.damage_source_tag != "Damage.Source.Unit.Summon"
            or self.lifetime != "CombatOnly"
            or any(
                getattr(self, name) is not True
                for name in (
                    "manaless",
                    "ignore_star_scaling",
                    "source_fourth_star_archived",
                )
            )
        ):
            raise ValueError("combat child typed profile source policy differs")
        for name in ("health_base_by_level", "attack_damage_by_level"):
            values = getattr(self, name)
            if type(values) is not tuple or len(values) != 3:
                raise ValueError("combat child typed profile level domain differs")
            for value in values:
                _number(value, name, positive=True)
        for name in (
            "armor",
            "magic_resist",
            "attack_speed",
            "movement_speed",
            "crit_chance",
            "crit_damage",
            "mana_per_attack",
            "tactician_damage",
            "native_attack_damage_base",
            "native_ability_power_base",
        ):
            _number(
                getattr(self, name),
                name,
                positive=name in ("attack_speed", "movement_speed", "crit_damage"),
            )
        if (
            self.mana_per_attack != 0
            or self.tactician_damage != 0
            or self.native_attack_damage_base != 1
            or self.native_ability_power_base != 1
            or self.crit_chance > 1
            or not isinstance(self.ceremony, ChildCeremony)
        ):
            raise ValueError("combat child typed profile resources differ")
        c = self.ceremony
        expected_owner = (
            "combat_children"
            if self.data_id == "DA_Krug18_MiniKrug"
            else "yorick_principal"
        )
        if (
            c.owner != expected_owner
            or c.action_lock is not True
            or type(c.taunt_at_targetable) is not bool
        ):
            raise ValueError("combat child typed ceremony ownership differs")
        _number(c.phase_duration, "phase duration", positive=True)
        _number(c.unlock_delay, "unlock delay", positive=True)
        if c.unlock_delay > c.phase_duration:
            raise ValueError("combat child typed ceremony timing differs")
        if expected_owner == "combat_children":
            _number(c.targetable_delay, "targetable delay", positive=True)
            _number(
                c.untargetable_safety_duration, "untargetable safety", positive=True
            )
            if c.targetable_delay > c.unlock_delay or not c.taunt_at_targetable:
                raise ValueError("combat child typed Mini ceremony differs")
        elif (
            c.targetable_delay is not None
            or c.untargetable_safety_duration is not None
            or c.taunt_at_targetable
        ):
            raise ValueError("combat child typed Spirit ceremony differs")

    def engine_stats(self):
        return ChampionStats(
            self.health_base_by_level,
            self.armor,
            self.magic_resist,
            self.attack_damage_by_level,
            self.attack_speed,
            self.attack_range,
            0.0,
            0.0,
            self.mana_per_attack,
            self.crit_chance,
            self.crit_damage,
        )

    def champion_definition(self):
        return CombatChildDef(
            self.data_id,
            self.display_name,
            0,
            (),
            "Manaless",
            self.engine_stats(),
            team_slots=0,
            source_profile=self,
        )


@dataclass(frozen=True)
class CombatChildDef(ChampionDef):
    source_profile: CombatChildProfile | None = None
    tactician_damage: float = 0.0

    def __post_init__(self):
        profile = self.source_profile
        if (
            not isinstance(profile, CombatChildProfile)
            or profile.data_id not in PARENTS
            or self.id != profile.data_id
            or self.stats != profile.engine_stats()
            or self.display_name != profile.display_name
            or type(self.cost) is not int
            or self.cost != 0
            or self.role != "Manaless"
            or self.traits != ()
            or self.ability is not None
            or self.summon_role is not None
            or type(self.team_slots) is not int
            or self.team_slots != 0
            or type(self.tactician_damage) not in (int, float)
            or self.tactician_damage != 0
            or not isinstance(self.trait_contributions, Mapping)
            or self.trait_contributions
        ):
            raise ValueError(
                "combat child definition must be the source profile projection"
            )
        object.__setattr__(self, "trait_contributions", MappingProxyType({}))

    def __deepcopy__(self, memo):
        return self


@dataclass(frozen=True)
class CombatChildCatalog:
    profiles: Mapping[str, CombatChildProfile]
    qualifications: tuple[str, ...]

    def __post_init__(self):
        if (
            not isinstance(self.profiles, Mapping)
            or set(self.profiles) != set(PARENTS)
            or any(
                not isinstance(p, CombatChildProfile) or key != p.data_id
                for key, p in self.profiles.items()
            )
        ):
            raise ValueError("combat child catalog requires both exact source profiles")
        if (
            type(self.qualifications) is not tuple
            or not self.qualifications
            or any(type(s) is not str or not s for s in self.qualifications)
        ):
            raise ValueError(
                "combat child catalog requires explicit immutable qualifications"
            )
        object.__setattr__(self, "profiles", MappingProxyType(dict(self.profiles)))

    def profile(self, data_id):
        try:
            return self.profiles[data_id]
        except (KeyError, TypeError) as exc:
            raise ValueError("unknown combat child source identity") from exc

    def __deepcopy__(self, memo):
        return self


def parse_combat_children(raw):
    _keys(raw, {"version", "profiles", "qualifications"}, "catalog")
    if type(raw["version"]) is not int or raw["version"] != 1:
        raise ValueError("combat child version must be literal1")
    _keys(raw["profiles"], PARENTS, "profile catalog")
    qualifications = raw["qualifications"]
    if (
        type(qualifications) is not list
        or not qualifications
        or any(type(s) is not str or not s for s in qualifications)
    ):
        raise ValueError("combat child qualifications must be explicit strings")
    profiles = {}
    for data_id, value in raw["profiles"].items():
        _keys(value, PROFILE_FIELDS, "profile")
        row = dict(value)
        if (
            row["data_id"] != data_id
            or row["parent_data_id"] != PARENTS[data_id]
            or type(row["display_name"]) is not str
            or not row["display_name"]
        ):
            raise ValueError("combat child source/parent/name binding differs")
        for name in ("health_base_by_level", "attack_damage_by_level"):
            if type(row[name]) is not list or len(row[name]) != 3:
                raise ValueError(
                    "combat child engine domain requires exactly three levels"
                )
            row[name] = tuple(_number(x, name, positive=True) for x in row[name])
        for name in (
            "armor",
            "magic_resist",
            "attack_speed",
            "movement_speed",
            "crit_chance",
            "crit_damage",
            "mana_per_attack",
            "tactician_damage",
            "native_attack_damage_base",
            "native_ability_power_base",
        ):
            row[name] = _number(
                row[name],
                name,
                positive=name in ("attack_speed", "movement_speed", "crit_damage"),
            )
        if (
            type(row["attack_range"]) is not int
            or row["attack_range"] < 0
            or type(row["team_slots"]) is not int
            or row["team_slots"] != 0
            or row["mana_per_attack"] != 0
            or row["tactician_damage"] != 0
            or row["crit_chance"] > 1
            or row["native_attack_damage_base"] != 1
            or row["native_ability_power_base"] != 1
            or row["damage_source_tag"] != "Damage.Source.Unit.Summon"
            or row["lifetime"] != "CombatOnly"
            or any(
                row[name] is not True
                for name in (
                    "manaless",
                    "ignore_star_scaling",
                    "source_fourth_star_archived",
                )
            )
        ):
            raise ValueError(
                "combat child native resource/lifetime/structural policy differs"
            )
        ceremony = row["ceremony"]
        _keys(ceremony, CEREMONY_FIELDS, "ceremony")
        c = dict(ceremony)
        if c["owner"] != (
            "combat_children" if data_id == "DA_Krug18_MiniKrug" else "yorick_principal"
        ):
            raise ValueError("combat child ceremony owner differs")
        for name in ("phase_duration", "unlock_delay"):
            c[name] = _number(c[name], name, positive=True)
        for name in ("targetable_delay", "untargetable_safety_duration"):
            if c[name] is not None:
                c[name] = _number(c[name], name, positive=True)
        if (
            c["unlock_delay"] > c["phase_duration"]
            or c["action_lock"] is not True
            or type(c["taunt_at_targetable"]) is not bool
            or (
                data_id == "DA_Krug18_MiniKrug"
                and (
                    c["targetable_delay"] is None
                    or c["untargetable_safety_duration"] is None
                    or not c["taunt_at_targetable"]
                    or c["targetable_delay"] > c["unlock_delay"]
                )
            )
            or (
                data_id == "DA_18_Yorick_Spirit"
                and (
                    c["targetable_delay"] is not None
                    or c["untargetable_safety_duration"] is not None
                    or c["taunt_at_targetable"]
                )
            )
        ):
            raise ValueError("combat child ceremony lifecycle differs")
        row["ceremony"] = ChildCeremony(**c)
        profiles[data_id] = CombatChildProfile(**row)
    return CombatChildCatalog(profiles, tuple(qualifications))


@dataclass(frozen=True)
class ChildSpawnPlan:
    sim: object = field(repr=False)
    catalog: CombatChildCatalog = field(repr=False)
    profile: CombatChildProfile
    parent: object = field(repr=False)
    parent_uid: int
    parent_generation: int
    parent_death_serial: int
    death_identity: object = field(repr=False)
    team: int
    near: Hex
    star_level: int
    health: float
    ordinal: int
    reserved_hexes: tuple[Hex, ...]
    _token: object = field(repr=False)


@dataclass(frozen=True)
class ChildIdentity:
    sim: object = field(repr=False)
    catalog: CombatChildCatalog = field(repr=False)
    profile: CombatChildProfile
    parent: object = field(repr=False)
    parent_uid: int
    parent_generation: int
    parent_death_serial: int
    parent_death_identity: object = field(repr=False)
    child: object = field(repr=False)
    child_generation: int
    definition: CombatChildDef
    team: int
    ordinal: int

    @property
    def tactician_damage(self):
        return self.profile.tactician_damage


@dataclass
class _Attempt:
    plan: ChildSpawnPlan
    phase: str = "reserved"
    child: object = None
    identity: ChildIdentity | None = None


def _catalog(sim):
    value = getattr(sim.data, "combat_children", None)
    if value is not None and not isinstance(value, CombatChildCatalog):
        raise ValueError("combat child catalog must be typed")
    return value


def _parent_valid(sim, parent, profile, generation, serial, team):
    death = sim.death_identity(parent)
    return (
        death is not None
        and death.sim is sim
        and death.unit is parent
        and death.generation == generation
        and death.serial == serial
        and sim.by_uid.get(parent.uid) is parent
        and sim.data.champions.get(profile.parent_data_id) is parent.champion
        and parent.champion.id == profile.parent_data_id
        and parent._combat_generation == generation
        and parent.team == team
        and type(team) is int
        and team in (0, 1)
        and any(u is parent for u in sim.teams[team])
        and not parent.alive
        and parent.current_hp == 0
        and serial >= 1
        and sim._death_serials.get(parent.uid, 0) == serial
    )


def plan_spawn(
    sim,
    parent,
    *,
    data_id,
    health,
    star_level,
    ordinal,
    parent_death_serial=None,
    reserved_hexes=(),
):
    catalog = _catalog(sim)
    if catalog is None:
        return None
    profile = catalog.profile(data_id)
    health = _number(health, "spawn HealthMax", positive=True)
    if (
        type(star_level) is not int
        or not 1 <= star_level <= 3
        or star_level != parent.star_level
        or type(ordinal) is not int
        or ordinal < 0
        or type(reserved_hexes) is not tuple
        or any(not isinstance(h, Hex) or h not in sim.board for h in reserved_hexes)
        or len(set(reserved_hexes)) != len(reserved_hexes)
    ):
        raise ValueError("combat child level/ordinal/placement input differs")
    serial = sim._death_serials.get(parent.uid, 0)
    if parent_death_serial is not None:
        if type(parent_death_serial) is not int or parent_death_serial != serial:
            raise ValueError("combat child original parent death serial differs")
    death = sim.death_identity(parent)
    if (
        death is None
        or death.position not in sim.board
        or not _parent_valid(
            sim, parent, profile, parent._combat_generation, serial, parent.team
        )
    ):
        raise ValueError("combat child requires actual original current parent death")
    return ChildSpawnPlan(
        sim,
        catalog,
        profile,
        parent,
        parent.uid,
        parent._combat_generation,
        serial,
        death,
        parent.team,
        death.position,
        star_level,
        health,
        ordinal,
        reserved_hexes,
        _PLAN_TOKEN,
    )


def identity_for(sim, unit):
    record = getattr(unit, "_native_combat_child", None)
    if not isinstance(record, ChildIdentity) or record.sim is not sim:
        return None
    sim_state = getattr(sim, "__dict__", None)
    if not isinstance(sim_state, dict):
        return None
    attempts = sim_state.get("_native_child_attempts", {})
    if (
        not isinstance(record, ChildIdentity)
        or not isinstance(record.catalog, CombatChildCatalog)
        or not isinstance(record.profile, CombatChildProfile)
        or type(record.team) is not int
        or record.team not in (0, 1)
        or type(record.parent_generation) is not int
        or type(record.parent_death_serial) is not int
        or type(record.ordinal) is not int
    ):
        return None
    key = (
        id(record.parent),
        record.parent_generation,
        record.parent_death_serial,
        record.profile.data_id,
        record.ordinal,
    )
    attempt = attempts.get(key)
    if not (
        attempt is not None
        and attempt.identity is record
        and attempt.child is unit
        and attempt.phase in ("reserved", "admitted")
    ):
        return None
    if (
        record.sim is not sim
        or record.child is not unit
        or _catalog(sim) is not record.catalog
        or record.catalog.profiles.get(record.profile.data_id) is not record.profile
        or unit.champion is not record.definition
        or unit.team != record.team
        or unit._combat_generation != record.child_generation
        or sim.by_uid.get(unit.uid) is not unit
        or not any(u is unit for u in sim.teams[record.team])
    ):
        return None
    return record


def _mini_startup(sim, unit, identity):
    ceremony = identity.profile.ceremony
    lock = StatusEffect(
        "native_mini_krug_spawn_lock",
        remaining=None,
        stun=True,
        action_lock=True,
        mana_lock=True,
    )
    untargetable = StatusEffect(
        "native_mini_krug_spawn_untargetable",
        remaining=ceremony.untargetable_safety_duration,
        untargetable=True,
    )
    unit.add_status(lock)
    unit.add_status(untargetable)

    def present():
        return (
            identity_for(sim, unit) is identity and unit.alive and unit.current_hp > 0
        )

    def remove(status):
        unit.status_effects[:] = [s for s in unit.status_effects if s is not status]
        unit._invalidate()

    def targetable():
        if not present():
            return
        remove(untargetable)
        # A source one-pass target assignment, never a persistent forced lock.
        for enemy in sorted(sim.teams[1 - unit.team], key=lambda u: u.uid):
            if (
                sim.by_uid.get(enemy.uid) is enemy
                and enemy.alive
                and enemy.current_hp > 0
                and enemy.position in sim.board
                and distance(enemy.position, unit.position)
                <= enemy.derived_stats().attack_range
            ):
                enemy.target_uid = unit.uid

    def unlock():
        if present():
            remove(lock)

    return (
        (ceremony.targetable_delay, targetable),
        (ceremony.unlock_delay, unlock),
        (ceremony.phase_duration, unlock),
    )


def admit_spawn(sim, plan, *, before_admit=None, on_admitted=None):
    if plan is None and _catalog(sim) is None:
        return None
    if (
        not isinstance(plan, ChildSpawnPlan)
        or plan._token is not _PLAN_TOKEN
        or plan.sim is not sim
        or _catalog(sim) is not plan.catalog
        or plan.catalog.profiles.get(plan.profile.data_id) is not plan.profile
        or sim.death_identity(plan.parent) is not plan.death_identity
        or plan.near != plan.death_identity.position
        or type(plan.star_level) is not int
        or not 1 <= plan.star_level <= 3
        or type(plan.ordinal) is not int
        or plan.ordinal < 0
        or plan.parent.uid != plan.parent_uid
        or not _parent_valid(
            sim,
            plan.parent,
            plan.profile,
            plan.parent_generation,
            plan.parent_death_serial,
            plan.team,
        )
        or plan.parent.star_level != plan.star_level
        or (before_admit is not None and not callable(before_admit))
        or (on_admitted is not None and not callable(on_admitted))
    ):
        raise ValueError("combat child spawn plan is stale or foreign")
    _number(plan.health, "spawn HealthMax", positive=True)
    attempts = sim.__dict__.setdefault("_native_child_attempts", {})
    key = (
        id(plan.parent),
        plan.parent_generation,
        plan.parent_death_serial,
        plan.profile.data_id,
        plan.ordinal,
    )
    if key in attempts:
        return None
    attempt = attempts[key] = _Attempt(plan)
    taken = set(sim.occupied) | set(plan.reserved_hexes)
    spots = sorted(
        (h for h in sim.board if h not in taken),
        key=lambda h: (distance(plan.near, h), h.q, h.r),
    )
    if not spots:
        attempt.phase = "board_full"
        return None
    definition = plan.profile.champion_definition()
    startup_jobs = []

    def initialize(unit):
        identity = ChildIdentity(
            sim,
            plan.catalog,
            plan.profile,
            plan.parent,
            plan.parent_uid,
            plan.parent_generation,
            plan.parent_death_serial,
            plan.death_identity,
            unit,
            unit._combat_generation,
            definition,
            plan.team,
            plan.ordinal,
        )
        unit._native_combat_child = identity
        unit.add_permanent_bonuses(
            StatBonuses({"health": plan.health - unit.derived_stats().max_health})
        )
        unit.current_hp = plan.health
        unit.current_mana = 0.0
        unit._item_health_base = unit.derived_stats().max_health
        attempt.child, attempt.identity = unit, identity
        if plan.profile.ceremony.owner == "combat_children":
            startup_jobs.extend(_mini_startup(sim, unit, identity))
        if before_admit is not None:
            before_admit(unit)

    try:
        child = sim.summon(
            definition,
            plan.team,
            spots[0],
            star_level=plan.star_level,
            source_label="native_combat_child",
            before_admit=initialize,
        )
        if child is None:
            attempt.phase = "board_full"
            return None
        if (
            child is not attempt.child
            or identity_for(sim, child) is not attempt.identity
        ):
            raise ValueError("combat child atomic admission identity differs")
        attempt.phase = "admitted"
        for delay, callback in startup_jobs:
            sim.schedule_effect(delay, callback)
        if on_admitted is not None:
            on_admitted(child)
        return child
    except Exception:
        attempt.phase = (
            "quarantined"
            if attempt.child is not None
            and sim.by_uid.get(attempt.child.uid) is attempt.child
            else "failed"
        )
        raise


def spawn_child(
    sim,
    parent,
    *,
    data_id,
    health,
    star_level,
    ordinal,
    before_admit=None,
    on_admitted=None,
    parent_death_serial=None,
    reserved_hexes=(),
):
    plan = plan_spawn(
        sim,
        parent,
        data_id=data_id,
        health=health,
        star_level=star_level,
        ordinal=ordinal,
        parent_death_serial=parent_death_serial,
        reserved_hexes=reserved_hexes,
    )
    return admit_spawn(sim, plan, before_admit=before_admit, on_admitted=on_admitted)

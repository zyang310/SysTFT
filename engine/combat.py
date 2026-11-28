"""Tick-based combat simulator (doc 01 sec 3, doc 03 sec 2.9).

Combat advances in fixed time steps (``config.combat.tick_seconds``). Each tick
every living unit, in a stable order, runs the state machine from doc 01
sec 3.1:

1. tick status effects, shields and cooldowns
2. skip acting if stunned
3. select a target (nearest enemy by default)
4. cast if the ability is ready -- casting interrupts moving and attacking
5. otherwise move one hex toward the target if out of range
6. otherwise progress the attack timer and auto-attack when it completes
7. resolve deaths
8. end when one side is empty, or the stall-breaker/timeout fires

**Determinism**: every random decision (crit rolls, targeting tie-breaks) draws
from a ``random.Random`` owned by the simulator and seeded explicitly. The
global ``random`` module is never touched, so a seed fully determines a fight.
Ordering tie-breaks use unit ``uid``, which is allocated from a process-global
counter -- their *relative* order is fixed by the order units are constructed,
so a given seed plus a given build sequence always replays identically, but the
absolute uid numbers printed in a log differ between processes.

Everything the simulator does is recorded in a :class:`CombatLog` of
timestamped events -- the primary way to verify mechanics and debug fights.
"""

from __future__ import annotations

import heapq
import logging
import math
import random
import weakref
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Callable, Iterable, Mapping, Sequence

# Ability and trait modules populate the registries at import time; combat
# dispatches them.
from engine import abilities as _abilities  # noqa: F401
from engine import effects, trait_effects
from engine import set18_abilities as _set18_abilities  # noqa: F401
from engine.attack_sessions import AttackSession, AttackSessions  # noqa: F401
from engine.combat_ownership import DeathIdentity
from engine.combat_reactions import CombatReactions
from engine.effects import EffectTrigger, _once
from engine.hexgrid import Board, Hex, distance, spread
from engine.native_defense import enemy_invulnerable
from engine.schema import CombatConfig, GameData
from engine.stats import StatBonuses
from engine.traits import TraitState, unit_traits
from engine.unit import Shield, StatusEffect, UnitInstance

log = logging.getLogger(__name__)


class DamageType(str, Enum):
    PHYSICAL = "physical"
    MAGIC = "magic"
    TRUE = "true"


class EventKind(str, Enum):
    COMBAT_START = "combat_start"
    TARGET = "target"
    MOVE = "move"
    ATTACK = "attack"
    PROJECTILE_LAUNCH = "projectile_launch"
    PROJECTILE_FIZZLE = "projectile_fizzle"
    DAMAGE = "damage"
    HEAL = "heal"
    SHIELD = "shield"
    MANA = "mana"
    CAST = "cast"
    CAST_SKIPPED = "cast_skipped"
    STATUS = "status"
    DEATH = "death"
    SUDDEN_DEATH = "sudden_death"
    SUMMON = "summon"
    COMBAT_END = "combat_end"


# --- combat log ----------------------------------------------------------


@dataclass(frozen=True)
class CombatEvent:
    t: float
    tick: int
    kind: EventKind
    actor: int | None = None
    target: int | None = None
    detail: Mapping[str, object] = field(default_factory=dict)


class CombatLog:
    """An ordered, timestamped record of everything that happened in a fight."""

    def __init__(self) -> None:
        self.events: list[CombatEvent] = []
        self._names: dict[int, str] = {}
        self._teams: dict[int, int] = {}

    def name_of(self, uid: int | None) -> str:
        if uid is None:
            return "-"
        return self._names.get(uid, f"unit#{uid}")

    def team_of(self, uid: int | None) -> int | None:
        return self._teams.get(uid) if uid is not None else None

    def register(self, unit: UnitInstance) -> None:
        self._teams[unit.uid] = unit.team
        self._names[unit.uid] = f"{unit.name}#{unit.uid}(T{unit.team})"

    def add(
        self,
        t: float,
        tick: int,
        kind: EventKind,
        actor: UnitInstance | None = None,
        target: UnitInstance | None = None,
        **detail: object,
    ) -> CombatEvent:
        event = CombatEvent(
            t=round(t, 4),
            tick=tick,
            kind=kind,
            actor=actor.uid if actor else None,
            target=target.uid if target else None,
            detail=detail,
        )
        self.events.append(event)
        return event

    def of_kind(self, *kinds: EventKind) -> list[CombatEvent]:
        wanted = set(kinds)
        return [e for e in self.events if e.kind in wanted]

    def for_unit(self, uid: int) -> list[CombatEvent]:
        return [e for e in self.events if e.actor == uid or e.target == uid]

    def format_line(self, event: CombatEvent) -> str:
        actor = self.name_of(event.actor)
        target = self.name_of(event.target)
        detail = " ".join(
            f"{k}={v:.4g}" if isinstance(v, float) else f"{k}={v}"
            for k, v in event.detail.items()
        )
        arrow = f" -> {target}" if event.target is not None else ""
        return (
            f"[{event.t:6.2f}s] {event.kind.value:<18} {actor}{arrow} {detail}".rstrip()
        )

    def render(self, kinds: Iterable[EventKind] | None = None) -> str:
        wanted = set(kinds) if kinds else None
        return "\n".join(
            self.format_line(e)
            for e in self.events
            if wanted is None or e.kind in wanted
        )

    def __len__(self) -> int:
        return len(self.events)


# --- results -------------------------------------------------------------


@dataclass(frozen=True)
class CombatParticipant:
    """Initial deployed identity, independent of surviving mutable units (161.36)."""

    uid: int
    champion_id: str
    star_level: int
    team: int
    is_summon: bool


@dataclass(frozen=True)
class CombatResult:
    """Outcome of one fight. ``winner`` is ``None`` for a draw."""

    winner: int | None
    survivors: tuple[UnitInstance, ...]
    duration: float
    ticks: int
    log: CombatLog
    timed_out: bool
    player_health_earned: tuple[int, int] = (0, 0)
    participants: tuple[CombatParticipant, ...] = ()
    takedowns: tuple[tuple[int, int], ...] = ()
    settlement_token: object = field(default_factory=object, repr=False, compare=False)
    item_economy_facts: tuple = ()
    rival_takedown_facts: tuple = ()
    rival_diagnostics: tuple = ()
    rival_victim_identities: tuple = ()
    wisp_reward_facts: tuple = ()
    wisp_effect_facts: tuple = ()
    wisp_effect_diagnostics: tuple = ()
    wisp_effect_bodies: tuple = ()
    wisp_ownership_facts: tuple = ()
    wisp_ownership_deaths: tuple = ()
    fae_facts: tuple = ()
    coven_death_counts: tuple[int, int] | None = None
    augment_gold: tuple[int, int] = (0, 0)

    @property
    def survivor_summary(self) -> list[tuple[str, int, float]]:
        return [
            (u.champion.id, u.star_level, round(u.current_hp, 1))
            for u in self.survivors
        ]


# --- targeting -----------------------------------------------------------

TargetingRule = Callable[[UnitInstance, Sequence[UnitInstance]], UnitInstance | None]


def _nearest(
    unit: UnitInstance, enemies: Sequence[UnitInstance]
) -> UnitInstance | None:
    """TFT's default: nearest enemy, ties broken by uid for determinism."""
    if not enemies:
        return None
    return min(enemies, key=lambda e: (distance(unit.position, e.position), e.uid))


def _lowest_health(
    unit: UnitInstance, enemies: Sequence[UnitInstance]
) -> UnitInstance | None:
    if not enemies:
        return None
    return min(enemies, key=lambda e: (e.current_hp, e.uid))


def _highest_attack_damage(
    unit: UnitInstance, enemies: Sequence[UnitInstance]
) -> UnitInstance | None:
    if not enemies:
        return None
    return max(enemies, key=lambda e: (e.derived_stats().attack_damage, -e.uid))


TARGETING_RULES: dict[str, TargetingRule] = {
    "nearest": _nearest,
    "lowest_health": _lowest_health,
    "highest_attack_damage": _highest_attack_damage,
}
DEFAULT_TARGETING_RULE = "nearest"


# --- projectiles ---------------------------------------------------------


@dataclass(frozen=True)
class AttackPayload:
    """An immutable attack payload (doc 99 entries 161.24 and 161.26).

    Preparation returns uncrit damage. The launch retains a resolved copy
    after its one ordinary crit roll; impact never consults current charges.
    ``on_hit`` runs after primary damage, before attack mana and ON_ATTACK,
    normally only while the victim survives, even if the attacker died
    reactively. An opt-in callback may run after a connected primary kills
    its victim. ``is_replacement`` classifies the payload for diagnostics;
    ``raw_damage`` always supplies the whole primary attack amount.
    """

    raw_damage: float
    damage_type: DamageType
    source_label: str = "auto"
    on_hit: Callable[[EffectContext], None] | None = None
    is_replacement: bool = True
    on_hit_requires_living_target: bool = True
    # A launch-time override feeds grants, logs, travel and ordinary hit procs
    # after validation; it does not change the sticky target (161.30).
    target_override: UnitInstance | None = None


@dataclass(frozen=True)
class DamageResult:
    connected: bool = False
    hp_loss: float = 0.0
    is_crit: bool = False
    mitigated: float = 0.0
    absorbed: float = 0.0


CommandImpact = DamageResult


@dataclass(frozen=True)
class CompanionOffenseProfile:
    """Explicit child offense, independent of its displayed owner (161.68)."""
    damage_amp: float
    outgoing_multiplier: float
    crit_damage: float

    def __post_init__(self):
        for name, minimum, exclusive in (
            ("damage_amp", -1.0, False),
            ("outgoing_multiplier", 0.0, False),
            ("crit_damage", 0.0, True),
        ):
            value = getattr(self, name)
            try:
                valid = (type(value) in (int, float) and math.isfinite(value)
                         and (value > minimum if exclusive else value >= minimum))
            except OverflowError:
                valid = False
            if not valid:
                raise ValueError("companion offense requires finite valid " + name)


@dataclass(frozen=True)
class AttackCommand:
    """A typed custom launch: no ordinary physical packet or ordinary crit."""
    nominal_damage: float
    damage_type: DamageType
    source_label: str
    on_launch: Callable[[CommandLaunch], None]
    ready: bool = True
    preview_is_crit: bool = False


@dataclass(eq=False)
class CommandLaunch:
    sim: CombatSimulator
    source: UnitInstance
    source_generation: int
    death_serial: int
    nominal_damage: float
    damage_type: DamageType
    source_label: str
    grant_payload: AttackPayload | None = None
    attack_claimed: bool = False
    launch_notified: bool = False
    preview_is_crit: bool = False


@dataclass
class _AttackGrant:
    remaining: int
    status: StatusEffect
    prepare_hit: Callable[[EffectContext], Callable[[EffectContext], None] | None]


@dataclass
class Projectile:
    """An in-flight ranged auto-attack (doc 01 sec 3.1 step 5)."""

    source_uid: int
    target_uid: int
    remaining: float
    raw_damage: float
    damage_type: DamageType
    is_crit: bool
    payload: AttackPayload | None = None


@dataclass
class Burn:
    """A damage-over-time applied to one unit (Morellonomicon, Sunfire Cape).

    Burn damage in TFT is a share of the *target's* maximum health per second,
    dealt as true damage on a fixed tick rate rather than continuously. Only
    the strongest burn on a unit applies, which is why :meth:`apply_burn`
    replaces rather than appends.
    """

    source_uid: int | None
    target_uid: int
    remaining: float
    pct_max_hp_per_tick: float
    tick_interval: float
    until_next_tick: float
    source_label: str = ""
    # A fixed amount per tick, for a bleed that is a share of a hit rather
    # than of the target's max health (Executioner, doc 99 entry 161.16).
    flat_per_tick: float = 0.0
    damage_source_tag: str | None = None
    allow_omnivamp: bool = True


@dataclass
class DamageOverTime:
    """One independent flat spell application (doc 99 entry 161.22).

    The caller supplies the AP-scaled total. Precision is snapshotted when
    applied; each pulse still uses live defenses, amplification and procs.
    """

    source_uid: int | None
    target_uid: int
    started: float
    duration: float
    total: float
    damage_type: DamageType
    tick_interval: float
    source_label: str
    is_crit: bool
    paid_elapsed: float = 0.0


# --- effect plumbing -----------------------------------------------------


@dataclass
class EffectContext:
    """What an ``effect_id`` implementation receives (doc 03 sec 2.4)."""

    sim: "CombatSimulator"
    source: UnitInstance
    target: UnitInstance | None = None
    params: Mapping[str, object] = field(default_factory=dict)
    star_level: int = 1
    amount: float = 0.0
    damage_type: DamageType | None = None
    is_crit: bool = False
    # Unrounded defenses/shields blocked by this damage packet (161.33).
    damage_blocked: float = 0.0
    item_index: int | None = None
    source_label: str = ""
    can_crit: bool = True
    is_attack: bool = False
    trigger_effects: bool = True
    # Event-entry taunt-or-sticky snapshot; None for every old context.
    enemy_death_target_match: bool | None = None
    # Fight-owned native cast witness; direct/free contexts intentionally lack it.
    native_cast_token: object | None = None
    damage_source_tag: str = ""
    health_delta: float = 0.0
    damage_specifier_tags: frozenset[str] = frozenset()

    def param(self, key: str, default: object = None) -> object:
        """Read a param, indexing per-star lists by the caster's star level."""
        if key not in self.params:
            return default
        value = self.params[key]
        if self.star_level == 4:
            # Source level-4 rows only; never the 3-star value (doc 99 entry 161.80).
            from engine.native_fourth import fourth_param

            return fourth_param(self, key, value)
        if isinstance(value, (list, tuple)):
            return value[self.star_level - 1]
        return value

    def number(self, key: str, default: float = 0.0) -> float:
        value = self.param(key, default)
        return float(value) if isinstance(value, (int, float)) else default


# --- the simulator -------------------------------------------------------


class CombatSimulator:
    """Runs one fight between two already-positioned teams."""

    def __init__(
        self,
        team0: Sequence[UnitInstance],
        team1: Sequence[UnitInstance],
        data: GameData,
        *,
        seed: int = 0,
        board: Board | None = None,
        config: CombatConfig | None = None,
        sprykin_contexts=None,
        on_units_prepared: Callable | None = None,
        is_player_combat: bool = False,
    ) -> None:
        if on_units_prepared is not None and not callable(on_units_prepared):
            raise ValueError("combat preparation observer must be callable")
        self._on_units_prepared = on_units_prepared
        self._health_observers: list[Callable] = []
        self._death_observers: list[Callable] = []
        self._last_health_events: dict = {}
        self._attack_session_observers: list[Callable] = []
        self._attack_sessions = AttackSessions(self)
        self.data = data
        self.is_player_combat = is_player_combat
        self._native_combat_phase = data.native_ornn.forge_program['combat_phase'] if data.native_ornn is not None else None
        self.native_levels = None
        self._native_damage_bus = None
        self._native_shield_bus = None
        self._native_attack_bus = None
        self._native_event_bus = None
        self._native_command_launches = weakref.WeakKeyDictionary()
        self._disposing_native_levels = False
        self.config = config or data.config.combat
        self.board = board or Board()
        self.rng = random.Random(seed)
        self.seed = seed
        self.log = CombatLog()

        self.teams: tuple[list[UnitInstance], list[UnitInstance]] = (
            list(team0),
            list(team1),
        )
        self.units: list[UnitInstance] = [*self.teams[0], *self.teams[1]]
        self.by_uid: dict[int, UnitInstance] = {u.uid: u for u in self.units}
        self._participants = tuple(
            CombatParticipant(u.uid, u.champion.id, u.star_level, side, u.is_summon)
            for side, team in enumerate(self.teams)
            for u in team
        )
        from engine.set18_coven import observe_deaths as observe_coven_deaths

        self._coven_death_counts = observe_coven_deaths(self)
        self._settlement_token = object()
        self._native_cast_receipts = {}
        self._mana_reave_observers: list[Callable] = []
        self._contributors: dict[int, set[int]] = {}
        self._death_serials: dict[int, int] = {}
        self._death_witnesses: dict[int, DeathIdentity] = {}
        self._takedowns: dict[int, int] = {}
        # `step` iterates units in uid order twice per tick to keep ties
        # reproducible. That sort is over a list whose order changes only when
        # a summon is added, so it is cached and invalidated there rather than
        # rebuilt ~344k times per game (doc 99 entry 95).
        self._uid_ordered: list[UnitInstance] | None = None
        self.projectiles: list[Projectile] = []
        # Recipient-owned launches, separate from its champion ability hooks.
        # Fresh simulator state prevents grants leaking across fights (161.25).
        self._attack_grants: dict[int, dict[str, _AttackGrant]] = {}
        # Player health each team's units earned in this fight (Vanguard
        # Emblem, doc 99 entry 161.14). The match applies it after a player
        # combat; creep rounds ignore it.
        self.player_health_earned: list[int] = [0, 0]
        self.burns: dict[int, Burn] = {}
        # Damage-over-time that stacks with ``burns`` rather than competing
        # with them, keyed (target uid, slot): Inferno's burn ("stacks with
        # other Burns") and Executioner's bleeds (doc 99 entry 161.16).
        self.stacking_burns: dict[tuple[int, str], Burn] = {}
        self._bleed_seq = 0
        self.damage_over_time: dict[int, DamageOverTime] = {}
        self._damage_over_time_seq = 0
        self._damage_over_time_due: list[tuple[float, int]] = []
        # Fight-owned callbacks; sequence resolves equal deadlines (161.29).
        self._delayed_effect_seq = 0
        self._delayed_effects: list[tuple[float, int, Callable[[], None]]] = []
        self._reactions = CombatReactions(self)
        from engine.mana_channels import ManaChannels

        self.channels = ManaChannels(self)
        self.damage_dealt: dict[int, float] = {}
        # Short-lived positive-HP lethal ownership, detached on rescue/death.
        self._pending_lethal_callbacks: dict[int, Callable[[], None]] = {}
        # (team, trigger) -> the active traits hooked on a per-unit trigger,
        # so an attack on a board with none costs one dict lookup.
        self._unit_trigger_traits: dict[tuple[int, EffectTrigger], list[str]] = {}

        self.t = 0.0
        self.tick_index = 0
        self._move_timers: dict[int, float] = {}
        self._finished = False
        self._sudden_death_logged = False

        from engine.rival import RivalCombatTracker

        self.rival = RivalCombatTracker(self, (team0, team1))
        from engine.wisp_rewards import WispRewardTracker

        self.wisp_rewards = WispRewardTracker(self, (team0, team1))
        from engine.wisp_effects import WispEffectTracker

        self.wisp_effects = WispEffectTracker(self, (team0, team1))
        from engine.wisp_ownership import WispOwnershipTracker

        self.wisp_ownership = WispOwnershipTracker(self, (team0, team1))
        from engine.fae import FaeCombatTracker

        self.fae = FaeCombatTracker(self, (team0, team1))
        from engine.set18_sprykin import SprykinRuntime
        from engine.sprykin_capabilities import SprykinContext

        if sprykin_contexts is None:
            carried = (getattr(team0, "sprykin_context", None),
                       getattr(team1, "sprykin_context", None))
            if any(c is not None for c in carried):
                # A plain NPC army has no owned context. Owned Match armies
                # always carry their actual stage; standalone is model stage1.
                sprykin_contexts = tuple(c if c is not None else SprykinContext(stage=1)
                                         for c in carried)
        self._sprykin_contexts = sprykin_contexts
        self.sprykin = SprykinRuntime(self, sprykin_contexts)
        from engine.combat_augments import CombatAugments

        self.combat_augments = CombatAugments(self, (team0, team1))
        self._prepared_unit_generations = {}
        try:
            self._prepare()
        except BaseException:
            try:
                self._dispose_native_levels()
            finally:
                for name in ("_native_ornn_coordinator", "_native_artifact_coordinator"):
                    coordinator = getattr(self, name, None)
                    if coordinator is not None:
                        coordinator.abandon(self)
            raise

    # -- setup ------------------------------------------------------------

    def _prepare(self) -> None:
        for team_index, team in enumerate(self.teams):
            for unit in team:
                if unit.position is None:
                    raise ValueError(
                        f"{unit!r} has no position; place units before combat"
                    )
                if unit.position not in self.board:
                    raise ValueError(f"{unit!r} is positioned off the board")
                unit.team = team_index

        occupied: dict[Hex, int] = {}
        for unit in self.units:
            if unit.position in occupied:
                raise ValueError(
                    f"two units occupy {unit.position}: "
                    f"#{occupied[unit.position]} and #{unit.uid}"
                )
            occupied[unit.position] = unit.uid

        # Traits are fixed for the fight, so resolve them once up front.
        self.trait_states = tuple(TraitState(team, self.data) for team in self.teams)
        for team_index, team in enumerate(self.teams):
            for unit in team:
                if self.data.native_artifacts is not None:
                    unit.native_artifact_defaults = self.data.native_artifacts.constructor_defaults
                unit.set_trait_bonuses(self.trait_states[team_index].bonuses_for(unit))
                unit.reset_for_combat()
                unit._item_health_base = unit.derived_stats().max_health
                self._move_timers[unit.uid] = 0.0
                self.log.register(unit)

        self._prepared_unit_generations = {
            unit.uid: (unit, unit._combat_generation) for unit in self.units
        }
        if getattr(self.data, "native_unit_levels", None) is not None:
            from engine.native_levels import NativeLevelRuntime

            self.native_levels = NativeLevelRuntime(self)
            for unit in self.units:
                self.native_levels.attach(unit)
        if any(getattr(unit, "owned_fourth_star", False) for unit in self.units) and (
                getattr(self, "native_levels", None) is None):
            from engine.native_levels import UnsupportedNativeLevel

            # Without a level runtime an owned four-star would silently fight at 3 (161.80).
            raise UnsupportedNativeLevel("owned four-star needs the native level catalog")

        from engine.resistance_effects import ResistanceEffects

        self.resistance_effects = ResistanceEffects(self)
        from engine.item_economy import ItemEconomyTracker

        self.item_economy = ItemEconomyTracker(self.units, self.data)
        for team_index, state in enumerate(self.trait_states):
            self.log.add(
                self.t,
                0,
                EventKind.COMBAT_START,
                team=team_index,
                units=[u.name for u in self.teams[team_index]],
                traits={tid: bp.count for tid, bp in sorted(state.active.items())},
            )
        if self._on_units_prepared is not None:
            self._on_units_prepared(self)
        from engine.set18_blackthorn import prepare_blackthorn_plans

        # Capture both original boards before either side's sacrifice/death
        # callbacks. This phase precedes ordinary start grants (161.66).
        self._blackthorn_plans = prepare_blackthorn_plans(self)
        for team_index in (0, 1):
            self._fire_trait_triggers(team_index, EffectTrigger.ON_PRECOMBAT)
        self.rival.setup()
        self.fae.setup()
        self._fire_trigger_all(EffectTrigger.ON_COMBAT_START)
        # Traits resolve after items so that percentage-of-max-health grants
        # (Brawler) see the health items have already added.
        for team_index in (0, 1):
            self._fire_trait_triggers(team_index, EffectTrigger.ON_COMBAT_START)
        for team_index in (0, 1):
            self.sprykin.start_team(team_index)
        from engine.alpha import activate

        for team in self.teams:
            activate(team, self.data)
        # Ability passives that convert or amplify initial stats must see both
        # item and trait grants, and must run once per fight (doc 99 entry 161.19).
        for unit in sorted(self.units, key=lambda u: u.uid):
            if unit.alive:
                self._fire_ability_triggers(unit, EffectTrigger.ON_COMBAT_START)

        self.resistance_effects.refresh()
        self.wisp_effects.setup()
        self.sprykin.finalize_precombat()
        self.combat_augments.setup()

    # -- queries ----------------------------------------------------------

    def living(self, team: int) -> list[UnitInstance]:
        return [u for u in self.teams[team] if u.alive]

    def targetable(self, team: int) -> list[UnitInstance]:
        """Living units that can currently be picked as a target.

        Untargetable units (Edge of Night, Rogue's stealth, Party Animal) are
        skipped by target selection but still occupy their hex and still take
        area damage, which is how TFT treats them.
        """
        return [u for u in self.teams[team] if u.alive and not u.is_untargetable]

    def enemies_of(self, unit: UnitInstance) -> list[UnitInstance]:
        return self.living(1 - unit.team)

    def targetable_enemies_of(self, unit: UnitInstance) -> list[UnitInstance]:
        return self.targetable(1 - unit.team)

    def allies_of(
        self, unit: UnitInstance, include_self: bool = True
    ) -> list[UnitInstance]:
        return [u for u in self.living(unit.team) if include_self or u.uid != unit.uid]

    @property
    def occupied(self) -> dict[Hex, int]:
        return {u.position: u.uid for u in self.units if u.alive and u.position}

    def units_within(
        self, center: Hex, radius: int, team: int | None = None
    ) -> list[UnitInstance]:
        """Living units within ``radius`` hexes of ``center``, ordered by uid."""
        return sorted(
            (
                u
                for u in self.units
                if u.alive
                and u.position is not None
                and distance(u.position, center) <= radius
                and (team is None or u.team == team)
            ),
            key=lambda u: u.uid,
        )

    # -- main loop --------------------------------------------------------

    def run(self) -> CombatResult:
        """Step until the fight resolves, then return the result."""
        dt = self.config.tick_seconds
        max_ticks = int(self.config.max_duration_seconds / dt) + 1

        try:
            while not self._finished and self.tick_index < max_ticks:
                self.step(dt)
            timed_out = not self._finished
            return self._finish(timed_out)
        finally:
            self._dispose_native_levels()

    def _dispose_native_levels(self):
        """End fight-only stat ownership without producing late combat procs."""
        previous = self._disposing_native_levels
        self._disposing_native_levels = True
        try:
            from engine.native_teemo_integration import close as close_teemo

            close_teemo(self)
            from engine.native_ornn_match import close as close_ornn

            close_ornn(self)
            for port in getattr(self, '_native_artifact_ports', ()):
                port.close()
            from engine.set18_kayle_native import close as close_kayle

            close_kayle(self)
            if self.native_levels is not None:
                self.native_levels.reset()
            for uid, (unit, generation) in self._prepared_unit_generations.items():
                if self.by_uid.get(uid) is unit and unit._combat_generation == generation:
                    unit._native_artifact_combat = False
        finally:
            self._disposing_native_levels = previous

    def step(self, dt: float) -> None:
        """Advance the simulation by one tick."""
        if self.native_levels is not None:
            self.native_levels.ensure_combat_ready()
        self.tick_index += 1
        previous_time = self.t
        self.t += dt
        for port in getattr(self, '_native_artifact_ports', ()):
            port.advance()
        self.item_economy.advance(previous_time, self.t)
        self.wisp_rewards.advance(previous_time, self.t)

        from engine import resources
        for unit in self.units:
            if unit._resource_policy is not None:
                resources.advance(unit, previous_time, self.t)
            if unit.alive:
                native_before = None
                if unit._native_status_modifiers_seen:
                    prepared = self._prepared_unit_generations.get(unit.uid)
                    if (prepared is not None and prepared[0] is unit
                            and prepared[1] == unit._combat_generation
                            and self.by_uid.get(unit.uid) is unit):
                        native_before = unit.derived_stats()
                        native_generation = unit._combat_generation
                unit.tick_statuses(dt)
                native_prepared = self._prepared_unit_generations.get(unit.uid) if native_before is not None else None
                if (native_before is not None and self.by_uid.get(unit.uid) is unit
                        and native_prepared is not None and native_prepared[0] is unit
                        and native_prepared[1] == native_generation
                        and unit._combat_generation == native_generation):
                    native_after = unit.derived_stats()
                    if native_after.max_health != native_before.max_health:
                        self.allocate_max_health_delta(unit, native_before.max_health)
                    # The allocation observer may itself change lifetime/stats.
                    native_prepared = self._prepared_unit_generations.get(unit.uid)
                    if (unit.alive and self.by_uid.get(unit.uid) is unit
                            and native_prepared is not None and native_prepared[0] is unit
                            and native_prepared[1] == native_generation
                            and unit._combat_generation == native_generation):
                        native_after = unit.derived_stats()
                        if native_after.health_min != native_before.health_min:
                            bounded = min(native_after.max_health, max(unit.current_hp, native_after.health_min))
                            if bounded != unit.current_hp:
                                unit.current_hp = bounded
                                self._notify_unit_health_changed(unit)
                # Ability cooldowns run on wall-clock time: they keep ticking
                # while the unit is stunned, moving or out of range.
                if unit.cast_timer > 0:
                    unit.cast_timer = max(0.0, unit.cast_timer - dt)
                # Role passive: Casters regenerate mana over time as well as
                # on attack, so they keep casting while kiting or stunned.
                regen = self.config.mana_per_second(unit.champion.role)
                if regen > 0:
                    self.grant_mana(unit, regen * dt, reason="role_regen")
                # Item-granted mana regen (Tear and everything built from it).
                item_regen = unit.derived_stats().mana_regen
                if item_regen > 0:
                    self.grant_mana(unit, item_regen * dt, reason="item_regen")

        self.wisp_effects.advance(previous_time, self.t)
        self._reactions.flush()
        self.channels.advance(dt)
        from engine.native_teemo_integration import tick as tick_teemo

        tick_teemo(self, dt)
        self._advance_projectiles(dt)
        self._advance_burns(dt)
        self._advance_damage_over_time()
        self._advance_delayed_effects()

        # Interval items (Archangel's Staff) need a per-tick dispatch; the
        # implementation decides whether its interval has elapsed. Same
        # reasoning as ON_HIT above -- a PERIODIC item was previously
        # registered and unreachable (doc 99 entry 33.2).
        for unit in self._in_uid_order():
            if unit.alive:
                self._fire_item_triggers(unit, EffectTrigger.PERIODIC)
                self._fire_ability_triggers(unit, EffectTrigger.PERIODIC)
        for team_index in (0, 1):
            self._fire_trait_triggers(team_index, EffectTrigger.PERIODIC)

        if self.sprykin.controllers:
            self.sprykin.advance(dt)

        if self.t >= self.config.sudden_death_start_seconds:
            self._apply_sudden_death(dt)

        # Fixed iteration order keeps ties reproducible across runs.
        for unit in self._in_uid_order():
            if not unit.alive:
                continue
            self._act(unit, dt)

        if not self.living(0) or not self.living(1):
            self._finished = True

    def _in_uid_order(self) -> list[UnitInstance]:
        """Units in uid order, cached between summons.

        Returned list is shared and must not be mutated by callers; it is
        rebuilt only when :meth:`_summon` invalidates it.
        """
        if self._uid_ordered is None:
            self._uid_ordered = sorted(self.units, key=lambda u: u.uid)
        return self._uid_ordered

    def _act(self, unit: UnitInstance, dt: float) -> None:
        if getattr(unit, "_augment_stationary", False):
            return
        if self._attack_session_observers and not self._attack_sessions.eligible(unit):
            self.close_attack_session(unit)
        if self.channels.active(unit):
            return
        if unit.is_stunned:
            return

        target = self._select_target(unit)
        if target is None:
            return

        if self._try_cast(unit, target):
            return

        stats = unit.derived_stats()
        in_range = distance(unit.position, target.position) <= stats.attack_range
        if not in_range:
            self._move_toward(unit, target, dt)
            return

        if unit.is_disarmed:
            return
        session = self._attack_sessions.open(unit, target)
        if session is not None and not self.attack_session_active(session):
            return
        self._progress_attack(unit, target, dt)

    def current_attack_session(self, source) -> AttackSession | None:
        return self._attack_sessions.current(source)

    def attack_session_active(self, session) -> bool:
        return self._attack_sessions.active(session)

    def close_attack_session(self, source) -> None:
        self._attack_sessions.close(source)

    def current_attack_target(self, source) -> UnitInstance | None:
        """Read the effective taunt or sticky target without selecting one."""
        if self.by_uid.get(source.uid) is not source or source.team not in (0, 1):
            return None
        target = self._reactions.taunt_target(source)
        if target is None:
            target = self.by_uid.get(source.target_uid)
        if (target is not None and self.by_uid.get(target.uid) is target
                and target.team == 1 - source.team
                and any(actual is target for actual in self.teams[target.team])
                and target.alive and target.current_hp > 0
                and target.position in self.board and not target.is_untargetable):
            return target
        return None

    # -- targeting --------------------------------------------------------

    @property
    def native_targeting(self):
        bus = getattr(self, "_native_targeting_bus", None)
        if bus is None:
            from engine.native_targeting import NativeTargetingBus
            bus = NativeTargetingBus(self)
            self._native_targeting_bus = bus
        return bus

    def clear_current_attack_target(self, source) -> bool:
        """Clear one original actor's target; invalidation is not native Unlock."""
        if self.by_uid.get(getattr(source, "uid", None)) is not source:
            return False
        bus = getattr(self, "_native_targeting_bus", None)
        if bus is not None:
            bus.invalidate(source)
        source.target_uid = None
        if bus is not None:
            bus.observe_commit(source,reason="clear")
        return True

    def _select_target(self, unit: UnitInstance) -> UnitInstance | None:
        """Keep the current target while it lives and stays reachable.

        This is TFT's "sticky" targeting: a unit commits to a target and chases
        it, rather than switching to whatever is nearest each tick. It re-picks
        only when the target dies, or when :meth:`_move_toward` finds no path
        and clears the target as unreachable.

        Doc 01 sec 3.1 step 3 reads as "re-target when dead *or out of range*",
        which taken literally makes chasing units flip targets constantly; the
        doc should be amended to match this behaviour.
        """
        # The sticky check comes first because it is the overwhelmingly common
        # case, and building the candidate list is not free: it scans the enemy
        # team and evaluates `is_untargetable` on each, once per unit per tick.
        # Profiled, this reordering alone is 19% of whole-game wall clock.
        #
        # It cannot change the answer. A `current` that is alive and targetable
        # is by definition a member of `targetable_enemies_of(unit)`, so the
        # `not enemies` early return below is unreachable in exactly the case
        # this skips ahead of -- an empty list and a valid current target are
        # not simultaneously possible.
        taunted = self._reactions.taunt_target(unit)
        if taunted is not None:
            bus = getattr(self, "_native_targeting_bus", None)
            if bus is not None:
                bus.observe_commit(unit,reason="taunt")
            return taunted
        bus = getattr(self, "_native_targeting_bus", None)
        if bus is not None and bus.has_subscriber(unit):
            chosen = bus.select(unit)
            if chosen is not None:
                if chosen.uid != unit.target_uid:
                    unit.target_uid = chosen.uid
                    self.log.add(self.t, self.tick_index, EventKind.TARGET, unit, chosen)
                bus.observe_commit(unit,reason="controller")
                return chosen
        current = self.by_uid.get(unit.target_uid) if unit.target_uid else None
        # An untargetable target is dropped as if it had died, so attackers
        # re-pick rather than standing still waiting for it to reappear.
        if current is not None and current.alive and not current.is_untargetable:
            if bus is not None:
                bus.observe_commit(unit,reason="sticky")
            return current

        enemies = self.targetable_enemies_of(unit)
        if not enemies:
            if bus is not None:
                bus.observe_commit(unit,reason="empty")
            return None

        rule_name = getattr(unit, "targeting_rule", DEFAULT_TARGETING_RULE)
        rule = TARGETING_RULES.get(rule_name)
        if rule is None:
            log.warning(
                "unknown targeting_rule %r on %s -- falling back to %r",
                rule_name,
                unit.name,
                DEFAULT_TARGETING_RULE,
            )
            rule = TARGETING_RULES[DEFAULT_TARGETING_RULE]

        chosen = rule(unit, enemies)
        if chosen is not None and chosen.uid != unit.target_uid:
            unit.target_uid = chosen.uid
            self.log.add(self.t, self.tick_index, EventKind.TARGET, unit, chosen)
        if bus is not None:
            bus.observe_commit(unit,reason="selection")
        return chosen

    # -- movement ---------------------------------------------------------

    def _move_toward(self, unit: UnitInstance, target: UnitInstance, dt: float) -> None:
        if unit.is_rooted:
            return
        self._move_timers[unit.uid] += (
            dt * unit.derived_stats().movement_speed_multiplier
        )
        if self._move_timers[unit.uid] < self.config.seconds_per_hex:
            return
        self._move_timers[unit.uid] -= self.config.seconds_per_hex

        blocked = set(self.occupied) - {unit.position}
        step = self.board.next_step_toward(unit.position, target.position, blocked)
        if step is None:
            # No route to the target and not in range: treat it as unreachable
            # and let sticky targeting re-pick next tick, rather than stalling.
            self.clear_current_attack_target(unit)
            return
        origin = unit.position
        self.close_attack_session(unit)
        unit.position = step
        self._attack_sessions.invalidate_ineligible()
        self.log.add(
            self.t,
            self.tick_index,
            EventKind.MOVE,
            unit,
            target,
            **{"from": str(origin), "to": str(step)},
        )

    # -- auto-attacks -----------------------------------------------------

    def _progress_attack(
        self, unit: UnitInstance, target: UnitInstance, dt: float
    ) -> None:
        stats = unit.derived_stats()
        unit.attack_timer += dt
        period = stats.seconds_per_attack
        # Cap the carry-over so a long out-of-range gap cannot produce a burst
        # of stacked attacks the moment the unit closes.
        if unit.attack_timer > period:
            unit.attack_timer = period
        if unit.attack_timer < period:
            return
        unit.attack_timer -= period
        if self._auto_attack(unit, target) is False:
            unit.attack_timer += period  # A blocked custom command never launches.

    def _auto_attack(self, unit: UnitInstance, target: UnitInstance) -> bool | None:
        payload = self._prepare_attack(unit, target)
        if isinstance(payload, AttackCommand):
            return self._launch_command(unit, target, payload)
        if payload is not None and payload.target_override is not None:
            override = payload.target_override
            if (
                not override.alive
                or override.is_untargetable
                or override.position is None
                or override.team != 1 - unit.team
                or self.by_uid.get(override.uid) is not override
            ):
                raise ValueError(
                    "attack target override must be a living targetable positioned enemy in this fight"
                )
            target = override
        stats = unit.derived_stats()
        grants = (
            tuple(self._attack_grants.get(unit.uid, {}).items())
            if self._attack_grants
            else ()
        )
        is_crit = self.rng.random() < stats.crit_chance
        raw = payload.raw_damage if payload is not None else stats.attack_damage
        raw *= stats.crit_damage if is_crit else 1.0
        damage_type = (
            payload.damage_type if payload is not None else DamageType.PHYSICAL
        )
        if payload is not None:
            payload = replace(payload, raw_damage=raw)
        if grants:
            payload = self._compose_attack_grants(
                unit, target, payload, raw, damage_type, is_crit, grants
            )

        self.log.add(
            self.t,
            self.tick_index,
            EventKind.ATTACK,
            unit,
            target,
            raw=raw,
            crit=is_crit,
            ranged=stats.attack_range > 1,
        )

        if self._native_attack_bus is not None and self._native_attack_bus.observers:
            self._native_attack_bus.emit(unit, target, raw, damage_type, is_crit, "auto")
            if not unit.alive or not target.alive:
                return

        if stats.attack_range > 1:
            travel = (
                distance(unit.position, target.position)
                / self.config.projectile_hexes_per_second
            )
            self.projectiles.append(
                Projectile(
                    unit.uid, target.uid, travel, raw, damage_type, is_crit, payload
                )
            )
            self.log.add(
                self.t,
                self.tick_index,
                EventKind.PROJECTILE_LAUNCH,
                unit,
                target,
                travel=travel,
            )
            if unit._resource_policy is not None:
                from engine.resources import attack_launched
                attack_launched(unit)
            return

        if unit._resource_policy is not None:
            from engine.resources import attack_launched
            attack_launched(unit)
        self._land_attack(unit, target, raw, damage_type, is_crit, payload=payload)

    def _command_source_valid(self, witness) -> bool:
        unit = witness.source
        return (unit.alive and unit.current_hp > 0
                and self.by_uid.get(unit.uid) is unit and unit.position in self.board
                and unit._combat_generation == witness.source_generation
                and self._death_serials.get(unit.uid, 0) == witness.death_serial)

    @property
    def native_attacks(self):
        if self._native_attack_bus is None:
            from engine.native_attacks import NativeAttackLaunchBus

            self._native_attack_bus = NativeAttackLaunchBus(self)
        return self._native_attack_bus

    def command_launch_admitted(self, witness, target):
        if type(witness) is not CommandLaunch or witness.sim is not self:
            return False
        expected = self._native_command_launches.get(witness)
        return (expected is not None and expected[0] is target
                and expected[1] == target._combat_generation and self._command_source_valid(witness)
                and self.by_uid.get(target.uid) is target and target.alive and target.current_hp > 0
                and target.team != witness.source.team and not target.is_untargetable
                and target.position in self.board)

    def emit_attack_launch(self, witness, target):
        """Claim an actual custom launch once, before source-owned next-crit work."""
        if not self.command_launch_admitted(witness, target):
            return False
        self._native_command_launches.pop(witness)
        witness.launch_notified = True
        if self._native_attack_bus is not None and self._native_attack_bus.observers:
            self._native_attack_bus.emit(witness.source, target, witness.nominal_damage,
                                         witness.damage_type, witness.preview_is_crit,
                                         witness.source_label, command=True)
        return True

    def _launch_command(self, unit, target, command: AttackCommand) -> bool:
        try:
            valid_number = type(command.nominal_damage) in (int, float) and math.isfinite(command.nominal_damage)
        except OverflowError:
            valid_number = False
        if (not valid_number or command.nominal_damage < 0
                or not isinstance(command.damage_type, DamageType)
                or not isinstance(command.source_label, str) or not command.source_label
                or not callable(command.on_launch) or type(command.ready) is not bool
                or type(command.preview_is_crit) is not bool):
            raise ValueError("invalid custom attack command")
        if (not command.ready or not unit.alive or unit.current_hp <= 0
                or self.by_uid.get(unit.uid) is not unit
                or unit.position not in self.board
                or not target.alive or target.current_hp <= 0
                or self.by_uid.get(target.uid) is not target
                or target.is_untargetable or target.team == unit.team
                or target.position not in self.board):
            return False
        witness = CommandLaunch(self, unit, unit._combat_generation,
                                self._death_serials.get(unit.uid, 0),
                                command.nominal_damage, command.damage_type,
                                command.source_label)
        def guard():
            return self._command_source_valid(witness)
        grants = tuple(self._attack_grants.get(unit.uid, {}).items())
        if grants:
            witness.grant_payload = self._compose_attack_grants(
                unit, target, None, command.nominal_damage, command.damage_type,
                command.preview_is_crit, grants, lifetime_guard=guard,
            )
        if not guard():
            return False
        witness.preview_is_crit = command.preview_is_crit
        self._native_command_launches[witness] = (target, target._combat_generation)
        self.log.add(self.t, self.tick_index, EventKind.ATTACK, unit, target,
                     raw=command.nominal_damage, crit=command.preview_is_crit,
                     ranged=unit.derived_stats().attack_range > 1,
                     command=True, via=command.source_label)
        if unit._resource_policy is not None:
            from engine.resources import attack_launched
            attack_launched(unit)
        command.on_launch(witness)
        if not witness.launch_notified:
            self.emit_attack_launch(witness, target)
        return True

    def command_damage(self, witness, target, raw, damage_type, *, source_label,
                       attack_applying, damage_source_tag, native_spec=None,
                       native_amount_resolver=None) -> CommandImpact:
        """Admit actual spell packets and claim attack settlement before reentry."""
        if not isinstance(witness, CommandLaunch) or witness.sim is not self:
            return CommandImpact()
        try:
            valid_raw = type(raw) in (int, float) and math.isfinite(raw) and raw >= 0
        except OverflowError:
            valid_raw = False
        if (not valid_raw or not isinstance(damage_type, DamageType)
                or not isinstance(source_label, str) or not source_label.strip()
                or not isinstance(damage_source_tag, str) or not damage_source_tag.strip()
                or type(attack_applying) is not bool):
            raise ValueError("invalid command damage packet metadata")
        unit = witness.source
        if (not unit.alive or unit.current_hp <= 0
                or self.by_uid.get(unit.uid) is not unit
                or unit.position not in self.board
                or unit._combat_generation != witness.source_generation
                or self._death_serials.get(unit.uid, 0) != witness.death_serial
                or not target.alive or target.current_hp <= 0
                or self.by_uid.get(target.uid) is not target
                or target.team == unit.team or target.is_untargetable
                or target.position not in self.board):
            return CommandImpact()
        if type(attack_applying) is not bool:
            raise ValueError("command attack-applying policy must be boolean")
        result = CommandImpact()
        owns_attack = False

        def connected(packet):
            nonlocal result, owns_attack
            result = packet
            if attack_applying and not witness.attack_claimed:
                witness.attack_claimed = True
                owns_attack = True

        self.deal_damage(unit, target, raw, damage_type, source_label=source_label,
                         is_attack=attack_applying, damage_source_tag=damage_source_tag,
                         on_connected=connected, native_spec=native_spec,
                         native_amount_resolver=native_amount_resolver)
        def guard():
            return self._command_source_valid(witness)
        if owns_attack and guard():
            payload = witness.grant_payload
            if payload is not None and payload.on_hit is not None:
                if target.alive or not payload.on_hit_requires_living_target:
                    ability = unit.champion.ability
                    payload.on_hit(EffectContext(self, unit, target,
                        ability.params if ability is not None else {}, unit.combat_level,
                        amount=result.hp_loss, damage_type=damage_type,
                        is_crit=result.is_crit, source_label=source_label,
                        is_attack=True, damage_source_tag=damage_source_tag))
            if guard():
                self.grant_mana(unit, unit.derived_stats().mana_per_attack, reason="attack")
            if guard():
                self._fire_item_triggers(unit, EffectTrigger.ON_ATTACK, target=target,
                                         is_crit=result.is_crit, lifetime_guard=guard)
            if guard():
                self._fire_unit_trait_triggers(unit, EffectTrigger.ON_ATTACK, target=target,
                                               is_crit=result.is_crit, lifetime_guard=guard)
        return result

    def grant_attacks(
        self,
        recipient: UnitInstance,
        *,
        key: str,
        count: int,
        bonuses: StatBonuses,
        prepare_hit: Callable[[EffectContext], Callable[[EffectContext], None] | None],
    ) -> None:
        """Refresh one recipient-owned launch grant (doc 99 entry 161.25).

        Different keys coexist. Each factory runs once per launch after the
        primary crit roll, before launch consumption removes any grant bonus.
        It receives resolved primary raw/type/crit and returns an impact
        callback or None; either result consumes one charge. Impact callbacks
        receive primary HP loss. Launch consumption affects only the captured
        grant objects, including when a factory refreshes or adds a grant.
        """
        if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
            raise ValueError("attack grant count must be a positive integer")
        if not recipient.alive:
            return
        grants = self._attack_grants.setdefault(recipient.uid, {})
        old = grants.get(key)
        if old is not None:
            recipient.status_effects = [
                status
                for status in recipient.status_effects
                if status is not old.status
            ]
        status = StatusEffect(key, bonuses=StatBonuses(dict(bonuses.values)))
        recipient.add_status(status)
        grants[key] = _AttackGrant(count, status, prepare_hit)

    def secondary_attack(
        self,
        unit: UnitInstance,
        target: UnitInstance,
        *,
        source_label: str = "secondary_attack",
    ) -> bool:
        """Resolve a committed extra basic hit without primary preparation.

        Native damage, independent ordinary crit, external launch grants,
        mana, on-hit and item/trait on-attack pipelines remain active. Primary
        ability preparation/on-attack counters and the ordinary attack timer
        are untouched, preventing recursive extra strikes (161.66). A caller
        owns the delayed target selection; this immediate hit has no range or
        new action-permission check after commitment.
        """
        if (
            not unit.alive or unit.current_hp <= 0
            or self.by_uid.get(unit.uid) is not unit
            or unit.position not in self.board
            or not target.alive or target.current_hp <= 0
            or self.by_uid.get(target.uid) is not target
            or target.position not in self.board
            or target.is_untargetable or target.team == unit.team
        ):
            return False
        stats = unit.derived_stats()
        is_crit = self.rng.random() < stats.crit_chance
        raw = stats.attack_damage * (stats.crit_damage if is_crit else 1.0)
        payload = AttackPayload(
            raw, DamageType.PHYSICAL, source_label, is_replacement=False
        )
        grants = tuple(self._attack_grants.get(unit.uid, {}).items())
        if grants:
            payload = self._compose_attack_grants(
                unit, target, payload, raw, DamageType.PHYSICAL, is_crit, grants
            )
        self.log.add(
            self.t, self.tick_index, EventKind.ATTACK, unit, target,
            raw=raw, crit=is_crit, ranged=False, secondary=True,
        )
        if unit._resource_policy is not None:
            from engine.resources import attack_launched

            attack_launched(unit)
        self._land_attack(
            unit, target, raw, DamageType.PHYSICAL, is_crit,
            payload=payload, ability_attack_triggers=False,
        )
        return True

    def _compose_attack_grants(
        self,
        unit: UnitInstance,
        target: UnitInstance,
        payload: AttackPayload | None,
        raw: float,
        damage_type: DamageType,
        is_crit: bool,
        grants: tuple[tuple[str, _AttackGrant], ...],
        *, lifetime_guard: Callable[[], bool] | None = None,
    ) -> AttackPayload | None:
        """Capture callbacks before consuming charges; never re-read them at impact."""
        ability = unit.champion.ability
        ctx = EffectContext(
            self,
            unit,
            target,
            ability.params if ability is not None else {},
            unit.combat_level,
            amount=raw,
            damage_type=damage_type,
            is_crit=is_crit,
        )
        callbacks = []
        if payload is not None and payload.on_hit is not None:
            callbacks.append((payload.on_hit, payload.on_hit_requires_living_target))
        for _, grant in grants:
            callback = grant.prepare_hit(ctx)
            if callback is not None:
                if not callable(callback):
                    raise TypeError(
                        "attack grant prepare_hit must return a callable or None"
                    )
                callbacks.append((callback, True))
        if lifetime_guard is not None and not lifetime_guard():
            return payload
        # Consumption waits until every factory has run. Factories normally
        # see all launch bonuses, but may explicitly refresh their keys;
        # consuming a detached old grant must not remove the new one.
        for key, grant in grants:
            grant.remaining -= 1
            if grant.remaining == 0:
                unit.status_effects = [
                    status
                    for status in unit.status_effects
                    if status is not grant.status
                ]
                unit._invalidate()
                current = self._attack_grants.get(unit.uid, {})
                if current.get(key) is grant:
                    del current[key]
                if not current:
                    self._attack_grants.pop(unit.uid, None)
        if not callbacks:
            return payload
        launched = tuple(callbacks)

        def on_hit(impact: EffectContext) -> None:
            for callback, requires_living_target in launched:
                if lifetime_guard is not None and not lifetime_guard():
                    break
                if requires_living_target and not impact.target.alive:
                    continue
                callback(impact)

        if payload is not None:
            return replace(payload, on_hit=on_hit)
        return AttackPayload(raw, damage_type, on_hit=on_hit, is_replacement=False)

    def _prepare_attack(
        self, unit: UnitInstance, target: UnitInstance
    ) -> AttackPayload | AttackCommand | None:
        """Typed launch hook; ordinary attacks allocate no payload/context."""
        ability = unit.champion.ability
        if ability is None:
            return None
        hooks = effects.hooks_for(ability.effect_id, EffectTrigger.ON_ATTACK_PREPARE)
        if not hooks:
            return None
        ctx = EffectContext(self, unit, target, ability.params, unit.combat_level)
        payload = None
        for hook in hooks:
            candidate = hook(ctx)
            if candidate is not None:
                if not isinstance(candidate, (AttackPayload, AttackCommand)):
                    raise TypeError(
                        "ON_ATTACK_PREPARE must return AttackPayload or None (AttackCommand is also supported)"
                    )
                payload = candidate
        return payload

    def _land_attack(
        self,
        unit: UnitInstance,
        target: UnitInstance,
        raw: float,
        damage_type: DamageType,
        is_crit: bool,
        *,
        payload: AttackPayload | None = None,
        ability_attack_triggers: bool = True,
    ) -> None:
        """Resolve a connecting auto-attack: damage, mana, on-attack effects."""
        target_was_alive = target.alive
        from engine.combat_children import identity_for

        child = identity_for(self, unit)
        lost = self.deal_damage(
            unit,
            target,
            raw,
            damage_type,
            is_crit=is_crit,
            source_label=payload.source_label if payload is not None else "auto",
            can_crit=False,
            is_attack=True,
            damage_source_tag=child.profile.damage_source_tag if child is not None else None,
        )
        self.combat_augments.on_attack(unit, target, raw, damage_type, lost)
        if (
            payload is not None
            and payload.on_hit is not None
            and target_was_alive
            and (target.alive or not payload.on_hit_requires_living_target)
        ):
            ability = unit.champion.ability
            payload.on_hit(
                EffectContext(
                    self,
                    unit,
                    target,
                    ability.params if ability is not None else {},
                    unit.combat_level,
                    amount=lost,
                    damage_type=damage_type,
                    is_crit=is_crit,
                )
            )
        # Doc 01 sec 3.2: mana is granted for an attack that *lands*.
        self.grant_mana(unit, unit.derived_stats().mana_per_attack, reason="attack")
        self._fire_item_triggers(
            unit, EffectTrigger.ON_ATTACK, target=target, is_crit=is_crit
        )
        if ability_attack_triggers:
            self._fire_ability_triggers(
                unit, EffectTrigger.ON_ATTACK, target=target, is_crit=is_crit
            )
        self._fire_unit_trait_triggers(
            unit, EffectTrigger.ON_ATTACK, target=target, is_crit=is_crit
        )

    def _advance_projectiles(self, dt: float) -> None:
        still_flying: list[Projectile] = []
        for projectile in self.projectiles:
            projectile.remaining -= dt
            if projectile.remaining > 0:
                still_flying.append(projectile)
                continue
            source = self.by_uid[projectile.source_uid]
            target = self.by_uid[projectile.target_uid]
            if not target.alive or not source.alive:
                # The shot dissipates: no damage and no mana, since doc 01
                # sec 3.2 grants mana only for an attack that connects.
                self.log.add(
                    self.t,
                    self.tick_index,
                    EventKind.PROJECTILE_FIZZLE,
                    source,
                    target,
                    reason="target_dead" if not target.alive else "source_dead",
                )
                continue
            self._land_attack(
                source,
                target,
                projectile.raw_damage,
                projectile.damage_type,
                projectile.is_crit,
                payload=projectile.payload,
            )
        self.projectiles = still_flying

    # -- casting ----------------------------------------------------------

    @property
    def native_events(self):
        if self._native_event_bus is None:
            from engine.native_events import NativeGameplayEventBus

            self._native_event_bus = NativeGameplayEventBus(self)
        return self._native_event_bus

    def _native_event_actor_current(self, unit):
        if self._native_event_bus is None:
            return False
        try:
            self._native_event_bus.identity(unit)
        except ValueError:
            return False
        return True

    def _prepare_native_cast_event(self, unit, ability, *, mana_committed,
                                   ability_tags, native_spec, source_kind,
                                   source_effects_allowed, explicit_metadata):
        bus = self.native_events if explicit_metadata else self._native_event_bus
        if bus is None or (not bus.observers and not explicit_metadata):
            return None
        # Observing does not change the historical admission of legacy helpers.
        # Such a call supplies no authenticated prepared actor fact.
        if not explicit_metadata and not self._native_event_actor_current(unit):
            return None
        if not explicit_metadata and source_kind == "EngineCast" and self.native_levels is not None:
            protocol = self.native_levels.cast_protocol(unit)
            if protocol is not None:
                ability_tags = protocol.ability_tags
                source_kind = "SourceTaggedEngineCast"
        metadata = dict(ability=ability, params=ability.params, star_level=unit.combat_level,
            mana_committed=mana_committed, ability_tags=ability_tags, native_spec=native_spec,
            source_kind=source_kind, source_effects_allowed=source_effects_allowed)
        bus.validate_cast(unit, **metadata)
        return bus, metadata

    def _emit_native_cast_event(self, unit, observation):
        if observation is not None and self._native_event_actor_current(unit):
            bus, metadata = observation
            bus.emit_cast(unit, **metadata)

    def _try_cast(self, unit: UnitInstance, target: UnitInstance, *, ability_tags=None,
                  native_spec=None, source_kind="EngineCast", source_effects_allowed=True) -> bool:
        """Cast if ready. Returns True if the unit spent this tick casting."""
        if unit._resource_policy is not None and (not unit.alive or unit.current_hp <= 0 or unit.is_stunned):
            return False
        ability = unit.champion.ability
        if ability is not None and not effects.cast_source_admitted(ability.effect_id, self, unit):
            return False
        from engine import resources

        profile = resources.cast_profile(unit)
        if profile == "passive":
            # Preserve warn-once discovery without a fake resource commit.
            effects.resolve(unit.champion.ability.effect_id)
            return False
        if self.channels.active(unit):
            return True
        ability = unit.champion.ability
        if ability is None:
            return False
        # A passive-only primary is registered for discovery/dispatch, not a
        # mana cast. Legacy test mocks without metadata retain ON_CAST, and
        # missing IDs still follow the warn/resource path below (161.24).
        if (
            ability.effect_id in effects.EFFECTS
            and effects.EFFECT_TRIGGERS.get(ability.effect_id, EffectTrigger.ON_CAST)
            is not EffectTrigger.ON_CAST
            # An opt-in native cast primary (Elder, 161.85) replaces the passive primary.
            and effects.resolve_cast(ability.effect_id, ability.params)
            is effects.resolve(ability.effect_id)
        ):
            return False

        cost = resources.cast_cost(unit)
        if ability.cast_mode == "cooldown":
            if unit.cast_timer > 0:
                return False
        else:
            if unit.current_mana < cost.effective:
                return False

        spent = 0.0 if unit._resource_policy is not None else cost.effective
        fn = effects.resolve_cast(ability.effect_id, ability.params)
        explicit_metadata = (ability_tags is not None or native_spec is not None
            or type(source_kind) is not str or source_kind != "EngineCast" or source_effects_allowed is not True)
        if fn is None:
            # Unimplemented ability: consume the resource and log, but do not
            # crash and do not stall the unit forever (doc 02 sec 2).
            observation = self._prepare_native_cast_event(unit, ability,
                mana_committed=spent if ability.cast_mode != "cooldown" else 0.0,
                ability_tags=ability_tags, native_spec=native_spec,
                source_kind="EngineSkippedCast" if source_kind == "EngineCast" else source_kind,
                source_effects_allowed=source_effects_allowed, explicit_metadata=explicit_metadata)
            self._consume_cast_resource(unit, cost=cost)
            self.log.add(
                self.t,
                self.tick_index,
                EventKind.CAST_SKIPPED,
                unit,
                target,
                ability=ability.name,
                effect_id=ability.effect_id,
                reason="effect_not_implemented",
            )
            self._emit_native_cast_event(unit, observation)
            # The mana was still spent, so the cast still counts for items
            # (doc 99 entry 161.14) and traits (161.16). Replicator re-runs
            # the ability's own hooks, and an unimplemented one has none.
            self._fire_trait_triggers(
                unit.team, EffectTrigger.ON_CAST, unit=unit, target=target
            )
            self._fire_cast_items(unit, target, spent)
            return False

        effects.validate_parameters(ability.effect_id, ability.params, unit.combat_level)

        # A ready channel outside its attachment range must allow movement,
        # rather than logging a rejected start every tick (161.37).
        if ability.cast_mode == "channel" and (
            not unit.alive or unit.current_hp <= 0 or unit.is_stunned
            or self.by_uid.get(unit.uid) is not unit
            or target is None or not target.alive or target.current_hp <= 0
            or target.is_untargetable or target.team == unit.team
            or self.by_uid.get(target.uid) is not target
            or unit.position is None
            or target.position is None
            or distance(unit.position, target.position)
            > unit.derived_stats().attack_range
        ):
            return False

        mana_debited = cost.pending if ability.cast_mode == "channel" else (spent if ability.cast_mode != "cooldown" else 0.0)
        observation = self._prepare_native_cast_event(unit, ability,
            mana_committed=mana_debited, ability_tags=ability_tags, native_spec=native_spec,
            source_kind=source_kind, source_effects_allowed=source_effects_allowed,
            explicit_metadata=explicit_metadata)
        self._consume_cast_resource(
            unit, retain_mana=ability.cast_mode == "channel", cost=cost
        )
        event = self.log.add(
            self.t,
            self.tick_index,
            EventKind.CAST,
            unit,
            target,
            ability=ability.name,
            effect_id=ability.effect_id,
            mana_spent=spent,
            mana_debited=mana_debited,
        )
        self.combat_augments.on_mana(unit, mana_debited)
        token = object()
        self._native_cast_receipts[token] = (unit, unit._combat_generation, event)
        ctx = EffectContext(
            sim=self,
            source=unit,
            target=target,
            params=ability.params,
            star_level=unit.combat_level,
            native_cast_token=token,
        )
        try:
            self._emit_native_cast_event(unit, observation)
            fn(ctx)
        finally:
            self._native_cast_receipts.pop(token, None)
        # Traits that react to a cast (Replicator's second casting) run after
        # the ability has resolved, so they see its full effect.
        self._fire_trait_triggers(
            unit.team, EffectTrigger.ON_CAST, unit=unit, target=target
        )
        self._fire_cast_items(unit, target, spent)
        return True

    def take_native_cast(self, source, token):
        """Consume an actual same-fight source/generation-bound cast witness once."""
        if type(token) is not object:
            return False
        receipt = self._native_cast_receipts.get(token)
        if receipt is None:
            return False
        unit, generation, event = receipt
        if (unit is not source or self.by_uid.get(source.uid) is not source
                or generation != source._combat_generation
                or not any(row is event for row in self.log.events)):
            return False
        del self._native_cast_receipts[token]
        return True

    def _fire_cast_items(
        self, unit: UnitInstance, target: UnitInstance, spent: float
    ) -> None:
        """Items that react to a cast (doc 99 entry 161.14): the caster's own,
        then every living ally's, each told the mana spent."""
        self._fire_item_triggers(
            unit, EffectTrigger.ON_CAST, target=target, amount=spent
        )
        for ally in self.living(unit.team):
            if ally is not unit:
                self._fire_item_triggers(
                    ally, EffectTrigger.ON_ALLY_CAST, target=unit, amount=spent
                )

    def _consume_cast_resource(
        self, unit: UnitInstance, *, retain_mana: bool = False, cost=None
    ) -> None:
        ability = unit.champion.ability
        assert ability is not None
        self.close_attack_session(unit)
        from engine.resources import cast_cost

        cost = cast_cost(unit) if cost is None else cost
        rage = unit._resource_policy is not None
        mana_spent = 0.0 if rage else cost.effective
        if cost.ordinary:
            # Clear before observers: a callback may apply a fresh next charge.
            unit._pending_mana_reave_flat = 0.0
        owns_lock = (
            ability.params.get("NativeOwnedCastLock") is True
            and effects.is_implemented(ability.effect_id, params=ability.params)
            and ability.effect_id in effects._PARAMETER_VALIDATORS
        )
        if not owns_lock:
            unit.mana_locked_until = (
                self.t if retain_mana else self.t + self.config.mana_lock_seconds
            )
        if rage:
            unit.current_mana = 0.0
        elif ability.cast_mode == "cooldown":
            unit.cast_timer = ability.cooldown_seconds or 0.0
        elif retain_mana:
            unit.current_mana = max(0.0, unit.current_mana - cost.pending)
        else:
            # Ordinary overflow survives the actual effective cost.
            unit.current_mana = max(0.0, unit.current_mana - cost.effective)
        # Ionic Spark punishes the cast itself, scaled by the mana it cost, so
        # a cooldown-caster still counts for its notional bar.
        for enemy in self.enemies_of(unit):
            self._fire_item_triggers(
                enemy, EffectTrigger.ON_ENEMY_CAST, target=unit, amount=mana_spent
            )

    def _fire_ability_triggers(
        self,
        unit: UnitInstance,
        trigger: EffectTrigger,
        target: UnitInstance | None = None,
        amount: float = 0.0,
        is_crit: bool = False,
        damage_blocked: float = 0.0,
        enemy_death_target_match: bool | None = None,
        *,
        damage_type: DamageType | None = None,
        source_label: str = "",
        is_attack: bool = False,
        trigger_effects: bool = True,
        can_crit: bool = True,
        damage_source_tag: str = "",
        health_delta: float = 0.0,
    ) -> list[float]:
        """Run a champion's *ability* hooks for a non-cast trigger.

        Most of the 29 champions the fetch script declined to canonicalise have
        a passive as well as an active -- "Every third attack...", "Attacks
        deal bonus magic damage". Those passives are registered on ON_ATTACK,
        ON_HIT, ON_DAMAGED or PERIODIC against the same ``ability_<Name>``
        effect_id as the active, which the multi-hook registry supports
        directly (doc 99 entry 35.1).
        """
        ability = unit.champion.ability
        if ability is None:
            return []
        hooks = effects.hooks_for(ability.effect_id, trigger)
        out: list[float] = []
        for fn in hooks:
            result = fn(
                EffectContext(
                    sim=self,
                    source=unit,
                    target=target,
                    params=ability.params,
                    star_level=unit.combat_level,
                    amount=amount,
                    is_crit=is_crit,
                    damage_blocked=damage_blocked,
                    enemy_death_target_match=enemy_death_target_match,
                    damage_type=damage_type,
                    source_label=source_label,
                    is_attack=is_attack,
                    trigger_effects=trigger_effects,
                    can_crit=can_crit,
                    damage_source_tag=damage_source_tag,
                    health_delta=health_delta,
                )
            )
            if isinstance(result, (int, float)) and not isinstance(result, bool):
                out.append(float(result))
        return out

    # -- mana -------------------------------------------------------------

    def grant_mana(self, unit: UnitInstance, amount: float, reason: str = "") -> float:
        """Add mana, letting it overflow past the cap (doc 01 sec 3.2)."""
        if self.data.combat_children is not None:
            from engine.combat_children import identity_for

            child = identity_for(self, unit)
            if child is not None and child.profile.manaless:
                return 0.0
        if unit._resource_policy is not None:
            return 0.0
        if amount <= 0 or not unit.alive:
            return 0.0
        # Real TFT locks a champion out of mana gain for 1s after it casts, so
        # a tank does not convert the damage it takes mid-cast straight back
        # into its next cast (doc 99 entry 36.7).
        if unit.mana_locked_until > self.t or (unit.status_effects and any(
            status.mana_lock for status in unit.status_effects
        )):
            return 0.0
        amount *= 1.0 + unit.mana_gain_bonus
        unit.current_mana += amount
        self.log.add(
            self.t,
            self.tick_index,
            EventKind.MANA,
            unit,
            amount=amount,
            total=unit.current_mana,
            reason=reason,
        )
        return amount

    def _mana_from_damage_taken(
        self,
        unit: UnitInstance,
        pre_mitigation: float,
        hp_lost: float,
        after_resists: float | None = None,
    ) -> None:
        """Doc 01 sec 3.2: Tanks build mana from damage taken, capped per hit.

        What "post-mitigation" means when a shield eats the hit is genuinely
        ambiguous -- the wiki gives the 1%/3%/42.5 numbers but does not say
        whether absorbed damage counts. Both readings are selectable via
        ``damage_mana_post_mitigation_basis`` (doc 99 entry 5.4). Note the 1%
        pre-mitigation term applies either way, so a fully-shielded tank still
        generates some mana.
        """
        if getattr(self.data, "combat_rules", None) is not None:
            return  # The two native stages have already settled before shields.
        if not self.config.generates_mana_from_damage(unit.champion.role):
            return
        if self.config.damage_mana_post_mitigation_basis == "after_resists":
            post = hp_lost if after_resists is None else after_resists
        else:
            post = hp_lost
        gained = (
            pre_mitigation * self.config.damage_mana_pre_mitigation_pct
            + post * self.config.damage_mana_post_mitigation_pct
        )
        gained = min(gained, self.config.damage_mana_cap_per_instance)
        if gained > 0:
            self.grant_mana(unit, gained, reason="damage_taken")

    def _native_damage_mana_stage(self, unit, source_tag: str | None, basis: str, amount: float) -> None:
        rules = getattr(self.data, "combat_rules", None)
        if rules is None:
            return
        from engine.native_combat_rules import damage_mana_grants
        pre = amount if basis == "pre_mitigation" else 0.0
        post = amount if basis == "post_mitigation_pre_shield" else 0.0
        grants = damage_mana_grants(rules, unit.champion.id, () if source_tag is None else (source_tag,), pre, post)
        for stream, gained in zip(rules.damage_mana_streams, grants, strict=True):
            if stream.basis == basis and gained > 0:
                self.grant_mana(unit, gained, reason="damage_taken:" + basis)

    # -- damage primitives (doc 03 sec 2.4) -------------------------------

    def mitigation_multiplier(
        self, target: UnitInstance, damage_type: DamageType, *, armor_ignore: float = 0.0
    ) -> float:
        """Diminishing-returns mitigation: K / (K + resist) (doc 01 sec 3.3)."""
        if damage_type is DamageType.TRUE:
            return 1.0
        stats = target.derived_stats()
        resist = (
            stats.armor if damage_type is DamageType.PHYSICAL else stats.magic_resist
        )
        if damage_type is DamageType.PHYSICAL:
            resist *= 1.0 - armor_ignore
        k = self.config.armor_mitigation_constant
        denominator = k + resist
        if not math.isfinite(denominator) or denominator <= 0:
            raise ValueError("resistance is outside the finite positive mitigation domain")
        return k / denominator

    def deal_companion_damage(
        self, record, target, raw, damage_type, *, offense_profile,
        damage_source_tag, is_attack=False, is_crit=False, source_label,
    ) -> DamageResult:
        """Apply one owned child packet without inheriting owner offense.

        ``raw`` is noncritical; the caller supplies its independently rolled
        crit flag. Owner actor/Fae attribution and retaliation use the declared
        projection, while child-only packets never mint owner kill/attack procs.
        """
        from engine.offgrid_companions import CompanionManager, CompanionRecord

        if type(offense_profile) is not CompanionOffenseProfile:
            raise ValueError("companion packet requires a typed offense profile")
        # Revalidate even a low-level caller-created frozen instance.
        offense_profile.__post_init__()
        try:
            valid = type(raw) in (int, float) and math.isfinite(raw) and raw >= 0
        except OverflowError:
            valid = False
        if (not valid or not isinstance(damage_type, DamageType)
                or type(is_attack) is not bool or type(is_crit) is not bool
                or not isinstance(source_label, str) or not source_label.strip()
                or not isinstance(damage_source_tag, str) or not damage_source_tag.strip()
                or damage_source_tag != damage_source_tag.strip()):
            raise ValueError("invalid companion damage packet")
        amount = float(raw) * (offense_profile.crit_damage if is_crit else 1.0)
        total = amount * (1.0 + offense_profile.damage_amp) * offense_profile.outgoing_multiplier
        if not math.isfinite(amount) or not math.isfinite(total):
            raise ValueError("companion damage packet overflows")
        manager = getattr(self, "_offgrid_companions", None)
        if (not isinstance(record, CompanionRecord)
                or not isinstance(manager, CompanionManager)
                or record._manager is not manager or not manager.valid(record)
                or not isinstance(target, UnitInstance)
                or self.by_uid.get(target.uid) is not target
                or not target.alive or target.current_hp <= 0
                or target.team == record.owner.team or target.position not in self.board
                or (is_attack and target.is_untargetable)):
            return DamageResult()
        impact = DamageResult()

        def connected(result):
            nonlocal impact
            impact = result

        self._reactions.damage(target, lambda: self._deal_damage(
            record.owner, target, amount, damage_type, is_crit=is_crit,
            source_label=source_label, trigger_effects=True, can_crit=False,
            is_attack=is_attack, damage_source_tag=damage_source_tag,
            allow_omnivamp=False, on_connected=connected,
            _companion_offense=offense_profile,
        ))
        return impact

    def _on_mana_reave_applied(self, source, target, amount) -> None:
        """Forward actual successful applications to fight-owned listeners."""
        for observer in tuple(self._mana_reave_observers):
            observer(source, target, amount)

    @property
    def native_damage(self):
        """Lazily allocate the optional original-actor native phase bus."""
        if self._native_damage_bus is None:
            from engine.native_damage import NativeDamageBus

            self._native_damage_bus = NativeDamageBus(self)
        return self._native_damage_bus

    def deal_damage(
        self,
        source: UnitInstance | None,
        target: UnitInstance,
        amount: float,
        damage_type: DamageType,
        *,
        is_crit: bool = False,
        source_label: str = "",
        trigger_effects: bool = True,
        can_crit: bool = True,
        on_kill: Callable[[], None] | None = None,
        is_attack: bool = False,
        damage_source_tag: str | None = None,
        allow_omnivamp: bool = True,
        on_connected: Callable[[DamageResult], None] | None = None,
        native_spec=None,
        native_amount_resolver=None,
    ) -> float:
        """Settle nested damage before owned shield/Sleep reactions (161.31)."""
        if native_amount_resolver is not None and (native_spec is None or not callable(native_amount_resolver)):
            raise ValueError("native amount resolver requires an explicit native spec")

        def apply(frame=None):
            return self._reactions.damage(target, lambda: self._deal_damage(
                source,
                target,
                amount,
                damage_type,
                is_crit=is_crit,
                source_label=source_label,
                trigger_effects=trigger_effects,
                can_crit=can_crit,
                on_kill=on_kill,
                is_attack=is_attack,
                damage_source_tag=damage_source_tag,
                allow_omnivamp=allow_omnivamp,
                on_connected=on_connected,
                _native_frame=frame,
                _native_amount_resolver=native_amount_resolver,
            ))

        if native_spec is not None:
            from engine.native_damage import NativeDamageSpec, amount_value

            if (type(native_spec) is not NativeDamageSpec
                    or native_spec.type_tag != "Damage.Type." + damage_type.value.title()
                    or (damage_source_tag is not None and damage_source_tag != native_spec.source_tag)):
                raise ValueError("native damage spec and packet metadata differ")
            amount_value(amount)
            damage_source_tag = native_spec.source_tag
            with self.native_damage.application(source, target, native_spec, 0) as frame:
                return apply(frame)
        return apply()

    def _deal_damage(
        self,
        source: UnitInstance | None,
        target: UnitInstance,
        amount: float,
        damage_type: DamageType,
        *,
        is_crit: bool = False,
        source_label: str = "",
        trigger_effects: bool = True,
        can_crit: bool = True,
        on_kill: Callable[[], None] | None = None,
        is_attack: bool = False,
        damage_source_tag: str | None = None,
        allow_omnivamp: bool = True,
        on_connected: Callable[[DamageResult], None] | None = None,
        _companion_offense: CompanionOffenseProfile | None = None,
        _native_frame=None,
        _native_amount_resolver=None,
    ) -> float:
        """Apply damage through mitigation, amp, shields and HP.

        ``can_crit=False`` suppresses a Precision roll for burn/bleed ticks
        and riders (doc 99 entry 161.16), or for attack payloads whose crit
        was already resolved at launch (doc 99 entry 161.24).

        ``on_kill`` owns a positive-HP lethal transition (161.34). A rescue
        cancels it; nested zero-HP cleanup preserves it. It runs once after
        death/takedown hooks, before deferred shield/Sleep reactions, even if
        its damage source died during the packet.

        Returns the HP actually lost (shield absorption excluded).
        """
        if enemy_invulnerable(self, source, target):
            return 0.0
        if (_native_frame is None and self._native_damage_bus is not None
                and self._native_damage_bus.observers and target.alive and amount > 0):
            from engine.native_damage import NativeDamageSpec

            arguments = locals().copy()
            arguments.pop("self")
            tag = damage_source_tag or ("Damage.Source.Unit" if source is not None else "Damage.Source.Environment")
            tags = frozenset(("Damage.Specifiers.AppliesOnAttack",)) if is_attack else frozenset()
            spec = NativeDamageSpec(tag, "Damage.Type." + damage_type.value.title(), tags)
            with self.native_damage.application(
                    source, target, spec, amount, native_semantics=False,
                    source_effects_allowed=_companion_offense is None) as frame:
                arguments["_native_frame"] = frame
                # Local imports are not arguments to the recursive, framed call.
                arguments.pop("NativeDamageSpec", None)
                return self._deal_damage(**arguments)
        native_mode = _native_frame is not None and _native_frame.native_semantics
        damage_specifiers = _native_frame.spec.specifier_tags if _native_frame is not None else frozenset()
        explicit_origin = native_mode or damage_source_tag is not None
        if damage_source_tag is None and not native_mode:
            damage_source_tag = "Damage.Source.Unit" if source is not None else "Damage.Source.Environment"
        if damage_source_tag is not None and (not isinstance(damage_source_tag, str) or not damage_source_tag):
            raise ValueError("damage source tag must be a nonempty string")
        if type(allow_omnivamp) is not bool or (on_connected is not None and not callable(on_connected)):
            raise ValueError("invalid damage packet policy")
        if not target.alive or (amount <= 0 and _native_frame is None):
            return 0.0
        if self.wisp_effects.dodge(target, is_attack):
            return 0.0
        external_wisp = _companion_offense is None and source_label.startswith("wisp_external:")
        # A restored positive-HP target begins a new lethal lifetime. Nested
        # zero-HP cleanup preserves the packet that actually depleted it.
        if target.current_hp > 0 and self._pending_lethal_callbacks:
            self._pending_lethal_callbacks.pop(target.uid, None)

        if _native_frame is not None:
            from engine.native_artifacts import resolve_native_crit
            from engine.native_damage import amount_value, tag_matches

            spec = _native_frame.spec
            _native_frame.emit("PreCalculation")
            if not target.alive:
                return 0.0
            if native_mode:
                amount = amount_value(_native_amount_resolver() if _native_amount_resolver is not None else amount)
                stats = source.derived_stats() if source is not None else None
                is_crit = resolve_native_crit(
                    spec.packet_tags, can_spell_crit=source.has_precision if source is not None else False,
                    chance=stats.crit_chance if stats is not None else 0,
                    draw=self.rng.random, spec_tags=spec.spec_tags,
                )
            else:
                amount = _native_frame.amount
            _native_frame.is_crit = is_crit
            if native_mode:
                _native_frame.amount = _native_frame.pre_crit_damage = amount
                amount = _native_frame.emit("NativePreCritMultiplier")
                if is_crit and source is not None:
                    amount *= source.derived_stats().crit_damage
                allow_omnivamp = allow_omnivamp and not tag_matches(spec.packet_tags, "Damage.Specifiers.DoNotApplyOmnivamp")

        # Precision (Infinity Edge, Jeweled Gauntlet, Fateweaver) lets ability
        # damage critically strike. Auto-attacks roll their own crit in
        # `_auto_attack` and arrive with `is_crit` already decided, so only
        # non-attack damage is rolled here (doc 99 entry 36.2).
        if (
            source is not None
            and not native_mode
            and can_crit
            and _companion_offense is None
            and not external_wisp
            and not is_crit
            and source_label not in ("auto", "")
            and source.has_precision
        ):
            stats = source.derived_stats()
            if stats.crit_chance > 0 and self.rng.random() < stats.crit_chance:
                is_crit = True
                amount *= stats.crit_damage

        self.resistance_effects.refresh()
        pre_mitigation = amount
        armor_ignore = 0.0
        if source is not None and damage_type is DamageType.PHYSICAL and _companion_offense is None:
            ignored = self._fire_ability_triggers(
                source, EffectTrigger.PHYSICAL_ARMOR_IGNORE, target=target,
                damage_type=damage_type, source_label=source_label,
                is_attack=is_attack, trigger_effects=trigger_effects,
                damage_source_tag=damage_source_tag,
            )
            armor_ignore = max((v for v in ignored if math.isfinite(v) and 0 <= v <= 1), default=0.0)
        mitigation = (
            self.mitigation_multiplier(target, damage_type, armor_ignore=armor_ignore)
            if armor_ignore > 0 else self.mitigation_multiplier(target, damage_type)
        )
        mitigated = amount * mitigation
        incoming = pre_mitigation

        # Doc 01 sec 3.3: amp and reduction apply multiplicatively *after*
        # armour/MR mitigation.
        native_unit_origin = (not native_mode or tag_matches(_native_frame.spec.packet_tags, "Damage.Source.Unit"))
        if source is not None and not external_wisp and native_unit_origin:
            amplification = 1.0 + (source.derived_stats().damage_amp if _companion_offense is None
                                   else _companion_offense.damage_amp)
            mitigated *= amplification
            incoming *= amplification
            # Conditional amps depend on who is being hit (Giant Slayer vs
            # Tanks), so they cannot live in the attacker's stat block.
            if trigger_effects and _companion_offense is None:
                conditional = self._damage_multiplier_from_items(source, target, damage_source_tag=damage_source_tag or "")
                mitigated *= conditional
                incoming *= conditional
        outgoing = (
            _companion_offense.outgoing_multiplier if _companion_offense is not None
            else 1.0 if external_wisp or not native_unit_origin else self.wisp_effects.outgoing_multiplier(source)
        )
        mitigated *= outgoing
        incoming *= outgoing
        if _native_frame is not None:
            _native_frame.is_crit = is_crit
            _native_frame.amount = _native_frame.pre_mitigated = incoming
            revised_incoming = _native_frame.emit("PreMitigation")
            if native_mode:
                pre_mitigation = _native_frame.pre_mitigated
            # Native public PreMitigation may change resistance before it is read.
            self.resistance_effects.refresh()
            revised_mitigation = self.mitigation_multiplier(target, damage_type, armor_ignore=armor_ignore)
            if native_mode or revised_incoming != incoming or revised_mitigation != mitigation:
                mitigated = revised_incoming * revised_mitigation
            incoming = revised_incoming
        self._native_damage_mana_stage(target, damage_source_tag, "pre_mitigation", incoming)
        reductions = self._fire_item_triggers(
            target,
            EffectTrigger.INCOMING_DAMAGE_REDUCTION,
            target=source,
            amount=mitigated,
            damage_type=damage_type,
            is_crit=is_crit,
            source_label=source_label,
            can_crit=can_crit,
            is_attack=is_attack,
            trigger_effects=trigger_effects,
            damage_specifier_tags=damage_specifiers,
        )
        reduction = max(
            (r for r in reductions if math.isfinite(r) and 0 <= r <= 1), default=0
        )
        if native_mode:
            target_stats = target.derived_stats()
            incoming_multiplier = (1.0 - reduction) * (
                target_stats.incoming_damage_multiplier if target_stats.incoming_damage_multiplier is not None
                else 1.0 - target_stats.durability)
            if damage_type is DamageType.TRUE:
                incoming_multiplier = max(incoming_multiplier, 1.0)
            mitigated *= incoming_multiplier
        else:
            mitigated *= 1.0 - reduction
            mitigated *= 1.0 - target.derived_stats().durability
        if _native_frame is not None:
            if native_mode:
                mitigated = max(0.0, mitigated - (0.0 if damage_type is DamageType.TRUE else
                                                 getattr(target.derived_stats(), "flat_damage_block", 0.0)))
            _native_frame.amount = _native_frame.post_mitigated = mitigated
            mitigated = _native_frame.emit("PreApply")
            _native_frame.post_apply_damage = mitigated

        self._native_damage_mana_stage(target, damage_source_tag, "post_mitigation_pre_shield", mitigated)
        absorbed = self._absorb_with_shields(target, mitigated, damage_type)
        blocked = max(0.0, incoming - mitigated) + absorbed
        health_floor = target.derived_stats().health_min
        if (type(health_floor) not in (int, float) or not math.isfinite(health_floor)
                or health_floor < 0 or health_floor > target.derived_stats().max_health):
            raise ValueError("native minimum health is outside the representable domain")
        before_health = target.current_hp
        if health_floor:
            target.current_hp = max(min(before_health - (mitigated - absorbed),
                                        target.derived_stats().max_health), health_floor)
            health_delta = target.current_hp - before_health
            hp_lost = max(0.0, -health_delta)
        else:
            hp_lost = min(mitigated - absorbed, target.current_hp)
            target.current_hp -= hp_lost
            health_delta = -hp_lost
        if _native_frame is not None:
            _native_frame.amount = _native_frame.damage_remaining = mitigated - absorbed
            _native_frame.absorbed, _native_frame.hp_lost = absorbed, hp_lost
            _native_frame.health_delta = health_delta
            _native_frame.emit("PostApply")
        if on_kill is not None and hp_lost > 0 and target.current_hp <= 0:
            self._pending_lethal_callbacks[target.uid] = on_kill
        # Rakan selection uses unrounded enemy HP loss, not log display rounding (161.32).
        if source is not None and source.team != target.team and hp_lost > 0:
            self.damage_dealt[source.uid] = (
                self.damage_dealt.get(source.uid, 0.0) + hp_lost
            )
            if _companion_offense is None and self.by_uid.get(source.uid) is source:
                self._contributors.setdefault(target.uid, set()).add(source.uid)

        self.log.add(
            self.t,
            self.tick_index,
            EventKind.DAMAGE,
            source,
            target,
            amount=round(mitigated, 3),
            pre_mitigation=round(pre_mitigation, 3),
            absorbed=round(absorbed, 3),
            hp_lost=round(hp_lost, 3),
            type=damage_type.value,
            crit=is_crit,
            via=source_label,
            hp=round(target.current_hp, 2),
            **({"damage_source_tag": damage_source_tag} if explicit_origin else {}),
            **({"companion_proxy": True} if _companion_offense is not None else {}),
            **({"native_application_id": _native_frame.application_id,
                "source_item_instance_uid": _native_frame.spec.source_item_instance_uid,
                "damage_specifier_tags": sorted(_native_frame.spec.specifier_tags),
                "native_crit_condition": _native_frame.spec.crit_condition,
                "causal_parent_application_id": _native_frame.spec.causal_parent_application_id}
               if native_mode else {}),
        )
        if health_delta != 0:
            self._notify_unit_health_changed(target)
        if on_connected is not None:
            on_connected(DamageResult(True, hp_lost, is_crit, mitigated, absorbed))
        if health_delta != 0:
            self._fire_ability_triggers(
                target, EffectTrigger.ON_HEALTH_CHANGED, target=source,
                amount=abs(health_delta), health_delta=health_delta, damage_type=damage_type,
                source_label=source_label, damage_source_tag=damage_source_tag,
                is_attack=is_attack, trigger_effects=trigger_effects,
                can_crit=can_crit, is_crit=is_crit,
            )

        # ``mitigated`` is the damage that got past armour/MR but before any
        # shield absorbed it -- the alternative basis for the 3% term.
        self._mana_from_damage_taken(target, pre_mitigation, hp_lost, mitigated)
        # Victim item defenses observe every actual packet, including burns
        # whose source suppresses outgoing riders. Legacy reflection receives
        # the original suppression flag and guards its own nonrecursive path.
        self._fire_item_triggers(
            target,
            EffectTrigger.ON_DAMAGED,
            target=source,
            amount=mitigated,
            damage_type=damage_type,
            is_crit=is_crit,
            damage_blocked=blocked,
            source_label=source_label,
            can_crit=can_crit,
            is_attack=is_attack,
            trigger_effects=trigger_effects,
            damage_source_tag=damage_source_tag or "",
            damage_specifier_tags=damage_specifiers,
        )
        if trigger_effects:
            self._fire_ability_triggers(
                target,
                EffectTrigger.ON_DAMAGED,
                target=source,
                amount=mitigated,
                damage_blocked=blocked,
            )
            if source is not None and is_crit and _companion_offense is None:
                self._fire_item_triggers(
                    source,
                    EffectTrigger.ON_CRITICAL_HIT,
                    target=target,
                    amount=mitigated,
                    is_crit=True,
                    damage_type=damage_type,
                    source_label=source_label,
                    can_crit=can_crit,
                    is_attack=is_attack,
                    trigger_effects=trigger_effects,
                )
            # ON_HIT is the attacker's side of the same event -- shreds and
            # on-hit riders (Last Whisper, Void Staff) live here. Without this
            # dispatch an ON_HIT item is registered, warns about nothing, and
            # silently never fires (doc 99 entry 33.2).
            if source is not None and source.alive and _companion_offense is None:
                self._fire_item_triggers(
                    source,
                    EffectTrigger.ON_HIT,
                    target=target,
                    amount=mitigated,
                    is_crit=is_crit,
                    damage_type=damage_type,
                    source_label=source_label,
                    can_crit=can_crit,
                    is_attack=is_attack,
                    trigger_effects=trigger_effects,
                    damage_source_tag=damage_source_tag or "",
                    damage_specifier_tags=damage_specifiers,
                )
                self._fire_ability_triggers(
                    source,
                    EffectTrigger.ON_HIT,
                    target=target,
                    amount=mitigated,
                    is_crit=is_crit,
                    damage_type=damage_type,
                    source_label=source_label,
                    is_attack=is_attack,
                    trigger_effects=trigger_effects,
                    can_crit=can_crit,
                    damage_source_tag=damage_source_tag,
                )
                self._fire_unit_trait_triggers(
                    source,
                    EffectTrigger.ON_HIT,
                    target=target,
                    amount=mitigated,
                    is_crit=is_crit,
                )

        # Omnivamp: heal the attacker for a fraction of damage dealt. Sources
        # are the wearer's items plus their role's innate share (Fighters get
        # 10%). Measured on damage that landed, so a fully-absorbed hit heals
        # nothing (doc 99 entry 9.2).
        if allow_omnivamp and _companion_offense is None and source is not None and source.alive and hp_lost > 0:
            omnivamp = source.derived_stats().omnivamp + self.config.omnivamp_for(
                source.champion.role
            )
            if omnivamp > 0:
                self.heal(source, hp_lost * omnivamp, source_label="omnivamp")

        if _companion_offense is None:
            self.wisp_effects.after_damage(source, target, hp_lost, source_label)
        fae_damage = max(0.0, hp_lost)
        if not self.fae.native_damage_basis:
            fae_damage += absorbed
        self.fae.damage(source, target, fae_damage)
        if (source is not None and damage_type is DamageType.PHYSICAL
                and _companion_offense is None):
            self._fire_ability_triggers(
                source, EffectTrigger.PHYSICAL_POST_APPLY, target=target,
                amount=mitigated, damage_type=damage_type, is_crit=is_crit,
                source_label=source_label, is_attack=is_attack,
                trigger_effects=trigger_effects, can_crit=can_crit,
                damage_source_tag=damage_source_tag)
        if hp_lost > 0:
            self.combat_augments.after_damage(target)
        if target.current_hp <= 0:
            self._kill(target, source if _companion_offense is None else None,
                application_id=_native_frame.application_id if _native_frame is not None else None,
                native_spec=_native_frame.spec if _native_frame is not None and _native_frame.native_semantics else None,
                source_effects_allowed=_companion_offense is None)
        elif trigger_effects and hp_lost > 0 and source is not None:
            self.combat_augments.bonus_damage(source, target, hp_lost)
        return hp_lost

    def _absorb_with_shields(
        self, target: UnitInstance, amount: float, damage_type: DamageType
    ) -> float:
        """Shields soak damage before HP; type-specific shields only match."""
        remaining = amount
        absorbed = 0.0
        for shield in target.shields:
            if remaining <= 0:
                break
            if (
                shield.damage_type is not None
                and shield.damage_type != damage_type.value
            ):
                continue
            taken = min(shield.amount, remaining)
            shield.amount -= taken
            remaining -= taken
            absorbed += taken
        if any(s.expired for s in target.shields):
            target.shields = [s for s in target.shields if not s.expired]
        return absorbed

    def allocate_max_health_delta(self, unit: UnitInstance, before_max: float) -> float:
        """Allocate a live maximum change without creating a heal (161.69)."""
        stats = unit.derived_stats()
        after_max, health_floor = stats.max_health, stats.health_min
        values = (before_max, after_max, unit.current_hp, health_floor)
        if (self.by_uid.get(unit.uid) is not unit
                or unit.team not in (0, 1)
                or not any(actual is unit for actual in self.teams[unit.team])
                or any(type(value) not in (int, float) or not math.isfinite(value)
                       for value in values)
                or before_max <= 0 or after_max <= 0 or not 0 <= health_floor <= after_max):
            raise ValueError("maximum-health allocation requires an admitted finite body")
        before_hp = unit.current_hp
        growth = after_max - before_max
        if growth > 0 and before_hp > 0:
            unit.current_hp += growth
        unit.current_hp = min(after_max, max(health_floor if before_hp > 0 else 0.0, unit.current_hp))
        if not self._disposing_native_levels:
            self._notify_unit_health_changed(unit)
        return unit.current_hp - before_hp

    def heal(
        self, target: UnitInstance, amount: float, source_label: str = ""
    ) -> float:
        if not target.alive or amount <= 0:
            return 0.0
        # Grievous Wounds (Morellonomicon, Sunfire Cape) cuts every heal the
        # target receives, including omnivamp and its own ability's lifesteal.
        amount *= 1.0 - target.healing_reduction
        if amount <= 0:
            return 0.0
        max_health = target.derived_stats().max_health
        healed = min(amount, max_health - target.current_hp)
        target.current_hp += healed
        if healed > 0:
            if target.current_hp > 0 and self._pending_lethal_callbacks:
                self._pending_lethal_callbacks.pop(target.uid, None)
            self.log.add(
                self.t,
                self.tick_index,
                EventKind.HEAL,
                target,
                amount=round(healed, 3),
                hp=round(target.current_hp, 2),
                via=source_label,
            )
            self._notify_unit_health_changed(target)
            self._fire_ability_triggers(target, EffectTrigger.ON_HEALTH_CHANGED,
                                        amount=healed, health_delta=healed,
                                        source_label=source_label)
            self._fire_item_triggers(target, EffectTrigger.ON_HEALED, amount=healed)
            self.fae.healing(target, healed)
        return healed

    def execute(
        self, source: UnitInstance | None, target: UnitInstance, source_label: str = ""
    ) -> None:
        """Kill ``target`` outright: an execute ignores shields and durability."""
        if not target.alive:
            return
        fae_hp_lost = max(0.0, target.current_hp)
        self.log.add(
            self.t,
            self.tick_index,
            EventKind.DAMAGE,
            source,
            target,
            amount=round(target.current_hp, 3),
            pre_mitigation=round(target.current_hp, 3),
            absorbed=0.0,
            hp_lost=round(target.current_hp, 3),
            type=DamageType.TRUE.value,
            crit=False,
            via=source_label,
            hp=0.0,
        )
        self._kill(target, source)

        self.fae.damage(source, target, fae_hp_lost)

    def _notify_unit_health_changed(self, unit):
        self._fire_item_triggers(unit, EffectTrigger.ON_HEALTH_CHANGED)
        if not self._health_observers:
            return
        current = (unit, unit._combat_generation, unit.current_hp,
                   unit.derived_stats().max_health)
        previous = self._last_health_events.get(unit.uid)
        if previous is not None and previous[0] is unit and previous[1:] == current[1:]:
            return
        self._last_health_events[unit.uid] = current
        for observer in tuple(self._health_observers):
            observer(self, unit)

    def watch_team_health(
        self, source, threshold, callback, *, key, recipients=None, once=False
    ):
        """Observe settled team HP crossings once per provider/recipient (161.37)."""
        return self._reactions.watch_team_health(
            source, threshold, callback, key=key, recipients=recipients, once=once
        )

    @property
    def native_shields(self):
        if self._native_shield_bus is None:
            from engine.native_shields import NativeShieldBus

            self._native_shield_bus = NativeShieldBus(self)
        return self._native_shield_bus

    def apply_shield(
        self,
        target: UnitInstance,
        amount: float,
        duration: float | None = None,
        damage_type: str | None = None,
        source_label: str = "",
        *,
        on_end: Callable[[Shield, str], None] | None = None,
        linear_decay: bool = False,
        source: UnitInstance | None = None,
        native_spec=None,
        native_amount_resolver=None,
    ) -> Shield | None:
        observed = self._native_shield_bus is not None and bool(self._native_shield_bus.observers)
        if native_amount_resolver is not None and (native_spec is None or not callable(native_amount_resolver)):
            raise ValueError("native shield resolver requires explicit native spec")
        if native_spec is not None or (observed and target.alive and amount > 0):
            from engine.native_damage import amount_value
            from engine.native_shields import NATIVE_SHIELD_MINIMUM, NativeShieldSpec

            native_mode = native_spec is not None
            if native_mode and type(native_spec) is not NativeShieldSpec:
                raise ValueError("native shield spec must be typed")
            amount_value(amount)
            if (type(linear_decay) is not bool or (on_end is not None and not callable(on_end))
                    or (duration is not None and (type(duration) not in (int, float)
                                                 or not math.isfinite(duration) or duration < 0))):
                raise ValueError("native shield lifetime/policy is invalid")
            if not target.alive:
                return None
            with self.native_shields.application(
                    source, target, native_spec, 0 if native_mode else amount,
                    native_semantics=native_mode) as frame:
                frame.emit("PreCalculation")
                calculated = (native_amount_resolver() if native_amount_resolver is not None else amount)
                frame.amount = frame.calculated_amount = amount_value(calculated if native_mode else frame.amount)
                frame.emit("PreMultipliers")
                skip = native_mode and native_spec.skip_multipliers
                frame.outgoing_multiplier = (1.0 if skip or source is None
                                             else source.derived_stats().outgoing_shield_multiplier)
                frame.incoming_multiplier = (1.0 if skip else
                    target.derived_stats().incoming_shield_multiplier * (1 - max(
                        (status.shield_reduction_pct for status in target.status_effects), default=0)))
                frame.amount *= frame.outgoing_multiplier
                frame.amount *= frame.incoming_multiplier
                final = frame.emit("PreApply")
                if (not target.alive or final <= 0 or (native_mode and final < NATIVE_SHIELD_MINIMUM)):
                    frame.accepted = False
                    return None
                shield = self._install_shield(
                    target, final, duration, damage_type, source_label,
                    on_end=on_end, linear_decay=linear_decay, apply_legacy_reduction=False,
                    native_metadata=({"native_application_id": frame.application_id,
                                      "shield_source_tag": native_spec.source_tag,
                                      "source_item_instance_uid": native_spec.source_item_instance_uid}
                                     if native_mode else None))
                frame.accepted, frame.applied_shield = shield is not None, shield
                if shield is not None:
                    frame.emit("PostApply")
                return shield
        return self._install_shield(target, amount, duration, damage_type, source_label,
                                    on_end=on_end, linear_decay=linear_decay)

    def _install_shield(self, target, amount, duration, damage_type, source_label, *,
                        on_end=None, linear_decay=False, apply_legacy_reduction=True,
                        native_metadata=None):
        if not target.alive or amount <= 0:
            return None
        if apply_legacy_reduction:
            amount *= 1 - max(
                (s.shield_reduction_pct for s in target.status_effects), default=0
            )
        decay = (
            amount / duration
            if linear_decay and duration is not None and duration > 0
            else 0.0
        )
        shield = Shield(amount, duration, damage_type, source_label, decay)
        target.shields.append(shield)
        if on_end is not None:
            self._reactions.shields[id(shield)] = (target, shield, on_end)
        self.log.add(
            self.t,
            self.tick_index,
            EventKind.SHIELD,
            target,
            amount=round(amount, 3),
            duration=duration,
            via=source_label,
            **(native_metadata or {}),
        )
        self.fae.shielding(target, amount)
        return shield

    def cleanse_negative_effects(self, target: UnitInstance) -> None:
        """Remove negative status components and active incoming DoT (161.44)."""
        # Keep object identity for beneficial lifecycle callbacks and mixed
        # statuses. Only the negative components change, not the provider.
        for status in target.status_effects:
            status.stun = status.root = status.disarm = False
            status.healing_reduction = 0.0
            status.attack_speed_slow = 0.0
            status.shield_reduction_pct = 0.0
            status.sunder_pct = status.shred_pct = 0.0
            status.mana_gain_bonus = max(0.0, status.mana_gain_bonus)
            status.bonuses = StatBonuses(
                {
                    key: value
                    for key, value in status.bonuses.values.items()
                    if value >= 0
                }
            )
        self._reactions.sleeps.pop(target.uid, None)
        self._reactions.taunts.pop(target.uid, None)
        pending = self._reactions.pending_wakes
        keep = [state for state in pending if state.target is not target]
        pending.clear()
        pending.extend(keep)
        target._invalidate()
        self.burns.pop(target.uid, None)
        for key in tuple(self.stacking_burns):
            if key[0] == target.uid:
                self.stacking_burns.pop(key)
        for identity, stream in tuple(self.damage_over_time.items()):
            if stream.target_uid == target.uid:
                self.damage_over_time.pop(identity)

    def apply_sleep(
        self, source, target, duration, damage_threshold, on_wake, source_label=""
    ) -> StatusEffect | None:
        return self._reactions.apply_sleep(
            source, target, duration, damage_threshold, on_wake, source_label
        )

    def apply_taunt(
        self, target, source, duration, source_label=""
    ) -> StatusEffect | None:
        status = self._reactions.apply_taunt(target, source, duration, source_label)
        self._attack_sessions.invalidate_ineligible()
        return status

    def apply_status(self, target: UnitInstance, effect: StatusEffect, *, source=None,
                     effect_asset_tags=None, granted_tags=None, accepted_stun=None,
                     accepted_knockup=False, application_id=None, native_spec=None,
                     source_item_instance_uid=None, source_effects_allowed=True) -> None:
        explicit_metadata = (source is not None or effect_asset_tags is not None
            or granted_tags is not None or accepted_stun is not None or accepted_knockup is not False
            or application_id is not None or native_spec is not None
            or source_item_instance_uid is not None or source_effects_allowed is not True)
        bus = self.native_events if explicit_metadata else self._native_event_bus
        observation = None
        if bus is not None and (bus.observers or explicit_metadata):
            if explicit_metadata or self._native_event_actor_current(target):
                metadata = dict(status=effect, effect_asset_tags=effect_asset_tags,
                    granted_tags=granted_tags, accepted_stun=bool(effect.stun) if accepted_stun is None else accepted_stun,
                    accepted_knockup=accepted_knockup, application_id=application_id,
                    native_spec=native_spec, source_item_instance_uid=source_item_instance_uid,
                    source_effects_allowed=source_effects_allowed)
                bus.validate_status(source, target, **metadata)
                observation = metadata
        if not target.alive:
            return
        for port in getattr(self, "_native_artifact_ports", ()):
            if port._closed or target.uid not in port.bindings:
                continue
            if effect_asset_tags is None and granted_tags is None:
                if any(handle.unit is target and token in port._immunity_handles
                       and not handle.status.expired
                       and any(actual is handle.status for actual in target.status_effects)
                       for token, handle in port._handles.items()):
                    self._native_immunity_unobserved_statuses = getattr(
                        self, "_native_immunity_unobserved_statuses", 0) + 1
                continue
            if not port.can_apply_effect(target.uid, asset_tags=effect_asset_tags,
                                         granted_tags=granted_tags):
                return
        if target.is_cc_immune and (effect.stun or effect.root or effect.disarm):
            # Quicksilver and its kin. The status is dropped rather than
            # applied-and-ignored so that anything reading `is_stunned` sees
            # the truth, and so a CC-immune unit's log shows the miss.
            self.log.add(
                self.t,
                self.tick_index,
                EventKind.STATUS,
                target,
                source=effect.source,
                blocked_by="cc_immune",
            )
            return
        target.add_status(effect)
        if target.is_stunned or target.is_disarmed:
            self.close_attack_session(target)
        self._attack_sessions.invalidate_ineligible()
        self.log.add(
            self.t,
            self.tick_index,
            EventKind.STATUS,
            target,
            source=effect.source,
            duration=effect.remaining,
            stun=effect.stun,
            root=effect.root,
            disarm=effect.disarm,
        )
        if observation is not None:
            bus.emit_status(source, target, **observation)

    # -- summons, movement and luck ---------------------------------------

    def summon(
        self,
        champion,
        team: int,
        near: Hex,
        *,
        star_level: int = 1,
        health_scale: float = 1.0,
        items=(),
        item_grants=(),
        source_label: str = "summon",
        before_admit: Callable[[UnitInstance], None] | None = None,
        clone_level_source: UnitInstance | None = None,
        candidate_cells: Sequence[Hex] | None = None,
    ) -> UnitInstance | None:
        """Create a unit mid-combat on a free hex near ``near``.

        Returns ``None`` when the board is full, which is a normal outcome and
        not an error. Summons are flagged ``is_summon`` so the match never
        returns them to the champion pool -- a leak the smoke test would catch
        as a pool-conservation failure.
        """
        from engine.unit import UnitInstance

        if before_admit is not None and not callable(before_admit):
            raise ValueError("summon before_admit must be callable")
        if clone_level_source is not None and (
            self.by_uid.get(clone_level_source.uid) is not clone_level_source
            or clone_level_source.team != team or clone_level_source.champion is not champion
        ):
            raise ValueError("summon clone needs its original allied champion")
        if clone_level_source is not None and self.native_levels is not None and champion.native_level_profile is not None:
            self.native_levels._state(clone_level_source)
        if candidate_cells is None:
            spot = self._free_hex_near(near)
        else:
            occupied = self.occupied
            spot = min((cell for cell in candidate_cells if cell in self.board and cell not in occupied),
                       key=lambda cell: distance(near, cell), default=None)
        if spot is None:
            return None

        unit = UnitInstance(
            champion, star_level, items=items, item_grants=item_grants, registry=None
        )
        unit.team = team
        unit.position = spot
        unit.is_summon = True
        unit.set_trait_bonuses(self.trait_states[team].bonuses_for(unit))
        if self.data.native_artifacts is not None:
            unit.native_artifact_defaults = self.data.native_artifacts.constructor_defaults
        unit.reset_for_combat()
        unit._item_health_base = unit.derived_stats().max_health
        if health_scale != 1.0:
            unit.current_hp *= health_scale

        if before_admit is not None:
            before_admit(unit)

        self.teams[team].append(unit)
        self.units.append(unit)
        self._uid_ordered = None
        self.by_uid[unit.uid] = unit
        self._prepared_unit_generations[unit.uid] = (unit, unit._combat_generation)
        if self.native_levels is not None:
            self.native_levels.attach(unit, clone_source=clone_level_source)
            if clone_level_source is not None:
                stats = unit.derived_stats()
                unit._item_health_base = stats.max_health
                unit.current_hp = stats.max_health * health_scale
                unit.current_mana = stats.starting_mana
        self._move_timers[unit.uid] = 0.0
        self.log.register(unit)
        self.rival.register_unit(unit)
        self.wisp_effects.register_unit(unit)
        self.resistance_effects.register_unit(unit)
        self.resistance_effects.refresh()
        self.log.add(self.t, self.tick_index, EventKind.SUMMON, unit, via=source_label)
        return unit

    def _free_hex_near(self, center: Hex) -> Hex | None:
        """Nearest unoccupied board hex to ``center``, or ``None`` if full."""
        taken = self.occupied
        for radius in range(0, 4):
            for hex_ in sorted(
                spread(center, radius), key=lambda h: (distance(center, h), h.q, h.r)
            ):
                if hex_ in self.board and hex_ not in taken:
                    return hex_
        # Dense summon boards can still have vacancies beyond the local rings.
        return min((cell for cell in self.board if cell not in taken),
                   key=lambda cell: (distance(center, cell), cell.q, cell.r), default=None)

    def reposition(self, unit: UnitInstance, toward: Hex, max_hexes: int = 1) -> bool:
        """Move a unit up to ``max_hexes`` toward a hex, ignoring movement speed.

        Dashes and blinks (Pyke, Talon, Fizz, Gwen, Riven) are instantaneous
        repositions rather than movement, so they bypass the move timer. A
        rooted unit cannot be repositioned.
        """
        if unit.is_rooted or unit.position is None:
            return False
        taken = self.occupied
        best = None
        for hex_ in spread(unit.position, max_hexes):
            if hex_ not in self.board or (hex_ in taken and hex_ != unit.position):
                continue
            if best is None or distance(hex_, toward) < distance(best, toward):
                best = hex_
        if best is None or best == unit.position:
            return False
        self.close_attack_session(unit)
        unit.position = best
        self._attack_sessions.invalidate_ineligible()
        self.log.add(
            self.t, self.tick_index, EventKind.MOVE, unit, to=str(best), via="dash"
        )
        return True

    def lucky_roll(self, chance: float, lucky: bool) -> bool:
        """A probability check that rolls twice and keeps the better if ``lucky``.

        Fateweaver grants Lucky to its members and several abilities (Caitlyn's
        Headshot, Twisted Fate's card) call for it explicitly. Routing every
        such check through one method is what makes the trait expressible at
        all -- otherwise "check twice" would have to be duplicated per ability.
        """
        first = self.rng.random() < chance
        if not lucky:
            return first
        return first or (self.rng.random() < chance)

    def lucky_value(self, low: float, high: float, lucky: bool) -> float:
        """A uniform draw, taking the better of two when ``lucky``."""
        first = self.rng.uniform(low, high)
        if not lucky:
            return first
        return max(first, self.rng.uniform(low, high))

    def has_trait(self, unit: UnitInstance, trait_id: str) -> bool:
        return self.trait_states[unit.team].tier_of(trait_id) > 0

    def apply_burn(
        self,
        source: UnitInstance | None,
        target: UnitInstance,
        pct_max_hp_per_second: float,
        duration: float,
        *,
        ticks_per_second: float = 1.0,
        source_label: str = "",
        stacks: bool = False,
        damage_source_tag: str | None = None,
        allow_omnivamp: bool | None = None,
        reset_tick_on_refresh: bool | None = None,
    ) -> None:
        """Apply or refresh a max-health burn (doc 99 entry 34.2).

        ``stacks`` puts it in its own slot, keyed by ``source_label``, where it
        runs alongside whatever burn the target already has (Inferno).

        Burns do not stack: a second application replaces the first only if it
        is at least as strong, so a Sunfire carrier does not overwrite a
        Morellonomicon's larger burn with its own.
        """
        rules = getattr(self.data, "combat_rules", None)
        policy = getattr(rules, "shared_burn", None) if not stacks else None
        if damage_source_tag is None and policy is not None:
            damage_source_tag = policy.source_tag
        if allow_omnivamp is None:
            allow_omnivamp = policy.allow_omnivamp if policy is not None else True
        if reset_tick_on_refresh is None:
            reset_tick_on_refresh = policy.reset_tick_on_refresh if policy is not None else True
        if type(allow_omnivamp) is not bool or type(reset_tick_on_refresh) is not bool:
            raise ValueError("burn packet policy must be boolean")
        if damage_source_tag is not None and (not isinstance(damage_source_tag, str) or not damage_source_tag):
            raise ValueError("burn source tag must be a nonempty string")
        if not target.alive or pct_max_hp_per_second <= 0 or duration <= 0:
            return
        interval = 1.0 / ticks_per_second if ticks_per_second > 0 else 1.0
        per_tick = pct_max_hp_per_second * interval
        store: dict = self.stacking_burns if stacks else self.burns
        key = (target.uid, source_label) if stacks else target.uid
        existing = store.get(key)
        if existing is not None and existing.pct_max_hp_per_tick > per_tick:
            return
        store[key] = Burn(
            source_uid=source.uid if source else None,
            target_uid=target.uid,
            remaining=duration,
            pct_max_hp_per_tick=per_tick,
            tick_interval=interval,
            until_next_tick=(existing.until_next_tick if existing is not None and not reset_tick_on_refresh else interval),
            source_label=source_label,
            damage_source_tag=damage_source_tag,
            allow_omnivamp=allow_omnivamp,
        )

    def apply_grievous_wounds(
        self,
        target: UnitInstance,
        fraction: float,
        duration: float,
        source_label: str = "",
    ) -> None:
        """Reduce every heal ``target`` receives, for a duration."""
        if fraction <= 0 or duration <= 0:
            return
        self.apply_status(
            target,
            StatusEffect(
                source_label or "grievous_wounds",
                remaining=duration,
                healing_reduction=fraction,
            ),
        )

    def apply_bleed(
        self,
        source: UnitInstance | None,
        target: UnitInstance,
        total: float,
        duration: float,
        source_label: str = "bleed",
    ) -> None:
        """True damage totalling ``total``, spread over ``duration`` seconds in
        one-second ticks. Every bleed is its own stack (doc 99 entry 161.16)."""
        if not target.alive or total <= 0 or duration <= 0:
            return
        ticks = max(1, round(duration))
        self._bleed_seq += 1
        self.stacking_burns[(target.uid, f"{source_label}#{self._bleed_seq}")] = Burn(
            source_uid=source.uid if source else None,
            target_uid=target.uid,
            # Half a tick of slack, so float drift cannot drop the last tick.
            remaining=ticks + 0.5,
            pct_max_hp_per_tick=0.0,
            tick_interval=1.0,
            until_next_tick=1.0,
            source_label=source_label,
            flat_per_tick=total / ticks,
        )

    def apply_damage_over_time(
        self,
        source: UnitInstance | None,
        target: UnitInstance,
        total: float,
        duration: float,
        damage_type: DamageType,
        *,
        source_label: str = "",
        tick_interval: float = 1.0,
    ) -> None:
        """Stack a flat spell total, with one Precision roll per application.

        The one-second default is an engine cadence, not sourced champion
        timing (doc 99 entry 161.22). The final shorter interval is prorated.
        Applied damage survives caster death; target death removes it.
        """
        if not target.alive or total <= 0 or duration <= 0 or tick_interval <= 0:
            return
        is_crit = False
        if source is not None and source.has_precision:
            stats = source.derived_stats()
            if stats.crit_chance > 0 and self.rng.random() < stats.crit_chance:
                is_crit = True
                total *= stats.crit_damage
        self._damage_over_time_seq += 1
        identity = self._damage_over_time_seq
        self.damage_over_time[identity] = DamageOverTime(
            source.uid if source is not None else None,
            target.uid,
            self.t,
            duration,
            total,
            damage_type,
            tick_interval,
            source_label,
            is_crit,
        )
        heapq.heappush(
            self._damage_over_time_due,
            (self.t + min(tick_interval, duration), identity),
        )

    def has_damage_over_time(self, target: UnitInstance, source_label: str) -> bool:
        """Whether this target has a pending, unexpired application of a label.

        Labels deliberately span caster copies. Eligibility does not wait for
        an overdue final pulse to be processed after the application expires.
        """
        return target.alive and any(
            stream.target_uid == target.uid
            and stream.source_label == source_label
            and stream.started + stream.duration > self.t + 1e-9
            for stream in self.damage_over_time.values()
        )

    def _advance_damage_over_time(self) -> None:
        """Resolve due pulses by deadline, then application order.

        Catch-up retains the real step-end ``self.t`` for damage, logging and
        reactive effects; it never rewinds already-advanced status timers.
        New streams therefore start now and receive no retroactive pulses.
        Coarse/fine equality describes stable-state totals, not arbitrary
        reactive combat outcomes (doc 99 entry 161.22).
        """
        if not self.damage_over_time:
            self._damage_over_time_due.clear()
            return
        while (
            self._damage_over_time_due
            and self._damage_over_time_due[0][0] <= self.t + 1e-9
        ):
            _, identity = heapq.heappop(self._damage_over_time_due)
            stream = self.damage_over_time.get(identity)
            if stream is None:
                continue
            target = self.by_uid.get(stream.target_uid)
            if target is None or not target.alive:
                self.damage_over_time.pop(identity, None)
                continue
            elapsed = min(stream.duration, stream.paid_elapsed + stream.tick_interval)
            if stream.duration - elapsed <= 1e-9:
                elapsed = stream.duration
            amount = stream.total * (elapsed - stream.paid_elapsed) / stream.duration
            stream.paid_elapsed = elapsed
            # Update the queue before dispatch: damage can remove applications
            # or append new ones through ordinary item/trait/death hooks.
            if elapsed >= stream.duration:
                self.damage_over_time.pop(identity, None)
            else:
                due = stream.started + min(
                    elapsed + stream.tick_interval, stream.duration
                )
                heapq.heappush(self._damage_over_time_due, (due, identity))
            self.deal_damage(
                self.by_uid.get(stream.source_uid)
                if stream.source_uid is not None
                else None,
                target,
                amount,
                stream.damage_type,
                is_crit=stream.is_crit,
                source_label=stream.source_label,
                trigger_effects=True,
                can_crit=False,
            )

    def _advance_burns(self, dt: float) -> None:
        """Tick every active burn, dealing true damage on its own cadence."""
        for key in sorted(self.stacking_burns):
            self._advance_one_burn(self.stacking_burns, key, dt)
        for uid in sorted(self.burns):
            self._advance_one_burn(self.burns, uid, dt)

    def _advance_one_burn(self, store: dict, key, dt: float) -> None:
        # A tick can kill, and a kill runs hooks that may clear burns, so the
        # key is looked up rather than trusted.
        burn = store.get(key)
        if burn is None:
            return
        target = self.by_uid.get(burn.target_uid)
        if target is None or not target.alive:
            del store[key]
            return
        # Only time inside the remaining lifetime can produce scheduled ticks.
        # A large step used to emit extra burn/bleed ticks after expiration.
        active_dt = min(dt, max(0.0, burn.remaining))
        burn.remaining -= active_dt
        burn.until_next_tick -= active_dt
        while burn.until_next_tick <= 1e-9 and target.alive and store.get(key) is burn:
            burn.until_next_tick += burn.tick_interval
            damage = (
                target.derived_stats().max_health * burn.pct_max_hp_per_tick
                + burn.flat_per_tick
            )
            self.deal_damage(
                self.by_uid.get(burn.source_uid) if burn.source_uid else None,
                target,
                damage,
                DamageType.TRUE,
                source_label=burn.source_label or "burn",
                trigger_effects=False,
                can_crit=False,
                damage_source_tag=burn.damage_source_tag,
                allow_omnivamp=burn.allow_omnivamp,
            )
        if burn.remaining <= 1e-9 and store.get(key) is burn:
            store.pop(key, None)

    def schedule_effect(self, delay: float, callback: Callable[[], None]) -> None:
        """Queue relative finite-delay work; due callbacks run at step time (161.29)."""
        if not math.isfinite(delay):
            raise ValueError("delayed effect requires a finite delay")
        self._delayed_effect_seq += 1
        heapq.heappush(
            self._delayed_effects,
            (self.t + max(0.0, delay), self._delayed_effect_seq, callback),
        )

    def _advance_delayed_effects(self) -> None:
        while self._delayed_effects and self._delayed_effects[0][0] <= self.t:
            _, _, callback = heapq.heappop(self._delayed_effects)
            callback()

    def apply_slow(
        self,
        target: UnitInstance,
        fraction: float,
        duration: float,
        source_label: str = "",
    ) -> None:
        """Append an independent stat Slow; hard-CC immunity does not block it (161.29)."""
        if fraction <= 0 or duration <= 0:
            return
        self.apply_status(
            target,
            StatusEffect(source_label or "slow", duration, attack_speed_slow=fraction),
        )

    def apply_stun(
        self, target: UnitInstance, duration: float, source_label: str = "", **provenance
    ) -> None:
        self.apply_status(
            target, StatusEffect(source_label or "stun", duration, stun=True), **provenance
        )

    # -- deaths and endings -----------------------------------------------

    def death_identity(self, unit) -> DeathIdentity | None:
        receipt = self._death_witnesses.get(unit.uid)
        if (type(receipt) is DeathIdentity and receipt.sim is self
                and receipt.unit is unit and self.by_uid.get(unit.uid) is unit
                and unit.team in (0, 1)
                and any(actual is unit for actual in self.teams[unit.team])
                and any(actual is unit for actual in self.units)
                and receipt.generation == unit._combat_generation
                and receipt.serial == self._death_serials.get(unit.uid, 0)
                and not unit.alive and unit.current_hp == 0):
            return receipt
        return None

    def _kill(self, unit: UnitInstance, killer: UnitInstance | None, *, application_id=None,
              native_spec=None, source_effects_allowed=True) -> None:
        if not unit.alive:
            return
        explicit_metadata = (application_id is not None or native_spec is not None
                             or source_effects_allowed is not True)
        native_bus = self.native_events if explicit_metadata else self._native_event_bus
        native_death = None
        if native_bus is not None and (native_bus.observers or explicit_metadata):
            native_bus.validate_death_metadata(application_id=application_id,
                source_effects_allowed=source_effects_allowed)
            if explicit_metadata:
                native_bus.identity(unit)
                if killer is not None:
                    native_bus.identity(killer)
            if self._native_event_actor_current(unit):
                known_killer = killer if killer is not None and self._native_event_actor_current(killer) else None
                native_death = (known_killer, None if known_killer is None else known_killer._combat_generation,
                    None if known_killer is None else self._death_serials.get(known_killer.uid, 0))
        self.close_attack_session(unit)
        # Capture before any old death callbacks can change taunts/targets.
        # Immutable event-local facts are passed in a fresh context per hook.
        enemy_death_listeners = []
        for listener in sorted(self.living(1 - unit.team), key=lambda u: u.uid):
            ability = listener.champion.ability
            if (listener.current_hp <= 0 or self.by_uid.get(listener.uid) is not listener
                    or ability is None or not effects.hooks_for(ability.effect_id, EffectTrigger.ON_ENEMY_DEATH)):
                continue
            taunted = self._reactions.taunt_target(listener)
            watched_uid = taunted.uid if taunted is not None else listener.target_uid
            enemy_death_listeners.append((listener, watched_uid == unit.uid))
        enemy_death_listeners = tuple(enemy_death_listeners)
        on_kill = self._pending_lethal_callbacks.pop(unit.uid, None)
        # Positive-HP executes did not settle the pending damage transition.
        if unit.current_hp > 0:
            on_kill = None
        unit.alive = False
        self._death_serials[unit.uid] = self._death_serials.get(unit.uid, 0) + 1
        unit.current_hp = 0.0
        self._death_witnesses[unit.uid] = DeathIdentity(
            self, unit, unit._combat_generation, self._death_serials[unit.uid], unit.position)
        native_receipt = self._death_witnesses[unit.uid]
        self._attack_sessions.invalidate_ineligible()
        from engine.native_teemo_integration import on_death as teemo_on_death

        teemo_on_death(self, unit)
        from engine.set18_child_integration import early_native_death

        native_death_fired = early_native_death(self, unit)
        self._notify_unit_health_changed(unit)
        for observer in tuple(self._death_observers):
            observer(self, unit)
        self.sprykin.unit_died(unit)
        self.wisp_ownership.record_death(unit)
        self.item_economy.holder_died(unit, self.t)
        self.resistance_effects.refresh()
        unit.current_hp = 0.0
        unit.shields.clear()
        contributors = self._contributors.pop(unit.uid, set())
        if (
            killer is not None
            and killer.team != unit.team
            and self.by_uid.get(killer.uid) is killer
        ):
            contributors.add(killer.uid)
        if not unit.is_summon:
            for uid in contributors:
                self._takedowns[uid] = self._takedowns.get(uid, 0) + 1
        ability_takedown_listeners = tuple(
            (self.by_uid[uid], self.by_uid[uid]._combat_generation)
            for uid in sorted(contributors)
            if uid in self.by_uid and self.by_uid[uid].team != unit.team
        )
        self.rival.died(unit, contributors)
        self.wisp_effects.died(unit, killer)
        self.combat_augments.died(unit, killer)
        if self.damage_over_time:
            for identity, stream in list(self.damage_over_time.items()):
                if stream.target_uid == unit.uid:
                    self.damage_over_time.pop(identity, None)
        self.log.add(
            self.t,
            self.tick_index,
            EventKind.DEATH,
            unit,
            killer,
            killed_by=self.log.name_of(killer.uid if killer else None),
        )
        if (native_death is not None and self._native_event_actor_current(unit)
                and native_bus._death_current(unit, native_receipt.serial, native_receipt)):
            known_killer = native_death[0]
            if known_killer is not None and not self._native_event_actor_current(known_killer):
                known_killer = None
            native_bus.emit_death(known_killer, unit, death_serial=native_receipt.serial,
                application_id=application_id, native_spec=native_spec,
                source_effects_allowed=source_effects_allowed)
        self._fire_item_triggers(unit, EffectTrigger.ON_DEATH)
        for ally in self.living(unit.team):
            if any(effects.hooks_for(item.effect_id, EffectTrigger.ON_ALLY_DEATH) for item in ally.items):
                self._fire_item_triggers(ally, EffectTrigger.ON_ALLY_DEATH, target=unit)
        if not native_death_fired:
            self._fire_ability_triggers(unit, EffectTrigger.ON_DEATH)
        # Legacy item/trait hooks remain killer-only (161.14). The independent
        # postcombat contribution ledger includes assists (161.36).
        if killer is not None and killer.alive:
            self._fire_item_triggers(killer, EffectTrigger.ON_TAKEDOWN, target=unit)
            self._fire_unit_trait_triggers(
                killer, EffectTrigger.ON_TAKEDOWN, target=unit
            )
        if native_death is not None:
            known_killer, generation, death_serial = native_death
            if (known_killer is not None and known_killer.team != unit.team
                    and self._native_event_actor_current(known_killer)
                    and known_killer._combat_generation == generation
                    and self._death_serials.get(known_killer.uid, 0) == death_serial
                    and self._native_event_actor_current(unit)
                    and native_bus._death_current(unit, native_receipt.serial, native_receipt)):
                # This observation is finishing-killer only. The whole-fight
                # legacy contributor set below is not native ten-second history.
                native_bus.emit_takedown(known_killer, unit, death_serial=native_receipt.serial,
                    killer=known_killer, application_id=application_id, native_spec=native_spec,
                    source_effects_allowed=source_effects_allowed)
        # Ability kill/assist consumers use the existing admitted-HP-loss
        # ledger, with fight/object/generation guards. Legacy item and trait
        # killer-only semantics above remain independent (161.66).
        for listener, generation in ability_takedown_listeners:
            if (
                listener.alive and listener.current_hp > 0
                and listener.team != unit.team
                and self.by_uid.get(listener.uid) is listener
                and listener._combat_generation == generation
            ):
                self._fire_ability_triggers(
                    listener, EffectTrigger.ON_TAKEDOWN, target=unit
                )
        # Independent of killer credit; the alive guard above settles each
        # victim once, including nested death hooks and summoned enemies.
        self._fire_trait_triggers(
            1 - unit.team, EffectTrigger.ON_ENEMY_DEATH, target=unit
        )
        for listener, target_match in enemy_death_listeners:
            if listener.alive and listener.current_hp > 0 and self.by_uid.get(listener.uid) is listener:
                self._fire_ability_triggers(listener, EffectTrigger.ON_ENEMY_DEATH,
                                            target=unit, enemy_death_target_match=target_match)
        # Anything still chasing the dead unit re-picks next tick.
        for other in self.units:
            if other.target_uid == unit.uid:
                self.clear_current_attack_target(other)
        # Detachment above makes reentrant deaths safe. This runs after death
        # and takedown hooks, but before deferred shield/Sleep reactions (161.34).
        if on_kill is not None:
            on_kill()

    def _apply_overtime_buffs(self) -> None:
        """Grant the overtime acceleration once, to everything still standing."""
        from engine.stats import StatBonuses

        speed = self.config.overtime_attack_speed_pct
        amp = self.config.overtime_damage_amp
        cut = self.config.overtime_healing_reduction
        if not (speed or amp or cut):
            return
        for unit in sorted(self.units, key=lambda u: u.uid):
            if not unit.alive or not _once(unit, "overtime"):
                continue
            unit.add_status(
                StatusEffect(
                    "overtime",
                    remaining=None,
                    bonuses=StatBonuses({"attack_speed_pct": speed, "damage_amp": amp}),
                    healing_reduction=cut,
                )
            )

    def _apply_sudden_death(self, dt: float) -> None:
        """Overtime: amplify output rather than burn through mitigation.

        Real TFT's overtime is an *acceleration* -- attack speed and ability
        damage are amplified and healing is cut, with damage still resolving
        through resists and shields. The previous implementation was a
        percentage-of-max-health burn applied straight to ``current_hp``,
        bypassing armour, MR, ``durability``, shields and healing entirely.
        About a quarter of all fights were still live at 30s, so for the
        deciding seconds of those the entire defensive half of the game was
        worth nothing (doc 99 entry 36.8).

        The burn is kept as a *floor* so termination stays unconditional: two
        boards that cannot damage each other at all still resolve.
        """
        self._apply_overtime_buffs()

        elapsed = self.t - self.config.sudden_death_start_seconds

        fraction = self.config.sudden_death_damage_pct_per_second * elapsed * dt
        if fraction <= 0:
            return
        if not self._sudden_death_logged:
            self._sudden_death_logged = True
            self.log.add(
                self.t,
                self.tick_index,
                EventKind.SUDDEN_DEATH,
                reason="ramp_started",
                pct_per_second=self.config.sudden_death_damage_pct_per_second,
            )
        for unit in sorted(self.units, key=lambda u: u.uid):
            if not unit.alive:
                continue
            burn = unit.derived_stats().max_health * fraction
            unit.current_hp -= burn
            if unit.current_hp <= 0:
                self.log.add(
                    self.t,
                    self.tick_index,
                    EventKind.SUDDEN_DEATH,
                    unit,
                    reason="burned_down",
                    burn=burn,
                )
                self._kill(unit, None)

    def _finish(self, timed_out: bool) -> CombatResult:
        alive0, alive1 = self.living(0), self.living(1)
        if alive0 and not alive1:
            winner = 0
        elif alive1 and not alive0:
            winner = 1
        elif not alive0 and not alive1:
            winner = None
        else:
            # Both sides still standing at the cap: more survivors wins, then
            # more remaining health; a dead tie is a draw.
            key0 = (len(alive0), sum(u.current_hp for u in alive0))
            key1 = (len(alive1), sum(u.current_hp for u in alive1))
            winner = None if key0 == key1 else (0 if key0 > key1 else 1)
        winner = self.combat_augments.winner(winner)

        survivors = tuple(alive0 + alive1)
        self.log.add(
            self.t,
            self.tick_index,
            EventKind.COMBAT_END,
            winner=winner,
            timed_out=timed_out,
            survivors=[self.log.name_of(u.uid) for u in survivors],
        )
        result = CombatResult(
            winner=winner,
            survivors=survivors,
            duration=round(self.t, 4),
            ticks=self.tick_index,
            log=self.log,
            timed_out=timed_out,
            player_health_earned=(
                self.player_health_earned[0],
                self.player_health_earned[1],
            ),
            participants=self._participants,
            takedowns=tuple(sorted(self._takedowns.items())),
            settlement_token=self._settlement_token,
            item_economy_facts=self.item_economy.finish(winner),
            rival_takedown_facts=self.rival.facts,
            rival_diagnostics=self.rival.diagnostics,
            rival_victim_identities=self.rival.victim_identities,
            wisp_reward_facts=self.wisp_rewards.finish(),
            wisp_effect_facts=self.wisp_effects.finish(),
            wisp_effect_diagnostics=tuple(self.wisp_effects.diagnostics),
            wisp_effect_bodies=tuple(self.wisp_effects.bodies),
            wisp_ownership_facts=self.wisp_ownership.finish(),
            wisp_ownership_deaths=tuple(self.wisp_ownership.deaths),
            fae_facts=self.fae.finish(),
            augment_gold=tuple(self.combat_augments.gold),
            coven_death_counts=tuple(self._coven_death_counts) if self._coven_death_counts is not None else None,
        )
        from engine.native_ornn_match import capture_result

        self._native_artifact_result_witness = result
        try:
            capture_result(self, result)
            artifacts = getattr(self, "_native_artifact_coordinator", None)
            if artifacts is not None:
                artifacts.capture_result(self, result)
        finally:
            self._native_artifact_result_witness = None
        self._dispose_native_levels()
        return result

    # -- effect triggers --------------------------------------------------

    def _fire_item_triggers(
        self,
        unit: UnitInstance,
        trigger: EffectTrigger,
        target: UnitInstance | None = None,
        amount: float = 0.0,
        is_crit: bool = False,
        *,
        damage_type: DamageType | None = None,
        source_label: str = "",
        can_crit: bool = True,
        is_attack: bool = False,
        trigger_effects: bool = True,
        damage_blocked: float = 0.0,
        damage_source_tag: str = "",
        damage_specifier_tags: frozenset[str] = frozenset(),
        lifetime_guard: Callable[[], bool] | None = None,
    ) -> list[float]:
        """Run any equipped item's effect wired to ``trigger``.

        Returns whatever the implementations returned, discarding ``None``.
        Only :data:`EffectTrigger.DAMAGE_MODIFIER` uses the return value; every
        other trigger's implementations return ``None`` and the list is empty.
        """
        out: list[float] = []
        for item_index, item in enumerate(unit.items):
            if item.effect_id is None:
                continue
            if item.native_artifact is not None and any(
                    port.owns_item(unit, item_index)
                    for port in getattr(self, "_native_artifact_ports", ())):
                continue
            hooks = effects.hooks_for(item.effect_id, trigger)
            if not hooks:
                # Ask the registry anyway, so a genuinely unimplemented item
                # still warns exactly once instead of being skipped in silence.
                effects.resolve(item.effect_id)
                continue
            for fn in hooks:
                if lifetime_guard is not None and not lifetime_guard():
                    return out
                result = fn(
                    EffectContext(
                        sim=self,
                        source=unit,
                        target=target,
                        params=item.effect_values,
                        star_level=unit.combat_level,
                        amount=amount,
                        is_crit=is_crit,
                        item_index=item_index,
                        damage_type=damage_type,
                        source_label=source_label,
                        can_crit=can_crit,
                        is_attack=is_attack,
                        trigger_effects=trigger_effects,
                        damage_blocked=damage_blocked,
                        damage_source_tag=damage_source_tag,
                        damage_specifier_tags=damage_specifier_tags,
                    )
                )
                if isinstance(result, (int, float)) and not isinstance(result, bool):
                    out.append(float(result))
        return out

    def _fire_trait_triggers(
        self,
        team: int,
        trigger: EffectTrigger,
        unit: UnitInstance | None = None,
        target: UnitInstance | None = None,
        amount: float = 0.0,
        is_crit: bool = False,
        carried_only: bool = True,
        lifetime_guard: Callable[[], bool] | None = None,
    ) -> list[float]:
        """Run every active trait's hook for ``trigger`` on one team.

        When ``unit`` is given (the per-unit triggers), only traits that unit
        actually carries are considered -- Sniper's distance amp belongs to the
        Sniper doing the shooting, not to the whole board.
        """
        out: list[float] = []
        state = self.trait_states[team]
        living = self.living(team)
        carried = unit_traits(unit) if unit is not None and carried_only else None

        for trait_id, breakpoint_ in sorted(state.active.items()):
            if carried is not None and trait_id not in carried:
                continue
            hooks = trait_effects.trait_hooks_for(trait_id, trigger)
            if not hooks:
                if not trait_effects.is_trait_implemented(trait_id):
                    from engine.trait_capabilities import (
                        OWNED_SYSTEM_MODES,
                        trait_capability,
                    )

                    mode = trait_capability(self.data, trait_id).mode
                    if mode != "data_passive" and mode not in OWNED_SYSTEM_MODES:
                        trait_effects.note_missing_trait(trait_id)
                continue
            members = [u for u in living if trait_id in unit_traits(u)]
            ctx = trait_effects.TraitContext(
                sim=self,
                team=team,
                trait_id=trait_id,
                tier=breakpoint_.count,
                params=breakpoint_.params,
                members=members,
                allies=living,
                unit=unit,
                target=target,
                amount=amount,
                is_crit=is_crit,
            )
            for fn in hooks:
                if lifetime_guard is not None and not lifetime_guard():
                    return out
                result = fn(ctx)
                if isinstance(result, (int, float)) and not isinstance(result, bool):
                    out.append(float(result))
        return out

    def _fire_unit_trait_triggers(
        self,
        unit: UnitInstance,
        trigger: EffectTrigger,
        target: UnitInstance | None = None,
        amount: float = 0.0,
        is_crit: bool = False,
        *, lifetime_guard: Callable[[], bool] | None = None,
    ) -> None:
        """Run the team's trait hooks for one unit's attack, hit or takedown.

        Every active trait on the unit's team is asked, not only the traits
        the unit carries: Solar's "your champions deal bonus magic damage"
        reaches non-Solars, so a member-only hook checks membership itself
        (doc 99 entry 161.16). Cached per fight, since active traits are fixed.
        """
        key = (unit.team, trigger)
        hooked = self._unit_trigger_traits.get(key)
        if hooked is None:
            active = self.trait_states[unit.team].active
            hooked = [
                t for t in sorted(active) if trait_effects.trait_hooks_for(t, trigger)
            ]
            self._unit_trigger_traits[key] = hooked
        if hooked:
            self._fire_trait_triggers(
                unit.team,
                trigger,
                unit=unit,
                target=target,
                amount=amount,
                is_crit=is_crit,
                carried_only=False,
                lifetime_guard=lifetime_guard,
            )

    def _damage_multiplier_from_items(
        self, source: UnitInstance, target: UnitInstance, *, damage_source_tag: str = "",
    ) -> float:
        """Product of the attacker's conditional damage amps against ``target``."""
        multiplier = 1.0
        for value in self._fire_item_triggers(
            source, EffectTrigger.DAMAGE_MODIFIER, target=target, damage_source_tag=damage_source_tag,
        ):
            multiplier *= value
        for value in self._fire_trait_triggers(
            source.team, EffectTrigger.DAMAGE_MODIFIER, unit=source, target=target
        ):
            multiplier *= value
        return multiplier

    def _fire_trigger_all(self, trigger: EffectTrigger) -> None:
        for unit in sorted(self.units, key=lambda u: u.uid):
            if unit.alive:
                self._fire_item_triggers(unit, trigger)


# --- placement helper ----------------------------------------------------


def place_team(
    units: Sequence[UnitInstance],
    slots: Sequence[tuple[int, int]],
    team: int,
    board: Board | None = None,
) -> list[UnitInstance]:
    """Position ``units`` on ``team``'s half-board at ``(row, col)`` slots.

    Row 0 is the front line. Returns the units for convenient chaining.
    """
    board = board or Board()
    if len(units) != len(slots):
        raise ValueError(f"got {len(units)} units but {len(slots)} slots")
    for unit, (row, col) in zip(units, slots, strict=True):
        unit.team = team
        unit.position = board.to_combat(team, row, col)
    return list(units)

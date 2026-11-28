"""Source-authored supplied combat Wisps, owned facts and actual-result settlement."""

from __future__ import annotations

import math
from dataclasses import dataclass, fields, replace
from types import MappingProxyType

from engine.wisp_commerce import (
    PRISMATIC_PARENTS,
    PRISMATIC_STANDALONE,
    UPGRADED_PARENTS,
    native_shop_rules,
    paid_history_supported,
)
from engine.wisp_rewards import PendingWispEffect, WispCohortMember
from engine.wisps import _require, _round

_RULES = {
    "yordle_spirit": ("DodgeChance", "Duration"),
    "backrow_star": ("ASDuration", "ASMultiplier"),
    "barrier": ("Duration", "Shield"),
    "supercritical": ("CritDamage",),
    "lightning_strike": ("HPPercentDamage",),
    "tremors": ("StunDuration", "StunInterval"),
    "mana_rich_soil": ("MaxManaMultiplier",),
    "lightning_storm": ("Frequency", "HPPercentDamage"),
    "ironwood": ("DamageReduction",),
    "solitudes_cloak": ("DamageAmp", "MaxHPBuff"),
    "stand_alone": ("DamageAmp", "Health"),
    "petrify_shields": ("Duration", "ShieldMultiplier", "ChillAmount"),
    "iron_core": ("MaxHealthPerFrontRowUnit",),
    "downpour": ("ManaRegen",),
    "killing_frenzy": ("ExecuteThreshold", "OnKillAtkSpdAmount"),
    "revenge": ("DamageAmp",),
    "killers_regret": ("NumUnits", "StunDuration"),
    "cutpurse": ("Timer", "PercentChance", "GoldDrop"),
    "combust": ("maxHealthExplosionDamage",),
    "treetop_archers": ("VolleyFrequencyInSeconds", "PhysicalDamagePerVolley"),
    "blaze": ("Duration", "BurnPerSecond"),
    "clone_companion": (),
    "counterspell": ("ManaIncrease",),
    "giants_aura": ("DamageAmp", "Health"),
    "hireling": ("ItemCount", "NumUnits", "StarLevel", "UnitTier"),
    "hugify": ("Health", "NumUnits"),
    "hummingbird": ("AttackSpeed", "NumUnits"),
    "late_bloomer": ("NumUnits", "StarLevel", "UnitTier"),
    "phantom_armor": ("NumUnits", "Removers"),
    "tattered_armor": ("Duration", "Reduction"),
    "truce": ("OpponentGold", "OwnerGold"),
    "ultra_ascension": ("DamageAmp", "Delay"),
}


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except (OverflowError, ValueError):
        return False


def _number(value, name, *, integral=False):
    _require(
        _finite(value) and value > 0 and (not integral or value == int(value)),
        f"invalid combat Wisp {name}",
    )
    return int(value) if integral else float(value)


@dataclass(frozen=True)
class WispEffectCapability:
    definition_id: str
    effect_id: str
    params: object
    price_gold: int

    @property
    def semantic_type(self):
        return self.effect_id

    @property
    def kind(self):
        return self.effect_id.removeprefix("wisp_combat_")


def compile_wisp_effect_capabilities(data):
    from engine.set18_rival_native import (
        TROPHY_EFFECT,
        trophy_definitions,
        trophy_program,
    )

    result = {}
    aliases = {}
    for ident, d in getattr(data, "wisps", {}).items():
        if not str(d.effect_id).startswith("wisp_combat_"):
            continue
        if d.effect_id == TROPHY_EFFECT:
            _require(trophy_definitions(trophy_program(data)).get(ident) == d, "invalid Trophy Hunter Wisp definition")
            result[ident] = WispEffectCapability(ident, d.effect_id, MappingProxyType(dict(d.params)), d.price_gold)
            continue
        kind = d.effect_id.removeprefix("wisp_combat_")
        _require(
            kind in _RULES and ident == d.id and
            (d.variant == "base" or (d.variant == "prismatic" and (ident in PRISMATIC_PARENTS
                                          or PRISMATIC_STANDALONE.get(ident) == d.effect_id))
             or (d.variant == "upgraded" and ident in UPGRADED_PARENTS)),
            "unsupported combat Wisp definition",
        )
        _require(
            set(d.params) == set(_RULES[kind]), "combat Wisp authored quantities differ"
        )
        params = {}
        for key in _RULES[kind]:
            value = _number(
                d.params[key], key, integral=key in (
                    "NumUnits", "GoldDrop", "ItemCount", "StarLevel", "UnitTier",
                    "Removers", "OwnerGold", "OpponentGold",
                ),
            )
            if key in ("DodgeChance", "ChillAmount", "ExecuteThreshold"):
                _require(value <= 100, "invalid Wisp percent")
            if key in (
                "MaxManaMultiplier",
                "ShieldMultiplier",
                "DamageReduction",
                "PercentChance",
            ):
                _require(value < 1, "invalid Wisp fraction")
            params[key] = value
        _require(
            type(d.price_gold) is int and d.price_gold >= 0, "invalid combat Wisp price"
        )
        signature = tuple(sorted(params.items()))
        alias = (d.effect_id, d.variant)
        _require(
            alias not in aliases or aliases[alias] == signature,
            "combat Wisp aliases imply different transitions",
        )
        aliases[alias] = signature
        result[ident] = WispEffectCapability(
            ident, d.effect_id, MappingProxyType(params), d.price_gold
        )
    return MappingProxyType(result)


def wisp_effect_types(data):
    return tuple(
        sorted(
            {c.semantic_type for c in compile_wisp_effect_capabilities(data).values()}
        )
    )


@dataclass(frozen=True)
class WispEffectState:
    history_known: bool
    pending: PendingWispEffect | None
    next_player_combat: PendingWispEffect | None = None
    bonus_pending: PendingWispEffect | None = None

    @property
    def round_purchases(self):
        return tuple(p for p in (self.pending, self.bonus_pending) if p is not None)


def fresh_wisp_effect_state(data):
    return WispEffectState(True, None)


def unknown_wisp_effect_state(data):
    return WispEffectState(not bool(compile_wisp_effect_capabilities(data)), None)


def validate_wisp_effect_state(data, state, *, round_id=None):
    _require(
        type(state) is WispEffectState and type(state.history_known) is bool,
        "invalid combat Wisp state",
    )
    _require(
        state.history_known or not (state.round_purchases or state.next_player_combat),
        "unknown combat Wisp pending history",
    )
    from engine.set18_rival_native import TROPHY_EFFECT

    caps = compile_wisp_effect_capabilities(data) if state.round_purchases or state.next_player_combat else {}
    for p, player_only in ((state.pending, False), (state.bonus_pending, False), (state.next_player_combat, True)):
        if p is None:
            continue
        _require(
            type(p) is PendingWispEffect
            and type(p.definition_id) is str
            and p.definition_id in caps and (caps[p.definition_id].effect_id == TROPHY_EFFECT) is player_only,
            "unsupported combat Wisp pending",
        )
        _round(p.purchase_round)
        _require(
            type(p.offer_token) is str
            and bool(p.offer_token.strip())
            and type(p.purchase_revision) is int
            and p.purchase_revision >= 0,
            "invalid combat Wisp purchase identity",
        )
        if round_id is not None:
            current = _round(round_id)
            _require(
                p.purchase_round <= current if player_only else p.purchase_round == current,
                "combat Wisp pending is not current round",
            )
    if state.bonus_pending is not None:
        first, second = state.pending, state.bonus_pending
        _require(
            native_shop_rules(data) is not None
            and first is not None
            and first.purchase_round == second.purchase_round
            and first.purchase_revision < second.purchase_revision
            and first.offer_token != second.offer_token,
            "invalid second combat Wisp identity",
        )
    return state


def wisp_effect_state_to_primitive(data, state):
    validate_wisp_effect_state(data, state)
    from engine.set18_rival_native import TROPHY_EFFECT

    def dump(p):
        return None if p is None else {
            "definition_id": p.definition_id,
            "purchase_round": list(p.purchase_round),
            "offer_token": p.offer_token,
            "purchase_revision": p.purchase_revision,
        }

    result = {"history_known": state.history_known, "pending": dump(state.pending)}
    if any(definition.effect_id == TROPHY_EFFECT for definition in data.wisps.values()):
        result["next_player_combat"] = dump(state.next_player_combat)
    if state.bonus_pending is not None:
        result["bonus_pending"] = dump(state.bonus_pending)
    return result


def wisp_effect_state_from_primitive(data, raw):
    if raw is None:
        return unknown_wisp_effect_state(data)
    _require(
        type(raw) is dict and {"history_known", "pending"} <= raw.keys()
        and raw.keys() <= {"history_known", "pending", "next_player_combat", "bonus_pending"},
        "invalid combat Wisp fields",
    )
    def load(p):
        if p is None:
            return None
        _require(
            type(p) is dict and set(p) == {f.name for f in fields(PendingWispEffect)},
            "invalid combat Wisp pending fields",
        )
        return PendingWispEffect(**p)

    return validate_wisp_effect_state(data, WispEffectState(
        raw["history_known"], load(raw["pending"]), load(raw.get("next_player_combat")),
        load(raw.get("bonus_pending")),
    ))


def validate_owned_wisp_effect_facts(player):
    if not compile_wisp_effect_capabilities(player.data):
        return
    state = player.wisp_effect_state
    validate_wisp_effect_state(player.data, state)
    trophy = state.next_player_combat
    if trophy is not None:
        _require(player.shop.revision > trophy.purchase_revision, "Trophy Hunter revision not consumed")
        history = player.wisp_state
        if history.context_known and history.history_known and history.round_id == trophy.purchase_round:
            _require(trophy.definition_id in history.purchase_definitions,
                     "Trophy Hunter contradicts known Wisp purchase history")
    p = state.pending
    if p is None:
        return
    _require(
        player.shop.revision > p.purchase_revision, "combat Wisp revision not consumed"
    )
    w = player.wisp_state
    if (second := state.bonus_pending) is not None:
        _require(
            player.shop.revision > second.purchase_revision
            and w.context_known and w.history_known and w.blossom_context_known
            and w.round_id == p.purchase_round and w.purchases_used == 2
            and w.purchase_definitions == (p.definition_id, second.definition_id),
            "second combat Wisp contradicts known Blossom purchases",
        )
    if w.context_known and w.history_known and w.round_id == p.purchase_round:
        _require(paid_history_supported(player.data, w), "combat Wisp contradicts unused purchase")
    for other in (
        getattr(player, "wisp_combat_state", None),
        getattr(player.shop, "guarantee_state", None),
    ):
        pending = getattr(other, "pending", None)
        _require(
            pending is None or pending.purchase_round != p.purchase_round
            or (w.history_known and w.round_id == p.purchase_round and w.purchases_used == 2),
            "two earned Wisp purchases in one round",
        )


def validate_wisp_effect_policy_projection(player, round_id):
    if not compile_wisp_effect_capabilities(player.data):
        return
    current = _round(round_id)
    validate_owned_wisp_effect_facts(player)
    _require(player.wisp_effect_state.history_known, "unknown combat Wisp history")
    validate_wisp_effect_state(player.data, player.wisp_effect_state, round_id=current)


def validate_wisp_effect_combat_projection(player, round_id=None):
    if not compile_wisp_effect_capabilities(player.data):
        return
    validate_owned_wisp_effect_facts(player)
    _require(player.wisp_effect_state.history_known, "unknown combat Wisp history")
    validate_wisp_effect_state(player.data, player.wisp_effect_state, round_id=round_id)


def expire_wisp_effect_state(player, round_id, reason):
    if not compile_wisp_effect_capabilities(player.data):
        return
    state = validate_wisp_effect_state(player.data, player.wisp_effect_state)
    if state.pending is not None and state.pending.purchase_round <= _round(round_id):
        state = replace(state, pending=None, bonus_pending=None)
    if state.next_player_combat is not None and (reason == "endgame" or not player.alive):
        state = replace(state, next_player_combat=None)
    player.wisp_effect_state = state


def _signature(units):
    return tuple(
        (u.uid, u.champion.id, u.star_level, u.team, u.is_summon) for u in units
    )


@dataclass(frozen=True)
class WispEffectContext:
    owner_id: int
    side: int
    pending: PendingWispEffect
    source_role: str
    cohort: tuple
    signature: tuple
    bonus_pending: PendingWispEffect | None = None

    @property
    def key(self):
        return self.side, self.pending


def attach_wisp_effect_context(player, units, *, source_role="owner", side=None):
    from engine.rival import RivalDeployment

    if not compile_wisp_effect_capabilities(player.data):
        return units
    validate_wisp_effect_combat_projection(player)
    pending = player.wisp_effect_state.pending
    _require(
        source_role in ("owner", "ghost_source"), "invalid combat Wisp source role"
    )
    sides = {u.team for u in units}
    _require(len(sides) <= 1 and not sides - {0, 1}, "combat Wisp side mismatch")
    side = next(iter(sides), 0) if side is None else side
    _require(
        type(side) is int and side in (0, 1) and (not sides or sides == {side}),
        "combat Wisp explicit side mismatch",
    )
    cohort = tuple(
        WispCohortMember(u.uid, u.champion.id, u.star_level, u.team)
        for u in units
        if not u.is_summon
    )
    context = WispEffectContext(
        player.player_id, side, pending, source_role, cohort, _signature(units), player.wisp_effect_state.bonus_pending
    )
    return RivalDeployment(
        units,
        getattr(units, "rival_context", None),
        wisp_context=getattr(units, "wisp_context", None),
        wisp_effect_context=context,
        wisp_ownership_context=getattr(units, "wisp_ownership_context", None),
    )


@dataclass(frozen=True)
class WispEffectEvent:
    kind: str
    occurred_at: float
    ordinal: int
    source_uid: int | None
    target_uids: tuple
    requested: float
    delivered: float
    reason: str


@dataclass(frozen=True)
class WispEffectCensus:
    ordinal: int
    observed_at: float
    eligible_uids: tuple


@dataclass(frozen=True)
class WispEffectFact:
    owner_id: int
    side: int
    pending: PendingWispEffect
    source_role: str
    cohort: tuple
    events: tuple
    censuses: tuple


@dataclass(frozen=True)
class WispEffectBodyIdentity:
    """Actual initial body or genuine arrival, independent of surviving units."""

    uid: int
    champion_id: str
    star_level: int
    side: int
    is_summon: bool
    joined_at: float


@dataclass(frozen=True)
class WispEffectDiagnostic:
    side: int
    available: bool
    reason: str


@dataclass(frozen=True)
class WispEffectIntent:
    owner_id: int
    round_id: tuple
    kind: str
    pending: PendingWispEffect | None
    cohort: tuple
    bonus_pending: PendingWispEffect | None = None

    @property
    def round_purchases(self):
        return tuple(p for p in (self.pending, self.bonus_pending) if p is not None)


@dataclass(frozen=True)
class WispEffectReceipt:
    owner_id: int
    side: int
    round_id: tuple
    definition_id: str | None
    purchase_key: tuple | None
    reason: str
    censuses: int
    eligible_trials: int
    trials_attempted: int
    successful_trials: int
    requested_gold: int
    completed_gold: int
    gold_before: int
    gold_after: int
    events: tuple


def publish_effect_receipt(receipt):
    """Observation-only; committed actual effects only, return ignored."""


def grant_effect_gold(player, amount):
    player.gold += amount


class WispEffectTracker:
    def __init__(self, simulator, incoming):
        from engine.rival import RivalDeployment

        self.sim = simulator
        self.contexts = []
        self.diagnostics = []
        self.events = {}
        self.censuses = {}
        self.caps = compile_wisp_effect_capabilities(simulator.data)
        self.seen = set()
        self.last = {}
        self.protected = {}
        self.revenge = {}
        self.regret = {}
        self.death_ordinal = 0
        self.started = False
        for side, units in enumerate(incoming):
            context = (
                getattr(units, "wisp_effect_context", None)
                if isinstance(units, RivalDeployment)
                else None
            )
            if context is not None:
                _require(
                    type(context) is WispEffectContext
                    and type(context.owner_id) is int
                    and context.owner_id >= 0
                    and type(context.side) is int
                    and context.side == side
                    and context.source_role in ("owner", "ghost_source")
                    and type(context.source_role) is str
                    and type(context.signature) is tuple
                    and context.signature == _signature(units),
                    "stale combat Wisp deployment",
                )
                expected_cohort = tuple(
                    WispCohortMember(u.uid, u.champion.id, u.star_level, u.team)
                    for u in units
                    if not u.is_summon
                )
                _require(
                    type(context.cohort) is tuple
                    and all(
                        type(member) is WispCohortMember
                        and type(member.uid) is int
                        and type(member.side) is int
                        and type(member.star_level) is int
                        for member in context.cohort
                    )
                    and context.cohort == expected_cohort,
                    "incomplete combat Wisp deployment cohort",
                )
                validate_wisp_effect_state(
                    simulator.data, WispEffectState(True, context.pending, bonus_pending=context.bonus_pending)
                )
                if context.pending is not None:
                    self.contexts.append(context)
                    if context.bonus_pending is not None:
                        self.contexts.append(replace(context, pending=context.bonus_pending, bonus_pending=None))
            if self.caps:
                self.diagnostics.append(
                    WispEffectDiagnostic(
                        side,
                        context is not None,
                        "known_empty"
                        if context is not None and context.pending is None
                        else "available"
                        if context is not None
                        else "owned_effect_context_unavailable",
                    )
                )
        for context in self.contexts:
            self.events[context.key] = []
            self.censuses[context.key] = []
            self.last[context.key] = 0
            self.revenge[context.key] = 0
            self.regret[context.key] = set()
        self.native = {
            side: {u.uid for u in units if not u.is_summon}
            for side, units in enumerate(incoming)
        }
        self.bodies = (
            [
                WispEffectBodyIdentity(
                    p.uid, p.champion_id, p.star_level, p.team, p.is_summon, 0.0
                )
                for p in simulator._participants
            ]
            if any(self.contexts)
            else []
        )

    def cap(self, context):
        return self.caps[context.pending.definition_id]

    def members(self, context):
        return [
            self.sim.by_uid[m.uid] for m in context.cohort if m.uid in self.sim.by_uid
        ]

    def source(self, c):
        return "wisp_effect:" + c.pending.definition_id + ":" + c.pending.offer_token

    def event(
        self,
        c,
        kind,
        targets=(),
        requested=0,
        delivered=0,
        reason="delivered",
        source_uid=None,
    ):
        event = WispEffectEvent(
            kind,
            self.sim.t,
            len(self.events[c.key]) + 1,
            source_uid,
            tuple(u.uid for u in targets),
            float(requested),
            float(delivered),
            reason,
        )
        self.events[c.key].append(event)
        return event

    def status(self, c, unit, **kwargs):
        from engine.unit import StatusEffect

        effect = StatusEffect(self.source(c), **kwargs)
        self.sim.apply_status(unit, effect)
        return effect

    def prismatic_start(self, c, kind, params, allies):
        from engine.resources import ordinary_mana
        from engine.stats import StatBonuses

        enemies = self.sim.living(1 - c.side)
        if kind == "counterspell":
            targets = [unit for unit in enemies if ordinary_mana(unit)]
            for unit in targets:
                unit._pending_mana_reave_flat += params["ManaIncrease"]
            self.event(c, kind, targets, params["ManaIncrease"], params["ManaIncrease"] if targets else 0)
        elif kind in ("hugify", "hummingbird", "giants_aura", "phantom_armor"):
            attribute = "attack_speed" if kind == "hummingbird" else "max_health"
            ranked = sorted(allies, key=lambda unit: (-getattr(unit.derived_stats(), attribute), unit.uid))
            for unit in ranked[: params.get("NumUnits", 1)]:
                if kind == "hummingbird":
                    amount = params["AttackSpeed"]
                    self.status(c, unit, bonuses=StatBonuses({"attack_speed_pct": amount}))
                else:
                    health = unit.derived_stats().max_health
                    if kind == "phantom_armor":
                        item = self.sim.data.items["DA_WarmogsArmorRadiant"]
                        amount = (health + item.stats["health"]) * item.params["NativeItemStats"]["HealthMultiplier"] - health
                    else:
                        amount = params["Health"] * health if kind == "giants_aura" else params["Health"]
                    self.status(c, unit, bonuses=StatBonuses({"health": amount, "damage_amp": params.get("DamageAmp", 0)}))
                    unit.current_hp += amount
                self.event(c, kind, (unit,), amount, amount)
        elif kind == "tattered_armor":
            for unit in enemies:
                self.status(c, unit, remaining=params["Duration"], shred_pct=params["Reduction"], sunder_pct=params["Reduction"])
            self.event(c, kind, enemies, params["Reduction"], params["Reduction"] if enemies else 0)
        elif kind == "ultra_ascension":
            def ascend():
                targets = self.sim.living(c.side)
                for unit in targets:
                    self.status(c, unit, bonuses=StatBonuses({"damage_amp": params["DamageAmp"]}))
                self.event(c, kind, targets, params["DamageAmp"], params["DamageAmp"] if targets else 0)
            self.sim.schedule_effect(params["Delay"], ascend)
        elif kind == "blaze":
            for unit in enemies:
                self.sim.apply_burn(None, unit, params["BurnPerSecond"], params["Duration"], source_label=self.source(c))
            self.event(c, kind, enemies, params["BurnPerSecond"], params["BurnPerSecond"] if enemies else 0)
        elif kind == "truce" and c.source_role == "owner":
            self.sim.combat_augments.gold[c.side] += params["OwnerGold"]
            self.sim.combat_augments.gold[1 - c.side] += params["OpponentGold"]
            self.event(c, kind, requested=params["OwnerGold"], delivered=params["OwnerGold"])
        elif kind == "clone_companion" and allies:
            def projected_dps(unit):
                stats = unit.derived_stats()
                return stats.attack_speed * stats.attack_damage

            unit = min(allies, key=lambda unit: (-projected_dps(unit), unit.uid))
            clone = self.sim.summon(unit.champion, c.side, unit.position, star_level=unit.star_level,
                                    clone_level_source=unit, source_label=self.source(c))
            self.event(c, kind, (clone,) if clone else (), 1, int(clone is not None), source_uid=unit.uid)
        elif kind in ("hireling", "late_bloomer"):
            self.prismatic_summons(c, kind, params)

    def prismatic_summons(self, c, kind, params):
        from engine.hexgrid import offset_to_axial
        from engine.set18_lucky_chests import choices_for

        catalog = sorted((self.sim.data.champions[ident] for ident in self.sim.data.pool_champion_ids
                          if self.sim.data.champions[ident].cost == params["UnitTier"]), key=lambda champ: champ.id)
        if not catalog:
            return
        row = self.sim.board.half_rows - int(c.side == 1)
        near = offset_to_axial(row, self.sim.board.cols // 2)
        selected = self.sim.rng.sample(catalog, min(params["NumUnits"], len(catalog)))
        summoned = []
        for champion in selected:
            items = ()
            if params.get("ItemCount") and self.sim.data.native_lucky_chests:
                try:
                    options = choices_for(self.sim.data, "DA_LuckyItemChest", champion.id)
                except ValueError:
                    options = ()
                items = tuple(self.sim.data.items[key] for key in self.sim.rng.sample(
                    options, min(params["ItemCount"], len(options))
                ))
            fourth = params["StarLevel"] == 4
            unit = self.sim.summon(
                champion, c.side, near, star_level=min(3, params["StarLevel"]), items=items,
                source_label=self.source(c),
                before_admit=(lambda body: setattr(body, "owned_fourth_star", True)) if fourth else None,
            )
            if unit is not None:
                if fourth:
                    unit.current_hp = unit.derived_stats().max_health
                    unit._item_health_base = unit.current_hp
                summoned.append(unit)
        self.event(c, kind, summoned, params["NumUnits"], len(summoned))

    def setup(self):
        self.started = True
        from engine.hexgrid import axial_to_offset, distance
        from engine.stats import StatBonuses

        snapshots = {u.uid: u.derived_stats().max_health for u in self.sim.units}
        for c in self.contexts:
            cap = self.cap(c)
            kind = cap.kind
            p = cap.params
            native = [u for u in self.members(c) if u.alive]
            for u in tuple(self.sim.units):
                self._register(c, u)
            if c.pending.definition_id in PRISMATIC_STANDALONE:
                self.prismatic_start(c, kind, p, native)
            elif kind == "backrow_star":
                back = self.sim.board.rows - 1 if c.side == 0 else 0
                eligible = sorted(
                    (u for u in native if axial_to_offset(u.position)[0] == back),
                    key=lambda u: u.uid,
                )
                if eligible:
                    chosen = self.sim.rng.choice(eligible)
                    self.status(
                        c,
                        chosen,
                        remaining=p["ASDuration"],
                        bonuses=StatBonuses({"attack_speed_pct": p["ASMultiplier"]}),
                    )
                    self.event(
                        c,
                        "backrow_star",
                        (chosen,),
                        p["ASMultiplier"],
                        p["ASMultiplier"],
                    )
                else:
                    self.event(c, kind, reason="no_eligible")
            elif kind == "ironwood":
                if native:
                    self.protected[c.key] = min(
                        native, key=lambda u: (-snapshots[u.uid], u.uid)
                    ).uid
                self.event(
                    c,
                    kind,
                    tuple(u for u in native if u.uid == self.protected.get(c.key)),
                    p["DamageReduction"],
                    p["DamageReduction"] if native else 0,
                    "delivered" if native else "no_eligible",
                )
            elif kind in ("solitudes_cloak", "stand_alone", "iron_core"):
                recipients = []
                if kind == "solitudes_cloak":
                    recipients = [
                        (u, p["MaxHPBuff"])
                        for u in native
                        if not any(
                            v is not u
                            and v.alive
                            and distance(u.position, v.position) == 1
                            for v in self.sim.teams[c.side]
                        )
                    ]
                elif kind == "stand_alone":
                    recipients = [
                        (u, p["Health"])
                        for u in native
                        if not any(
                            v is not u and v.alive and v.position.r == u.position.r
                            for v in self.sim.teams[c.side]
                        )
                    ]
                elif native:
                    front = (
                        self.sim.board.half_rows
                        if c.side == 0
                        else self.sim.board.half_rows - 1
                    )
                    center = (self.sim.board.cols - 1) / 2
                    selected = min(
                        native,
                        key=lambda u: (
                            abs(axial_to_offset(u.position)[0] - front),
                            abs(axial_to_offset(u.position)[1] - center),
                            u.position.q,
                            u.position.r,
                            u.uid,
                        ),
                    )
                    count = sum(
                        u.alive and u.position.r == front
                        for u in self.sim.teams[c.side]
                    )
                    recipients = [(selected, count * p["MaxHealthPerFrontRowUnit"])]
                for u, fraction in recipients:
                    delta = snapshots[u.uid] * fraction
                    bonuses = {"health": delta}
                    if "DamageAmp" in p:
                        bonuses["damage_amp"] = p["DamageAmp"]
                    self.status(c, u, bonuses=StatBonuses(bonuses))
                    u.current_hp += delta
                    self.event(c, kind, (u,), delta, delta)
                if not recipients:
                    self.event(c, kind, reason="no_eligible")
        # Both sides capture all startup packets after all non-damage effects.
        openings = []
        for c in self.contexts:
            if self.cap(c).kind == "lightning_strike":
                openings.append(
                    (
                        c,
                        tuple(
                            (
                                u,
                                u.derived_stats().max_health
                                * self.cap(c).params["HPPercentDamage"],
                            )
                            for u in sorted(
                                self.sim.living(1 - c.side), key=lambda x: x.uid
                            )
                        ),
                    )
                )
        for c, packets in openings:
            if not packets:
                self.event(c, "lightning_strike", reason="no_eligible")
            for target, amount in packets:
                if target.alive:
                    self._damage(c, target, amount, "true", "lightning_strike")

    def _register(self, c, unit):
        from engine.stats import StatBonuses

        key = (c.key, unit.uid)
        if key in self.seen:
            return
        self.seen.add(key)
        cap = self.cap(c)
        p = cap.params
        kind = cap.kind
        t = self.sim.t
        allied = unit.team == c.side
        duration = p.get("Duration")
        remaining = None if duration is None else duration - t
        if remaining is not None and remaining <= 0:
            return
        if allied and kind == "yordle_spirit":
            self.status(
                c, unit, remaining=remaining, attack_dodge=p["DodgeChance"] / 100
            )
            self.event(c, kind, (unit,), p["DodgeChance"] / 100, p["DodgeChance"] / 100)
        elif allied and kind == "barrier":
            amount = p["Shield"] * remaining / duration
            shield = self.sim.apply_shield(
                unit, amount, remaining, source_label=self.source(c), linear_decay=True
            )
            self.event(c, kind, (unit,), amount, 0 if shield is None else shield.amount)
        elif allied and kind == "downpour":
            self.status(c, unit, bonuses=StatBonuses({"mana_regen": p["ManaRegen"]}))
            self.event(c, kind, (unit,), p["ManaRegen"], p["ManaRegen"])
        elif allied and kind == "supercritical":
            self.status(c, unit, precision_crit_damage=p["CritDamage"])
            self.event(
                c,
                kind,
                (unit,),
                p["CritDamage"],
                p["CritDamage"] if unit.has_precision else 0,
                "delivered" if unit.has_precision else "conditional_precision",
            )
        elif allied and kind == "mana_rich_soil" and unit.champion.role == "Caster":
            self.status(c, unit, max_mana_reduction=p["MaxManaMultiplier"])
            self.event(c, kind, (unit,), p["MaxManaMultiplier"], p["MaxManaMultiplier"])
        elif not allied and kind == "petrify_shields":
            before = sum(s.amount for s in unit.shields)
            for shield in unit.shields:
                shield.amount *= 1 - p["ShieldMultiplier"]
            self.status(
                c,
                unit,
                remaining=remaining,
                attack_speed_slow=p["ChillAmount"] / 100,
                shield_reduction_pct=p["ShieldMultiplier"],
            )
            self.event(
                c,
                kind,
                (unit,),
                p["ShieldMultiplier"],
                before - sum(s.amount for s in unit.shields),
            )

    def register_unit(self, unit):
        if any(self.contexts) and not any(body.uid == unit.uid for body in self.bodies):
            _require(
                self.sim.by_uid.get(unit.uid) is unit
                and unit.is_summon
                and any(body is unit for body in self.sim.units),
                "combat Wisp arrival must be an actual registered summon",
            )
            self.bodies.append(
                WispEffectBodyIdentity(
                    unit.uid,
                    unit.champion.id,
                    unit.star_level,
                    unit.team,
                    unit.is_summon,
                    self.sim.t,
                )
            )
        if not self.started:
            return
        for c in self.contexts:
            self._register(c, unit)
        self._sync_revenge()

    def _damage(self, c, target, amount, damage_type, kind, source=None):
        from engine.combat import DamageType

        dealt = self.sim.deal_damage(
            source,
            target,
            amount,
            DamageType(damage_type),
            source_label="wisp_external:" + kind,
            trigger_effects=False,
            can_crit=False,
        )
        self.event(
            c,
            kind,
            (target,),
            amount,
            dealt,
            source_uid=None if source is None else source.uid,
        )
        return dealt

    def advance(self, previous, current):
        _require(
            _finite(previous) and _finite(current) and 0 <= previous <= current,
            "invalid combat Wisp clock",
        )
        self._sync_revenge()
        if current <= previous:
            return
        for c in self.contexts:
            cap = self.cap(c)
            p = cap.params
            kind = cap.kind
            period = p.get(
                "StunInterval",
                p.get("Frequency", p.get("Timer", p.get("VolleyFrequencyInSeconds"))),
            )
            if period is None:
                continue
            bucket = int(current // period)
            if bucket <= self.last[c.key]:
                continue
            self.last[c.key] = bucket
            enemies = sorted(self.sim.targetable(1 - c.side), key=lambda u: u.uid)
            if kind == "tremors":
                from engine.unit import StatusEffect

                targets = tuple(
                    sorted(self.sim.living(1 - c.side), key=lambda u: u.uid)
                )
                for target in targets:
                    status = StatusEffect(
                        self.source(c), remaining=p["StunDuration"], stun=True
                    )
                    self.sim.apply_status(target, status)
                    self.event(
                        c,
                        kind,
                        (target,),
                        p["StunDuration"],
                        p["StunDuration"] if status in target.status_effects else 0,
                        "delivered" if status in target.status_effects else "cc_immune",
                    )
                if not targets:
                    self.event(c, kind, reason="no_eligible")
            elif kind == "lightning_storm":
                if enemies:
                    target = self.sim.rng.choice(enemies)
                    self._damage(
                        c,
                        target,
                        target.derived_stats().max_health * p["HPPercentDamage"],
                        "true",
                        kind,
                    )
                else:
                    self.event(c, kind, reason="no_eligible")
            elif kind == "treetop_archers":
                if enemies:
                    from engine.hexgrid import axial_to_offset, distance

                    center = min(
                        self.sim.board.hexes,
                        key=lambda h: (
                            abs(h.r - (self.sim.board.rows - 1) / 2),
                            abs(axial_to_offset(h)[1] - (self.sim.board.cols - 1) / 2),
                            h.q,
                            h.r,
                        ),
                    )
                    target = min(
                        enemies, key=lambda u: (distance(center, u.position), u.uid)
                    )
                    self._damage(
                        c, target, p["PhysicalDamagePerVolley"], "physical", kind
                    )
                else:
                    self.event(c, kind, reason="no_eligible")
            elif kind == "cutpurse":
                eligible = tuple(
                    u.uid
                    for u in sorted(self.members(c), key=lambda u: u.uid)
                    if u.alive
                )
                self.censuses[c.key].append(
                    WispEffectCensus(bucket, current, eligible)
                )
                self.event(
                    c,
                    kind,
                    tuple(self.sim.by_uid[uid] for uid in eligible),
                    len(eligible),
                    len(eligible),
                    "census_only",
                )

    def _sync_revenge(self):
        from engine.stats import StatBonuses

        for c in self.contexts:
            if self.cap(c).kind != "revenge" or self.revenge[c.key] == 0:
                continue
            amount = self.revenge[c.key] * self.cap(c).params["DamageAmp"]
            for unit in self.members(c):
                if not unit.alive:
                    continue
                found = next(
                    (s for s in unit.status_effects if s.source == self.source(c)), None
                )
                if found is None:
                    self.status(c, unit, bonuses=StatBonuses({"damage_amp": amount}))
                elif found.bonuses.get("damage_amp") != amount:
                    found.bonuses = StatBonuses({"damage_amp": amount})
                    unit._invalidate()

    def died(self, victim, killer):
        if not self.started or not any(self.contexts):
            return
        self.death_ordinal += 1
        for c in self.contexts:
            cap = self.cap(c)
            p = cap.params
            kind = cap.kind
            members = {m.uid for m in c.cohort}
            if kind == "revenge" and victim.team == c.side:
                self.revenge[c.key] += 1
                self._sync_revenge()
                targets = tuple(u for u in self.members(c) if u.alive)
                self.event(
                    c,
                    kind,
                    targets,
                    p["DamageAmp"],
                    p["DamageAmp"] * len(targets),
                    source_uid=victim.uid,
                )
            elif (
                kind == "killers_regret"
                and victim.uid in members
                and victim.uid not in self.regret[c.key]
                and len(self.regret[c.key]) < p["NumUnits"]
            ):
                self.regret[c.key].add(victim.uid)
                eligible = (
                    killer is not None
                    and killer.alive
                    and killer.team != c.side
                    and self.sim.by_uid.get(killer.uid) is killer
                )
                if eligible:
                    from engine.unit import StatusEffect

                    status = StatusEffect(
                        self.source(c), remaining=p["StunDuration"], stun=True
                    )
                    self.sim.apply_status(killer, status)
                    self.event(
                        c,
                        kind,
                        (killer,),
                        p["StunDuration"],
                        p["StunDuration"] if status in killer.status_effects else 0,
                        source_uid=victim.uid,
                    )
                else:
                    self.event(
                        c,
                        kind,
                        requested=p["StunDuration"],
                        reason="no_live_killer",
                        source_uid=victim.uid,
                    )
            elif kind == "combust" and victim.uid in members:
                amount = (
                    victim.derived_stats().max_health * p["maxHealthExplosionDamage"]
                )
                for target in tuple(
                    sorted(self.sim.living(1 - c.side), key=lambda u: u.uid)
                ):
                    if target.alive:
                        self._damage(c, target, amount, "magic", kind, source=victim)
            elif (
                kind == "killing_frenzy"
                and victim.team != c.side
                and victim.uid in self.native[victim.team]
                and killer is not None
                and killer.alive
                and killer.uid in members
                and killer.champion.role == "Fighter"
            ):
                from engine.stats import StatBonuses

                self.status(
                    c,
                    killer,
                    bonuses=StatBonuses({"attack_speed_pct": p["OnKillAtkSpdAmount"]}),
                )
                self.event(
                    c,
                    kind,
                    (killer,),
                    p["OnKillAtkSpdAmount"],
                    p["OnKillAtkSpdAmount"],
                    source_uid=victim.uid,
                )

    def after_damage(self, source, target, amount, source_label=""):
        if (
            not self.started
            or source is None
            or amount <= 0
            or not target.alive
            or target.current_hp <= 0
            or source_label.startswith("wisp_external:")
        ):
            return
        if source.champion.role != "Fighter":
            return
        for c in self.contexts:
            cap = self.cap(c)
            if c.side != source.team or cap.kind != "killing_frenzy" or source not in self.members(c):
                continue
            if target.current_hp / target.derived_stats().max_health < cap.params["ExecuteThreshold"] / 100:
                self.event(c, "execute", (target,), target.current_hp, target.current_hp, source_uid=source.uid)
                self.sim._kill(target, source)
                return

    def outgoing_multiplier(self, source):
        if source is None:
            return 1.0
        multiplier = 1.0
        for c in self.contexts:
            if c.side == source.team or self.cap(c).kind != "ironwood":
                continue
            protected = self.sim.by_uid.get(self.protected.get(c.key))
            if protected is not None and protected.alive and source.target_uid == protected.uid:
                multiplier *= 1 - self.cap(c).params["DamageReduction"]
        return multiplier

    def dodge(self, target, is_attack):
        if not is_attack:
            return False
        chance = max((s.attack_dodge for s in target.status_effects), default=0)
        return chance > 0 and self.sim.rng.random() < chance

    def finish(self):
        return tuple(
            WispEffectFact(
                c.owner_id,
                c.side,
                c.pending,
                c.source_role,
                c.cohort,
                tuple(self.events[c.key]),
                tuple(self.censuses[c.key]),
            )
            for c in self.contexts
        )


def capture_wisp_effect_intent(player, round_id, kind):
    _require(
        kind in ("player_combat", "pve", "ghost"), "unsupported actual combat Wisp kind"
    )
    validate_wisp_effect_combat_projection(player, round_id)
    pending = player.wisp_effect_state.pending
    cohort = tuple(
        WispCohortMember(u.uid, u.champion.id, u.star_level, u.team)
        for _, u in sorted(player.board.items())
        if not u.is_summon
    )
    return WispEffectIntent(
        player.player_id, _round(round_id), kind, pending, cohort, player.wisp_effect_state.bonus_pending
    )


def _identity(value, minimum=0):
    return type(value) is int and value >= minimum


def _validate_effect_result(data, result):
    from engine.combat import CombatParticipant

    _require(
        _finite(result.duration) and result.duration >= 0,
        "invalid effect result duration",
    )
    _require(
        type(result.participants) is tuple, "effect participants must be immutable"
    )
    participants = {}
    for p in result.participants:
        _require(
            type(p) is CombatParticipant
            and _identity(p.uid)
            and type(p.team) is int
            and p.team in (0, 1)
            and _identity(p.star_level, 1)
            and p.star_level <= 4
            and type(p.champion_id) is str
            and (p.champion_id in data.champions or p.champion_id in data.creeps)
            and type(p.is_summon) is bool,
            "invalid effect participant",
        )
        _require(p.uid not in participants, "duplicate effect participant")
        participants[p.uid] = p
    _require(type(result.wisp_effect_facts) is tuple, "effect facts must be immutable")
    _require(
        type(result.wisp_effect_bodies) is tuple, "effect body ledger must be immutable"
    )
    if result.wisp_effect_facts:
        _require(
            len(result.wisp_effect_bodies) >= len(result.participants),
            "effect body ledger lost initial participants",
        )
    bodies = {}
    for index, body in enumerate(result.wisp_effect_bodies):
        _require(
            type(body) is WispEffectBodyIdentity
            and _identity(body.uid)
            and type(body.champion_id) is str
            and bool(body.champion_id)
            and _identity(body.star_level, 1)
            and body.star_level <= 4
            and type(body.side) is int
            and body.side in (0, 1)
            and type(body.is_summon) is bool
            and _finite(body.joined_at)
            and 0 <= round(body.joined_at, 4) <= result.duration,
            "invalid effect body identity",
        )
        _require(body.uid not in bodies, "duplicate effect body identity")
        if index < len(result.participants):
            initial = result.participants[index]
            _require(
                (body.uid, body.champion_id, body.star_level, body.side, body.is_summon)
                == (
                    initial.uid,
                    initial.champion_id,
                    initial.star_level,
                    initial.team,
                    initial.is_summon,
                )
                and body.joined_at == 0,
                "effect body initial prefix differs from participants",
            )
        else:
            _require(body.is_summon, "effect body arrival must be an actual summon")
        bodies[body.uid] = body
    caps = compile_wisp_effect_capabilities(data)
    facts = {}
    for f in result.wisp_effect_facts:
        _require(
            type(f) is WispEffectFact
            and _identity(f.owner_id)
            and type(f.side) is int
            and f.side in (0, 1)
            and f.source_role in ("owner", "ghost_source"),
            "invalid effect fact identity",
        )
        validate_wisp_effect_state(data, WispEffectState(True, f.pending))
        siblings = facts.setdefault(f.side, [])
        _require(len(siblings) < 2, "too many combat Wisp facts on one side")
        if siblings:
            first = siblings[0]
            validate_wisp_effect_state(data, WispEffectState(True, first.pending, bonus_pending=f.pending))
            _require(first.owner_id == f.owner_id and first.source_role == f.source_role,
                     "combat Wisp facts disagree about their owner")
        _require(type(f.cohort) is tuple, "invalid effect cohort")
        cohort = {}
        for m in f.cohort:
            _require(
                type(m) is WispCohortMember
                and _identity(m.uid)
                and type(m.side) is int
                and m.side == f.side
                and _identity(m.star_level, 1)
                and m.star_level <= 4
                and type(m.champion_id) is str
                and m.champion_id in data.champions,
                "invalid effect cohort member",
            )
            _require(m.uid not in cohort, "duplicate effect cohort")
            p = participants.get(m.uid)
            _require(
                p is not None
                and not p.is_summon
                and (p.champion_id, p.star_level, p.team)
                == (m.champion_id, m.star_level, m.side),
                "effect cohort differs from actual participants",
            )
            cohort[m.uid] = m
        _require(
            set(cohort)
            == {
                p.uid
                for p in participants.values()
                if p.team == f.side and not p.is_summon
            },
            "effect cohort is incomplete",
        )
        _require(
            type(f.events) is tuple and type(f.censuses) is tuple,
            "effect event facts mutable",
        )
        for index, e in enumerate(f.events, 1):
            _require(
                type(e) is WispEffectEvent
                and type(e.kind) is str
                and e.kind in (caps[f.pending.definition_id].kind, "execute")
                and _identity(e.ordinal, 1)
                and e.ordinal == index
                and _finite(e.occurred_at)
                and 0 <= round(e.occurred_at, 4) <= result.duration
                and (e.source_uid is None or _identity(e.source_uid))
                and type(e.target_uids) is tuple
                and all(_identity(uid) for uid in e.target_uids)
                and len(set(e.target_uids)) == len(e.target_uids)
                and _finite(e.requested)
                and e.requested >= 0
                and _finite(e.delivered)
                and e.delivered >= 0
                and type(e.reason) is str,
                "invalid effect event",
            )
            _require(
                (
                    e.source_uid is None
                    or (
                        e.source_uid in bodies
                        and bodies[e.source_uid].joined_at <= e.occurred_at
                    )
                )
                and all(
                    uid in bodies and bodies[uid].joined_at <= e.occurred_at
                    for uid in e.target_uids
                ),
                "effect event references an unknown participant",
            )
        cap = caps[f.pending.definition_id]
        last = 0
        _require(cap.kind == "cutpurse" or not f.censuses, "non-Cutpurse census")
        for census in f.censuses:
            _require(
                type(census) is WispEffectCensus
                and _identity(census.ordinal, 1)
                and census.ordinal > last
                and _finite(census.observed_at)
                and 0 <= round(census.observed_at, 4) <= result.duration
                and census.observed_at >= cap.params["Timer"]
                and int(census.observed_at // cap.params["Timer"]) == census.ordinal
                and type(census.eligible_uids) is tuple
                and all(
                    _identity(uid) and uid in cohort for uid in census.eligible_uids
                )
                and len(set(census.eligible_uids)) == len(census.eligible_uids),
                "invalid actual Cutpurse census",
            )
            last = census.ordinal
        siblings.append(f)
    return facts


def deliver_wisp_effect(player, intent, result, side, rng):
    _require(
        type(intent) is WispEffectIntent and type(side) is int and side in (0, 1),
        "invalid effect settlement intent",
    )
    facts = _validate_effect_result(player.data, result)
    _require(
        intent.owner_id == player.player_id
        and intent.round_id == _round(intent.round_id)
        and intent.kind in ("player_combat", "pve", "ghost"),
        "effect owner intent mismatch",
    )
    validate_wisp_effect_state(player.data, player.wisp_effect_state)
    _require(
        player.wisp_effect_state.history_known
        and player.wisp_effect_state.round_purchases == intent.round_purchases,
        "stale effect owned fact",
    )
    if intent.pending is None:
        return None
    owner_facts = facts.get(side, [])
    _require(
        tuple(f.pending for f in owner_facts) == intent.round_purchases
        and all(f.owner_id == player.player_id
                and f.pending.purchase_round == intent.round_id
                and f.source_role == "owner" and f.cohort == intent.cohort
                for f in owner_facts),
        "effect result differs from captured actual intent",
    )
    player.wisp_effect_state = replace(player.wisp_effect_state, pending=None, bonus_pending=None)
    caps = compile_wisp_effect_capabilities(player.data)
    receipts = []
    failure = None
    for fact in owner_facts:
        try:
            receipt = _deliver_purchase(player, intent, side, fact, caps[fact.pending.definition_id], rng)
        except Exception as error:
            failure = failure or error
        else:
            receipts.append(receipt)
    if failure is not None:
        raise failure
    return receipts[0] if len(receipts) == 1 else tuple(receipts)


def _deliver_purchase(player, intent, side, f, cap, rng):
    before = player.gold
    trials = success = requested = completed = 0
    key = (
        f.pending.definition_id,
        f.pending.purchase_round,
        f.pending.offer_token,
        f.pending.purchase_revision,
    )
    eligible = sum(len(c.eligible_uids) for c in f.censuses)

    def receipt(reason):
        return WispEffectReceipt(
            player.player_id,
            side,
            intent.round_id,
            cap.definition_id,
            key,
            reason,
            len(f.censuses),
            eligible,
            trials,
            success,
            requested,
            completed,
            before,
            player.gold,
            f.events,
        )

    if not player.alive:
        value = receipt("owner_dead")
        publish_effect_receipt(value)
        return value
    try:
        if cap.kind == "cutpurse":
            for census in f.censuses:
                for _uid in sorted(census.eligible_uids):
                    trials += 1
                    if rng.random() < cap.params["PercentChance"]:
                        success += 1
                        requested += int(cap.params["GoldDrop"])
                        grant_effect_gold(player, int(cap.params["GoldDrop"]))
                        completed += int(cap.params["GoldDrop"])
    except Exception:
        publish_effect_receipt(receipt("grant_exception_consumed"))
        raise
    value = receipt("applied")
    publish_effect_receipt(value)
    return value

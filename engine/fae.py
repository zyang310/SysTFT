"""Owned Fae progression with source-qualified legacy and native V2 branches."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import asdict, dataclass, replace

from engine.rival import RivalDeployment
from engine.stats import BASE_ABILITY_POWER, StatBonuses
from engine.traits import active_traits, unit_traits
from engine.unit import StatusEffect

TRAIT = "DA_18_Fae"
_KEYS = ("FaeAttractionThresholds", "FaeGoldenThresholds", "FaeGoldenGold", "FaeExcludedAugmentEffectIds")


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        return False


@dataclass(frozen=True)
class FaeCapability:
    thresholds: tuple
    golden_thresholds: tuple
    golden_gold: tuple
    excluded_augment_effect_ids: tuple

    @property
    def native(self):
        return False


def compile_fae_capability(data):
    if native_fae_enabled(data):
        return _compile_native_fae_capability(data)
    trait = data.traits.get(TRAIT)
    if trait is None or not any(any(k in b.params for k in _KEYS) for b in trait.breakpoints):
        return None
    common = None
    for b in trait.breakpoints:
        p = b.params
        if not all(k in p for k in _KEYS):
            raise ValueError("Fae complete authored capability required")
        arrays = [p[k] for k in _KEYS]
        if any(type(a) not in (list, tuple) or not a for a in arrays):
            raise ValueError("Fae complete authored arrays required")
        values = [tuple(a) for a in arrays]
        for a in values[:3]:
            if not all(_finite(v) and v > 0 for v in a):
                raise ValueError("Fae finite positive authored values required")
        if any(a != tuple(sorted(set(a))) for a in values[:2]):
            raise ValueError("Fae thresholds must strictly increase")
        if len(values[1]) != len(values[2]) or not all(type(v) is int for v in values[2]):
            raise ValueError("Fae Golden rows must pair integral rewards")
        if values[1][0] <= values[0][-1] or not all(type(v) is str and v for v in values[3]):
            raise ValueError("Fae Golden/source exclusions invalid")
        for key in ("ADAP", "Heal", "HealThreshold"):
            if not _finite(p.get(key)) or p[key] <= 0:
                raise ValueError("Fae ordinary stat and heal source required")
        if p["HealThreshold"] >= 1:
            raise ValueError("Fae heal threshold must be fractional")
        current = FaeCapability(*values)
        if common is not None and current != common:
            raise ValueError("Fae tiers disagree on progression")
        common = current
    return common


@dataclass(frozen=True)
class FaeProgress:
    history_known: bool
    attraction: float | None
    golden_paid: int | None


def fresh_fae_progress(data):
    if native_fae_enabled(data):
        return NativeFaeProgress(True, 0.0, 0, 0, 0, 0)
    return FaeProgress(True, 0.0, 0)


def unknown_fae_progress(data):
    if native_fae_enabled(data):
        return NativeFaeProgress(False, None, None, None, None, None)
    return FaeProgress(False, None, None)


def validate_fae_progress(data, progress):
    if native_fae_enabled(data):
        return _validate_native_fae_progress(compile_fae_capability(data), progress)
    if not isinstance(progress, FaeProgress) or type(progress.history_known) is not bool:
        raise ValueError("Fae typed owned history required")
    if not progress.history_known:
        if progress.attraction is not None or progress.golden_paid is not None:
            raise ValueError("Fae unknown history must omit values")
        return
    cap = compile_fae_capability(data)
    if not _finite(progress.attraction) or type(progress.golden_paid) is not int or progress.golden_paid < 0:
        raise ValueError("Fae history must be finite and nonnegative")
    if cap is not None and progress.golden_paid > sum(progress.attraction >= t for t in cap.golden_thresholds):
        raise ValueError("Fae paid bands exceed supported earned thresholds")


def fae_progress_to_primitive(data, progress):
    validate_fae_progress(data, progress)
    return asdict(progress)


def fae_progress_from_primitive(data, raw):
    if native_fae_enabled(data):
        return _native_progress_from_primitive(data, raw)
    if raw is None:
        return unknown_fae_progress(data)
    if type(raw) is not dict or set(raw) != {"history_known", "attraction", "golden_paid"}:
        raise ValueError("Fae history fields differ")
    value = FaeProgress(**raw)
    validate_fae_progress(data, value)
    return value


def validate_fae_projection(player, *, policy=False):
    cap = compile_fae_capability(player.data)
    if cap is None:
        return
    validate_fae_progress(player.data, player.fae_progress)
    active = TRAIT in active_traits(player.board_units, player.data)
    if (policy or active) and not player.fae_progress.history_known:
        raise ValueError("Fae projection requires known own history")


def _signature(units):
    return tuple(sorted((u.uid, u.team, u.champion.id, u.star_level, u.is_summon,
                         tuple(sorted(unit_traits(u)))) for u in units))


@dataclass(frozen=True)
class FaeContext:
    side: int
    capability: FaeCapability
    progress: FaeProgress
    signature: tuple
    tier: int | None
    adap: float
    heal: float
    heal_threshold: float
    excluded: bool
    augment_owned: bool = False


def project_context(player, units, side):
    validate_fae_projection(player)
    cap = compile_fae_capability(player.data)
    if cap is None:
        return None
    bp = active_traits(units, player.data).get(TRAIT)
    if cap.native:
        return _native_project_context(player, units, side, cap, bp)
    return FaeContext(side, cap, player.fae_progress, _signature(units), bp.count if bp else None,
                      bp.params["ADAP"] if bp else 0, bp.params["Heal"] if bp else 0,
                      bp.params["HealThreshold"] if bp else 0,
                      any(a.effect_id in cap.excluded_augment_effect_ids for a in player.augments))


class FaeDeployment(RivalDeployment):
    def __init__(self, units, rival_context, *, fae_context=None, **kwargs):
        super().__init__(units, rival_context, **kwargs)
        self.fae_context = fae_context

    def __deepcopy__(self, memo):
        copied = super().__deepcopy__(memo)
        copied.fae_context = self.fae_context
        return copied


def attach_context(player, units, side):
    context = project_context(player, units, side)
    if context is None:
        return units
    return FaeDeployment(units, getattr(units, "rival_context", None), fae_context=context,
                         wisp_context=getattr(units, "wisp_context", None),
                         wisp_effect_context=getattr(units, "wisp_effect_context", None),
                         wisp_ownership_context=getattr(units, "wisp_ownership_context", None))


@dataclass(frozen=True)
class FaeCombatFact:
    context: FaeContext
    attraction_after: float | None
    damage: float
    healing: float
    shielding: float


@dataclass(frozen=True)
class FaeIntent:
    owner_id: int
    round_id: tuple
    kind: str
    context: FaeContext | None


def capture_intent(player, round_id, kind, side):
    return FaeIntent(player.player_id, (round_id.stage, round_id.round), kind,
                     project_context(player, player.board_units, side))


class _LegacyFaeCombatTracker:
    def __init__(self, sim, incoming):
        self.sim = sim
        self.native_damage_basis = False
        self.contexts = []
        self.totals = []
        self.ledgers = [{"damage": 0.0, "healing": 0.0, "shielding": 0.0} for _ in incoming]
        self.healed = set()
        self.pending = deque()
        self.busy = False
        self.counts = [-1, -1]
        cap = compile_fae_capability(sim.data)
        for side, units in enumerate(incoming):
            context = units.fae_context if isinstance(units, FaeDeployment) else None
            if context is not None:
                bp = active_traits(units, sim.data).get(TRAIT)
                if (type(context) is not FaeContext or context.side != side or context.capability != cap
                        or context.signature != _signature(units)
                        or context.tier != (bp.count if bp else None)
                        or (bp and (context.adap, context.heal, context.heal_threshold)
                            != tuple(bp.params[k] for k in ("ADAP", "Heal", "HealThreshold")))):
                    raise ValueError("Fae deployment context differs")
                validate_fae_progress(sim.data, context.progress)
                if context.tier is not None and not context.progress.history_known:
                    raise ValueError("Fae active context requires known history")
            self.contexts.append(context)
            self.totals.append(context.progress.attraction if context else None)

    def _active(self, side):
        c = self.contexts[side]
        return c is not None and c.tier is not None and not c.excluded

    def _members(self, side):
        return sorted((u for u in self.sim.teams[side] if u.alive and u.current_hp > 0
                       and self.sim.by_uid.get(u.uid) is u and TRAIT in unit_traits(u)
                       and any(row[0] == u.uid for row in self.contexts[side].signature)), key=lambda u: u.uid)

    def setup(self):
        for side in (0, 1):
            if self._active(side):
                self._refresh(side)
                self._heal(side)

    def _refresh(self, side):
        context = self.contexts[side]
        count = sum(self.totals[side] >= t for t in context.capability.thresholds)
        if self.counts[side] == count:
            return
        self.counts[side] = count
        for unit in self._members(side):
            unit.status_effects = [s for s in unit.status_effects if s.source != "fae_pixies"]
            unit._invalidate()
            if count:
                unit.add_status(StatusEffect("fae_pixies", bonuses=StatBonuses({
                    "attack_damage_pct": context.adap / 100 * count,
                    "ability_power": context.adap * count,
                })))

    def _heal(self, side):
        context = self.contexts[side]
        count = sum(self.totals[side] >= t for t in context.capability.thresholds)
        if not count:
            return
        for unit in self._members(side):
            maximum = unit.derived_stats().max_health
            if unit.uid not in self.healed and unit.current_hp < maximum * context.heal_threshold:
                self.healed.add(unit.uid)
                self.sim.heal(unit, maximum * context.heal / 100 * count, source_label="fae_pixies")

    def record(self, side, kind, amount):
        if not self._active(side) or not _finite(amount) or amount <= 0:
            return
        self.pending.append((side, kind, amount))
        if self.busy:
            return
        self.busy = True
        try:
            while self.pending:
                side, kind, amount = self.pending.popleft()
                total = self.totals[side] + amount
                ledger = self.ledgers[side][kind] + amount
                if not _finite(total) or not _finite(ledger):
                    raise ValueError("Fae attraction must remain finite")
                self.totals[side] = total
                self.ledgers[side][kind] = ledger
                self._refresh(side)
                self._heal(side)
        finally:
            self.busy = False

    def damage(self, source, target, amount):
        if (source is not None and self.sim.by_uid.get(source.uid) is source
                and self.sim.by_uid.get(target.uid) is target and source.team != target.team):
            self.record(source.team, "damage", amount)
        if self._active(target.team):
            self._heal(target.team)

    def healing(self, target, amount):
        if self.sim.by_uid.get(target.uid) is target:
            self.record(target.team, "healing", amount)

    def shielding(self, target, amount):
        if self.sim.by_uid.get(target.uid) is target:
            self.record(target.team, "shielding", amount)

    def finish(self):
        return tuple(FaeCombatFact(c, self.totals[side], **self.ledgers[side])
                     for side, c in enumerate(self.contexts) if c is not None)


@dataclass(frozen=True)
class FaeSettlement:
    progress: FaeProgress
    gold: int
    awarded_gold: int
    reason: str


def prepare_settlement(data, progress, intent, result, side, *, gold, owner_alive):
    if native_fae_enabled(data):
        return _prepare_native_settlement(data, progress, intent, result, side, gold=gold, owner_alive=owner_alive)
    validate_fae_progress(data, progress)
    facts = [f for f in result.fae_facts if type(f) is FaeCombatFact and f.context.side == side]
    if intent.context is None:
        return FaeSettlement(progress, gold, 0, "source_absent")
    c = intent.context
    if c.side != side or c.capability != compile_fae_capability(data) or intent.kind not in ("player_combat", "ghost", "pve"):
        raise ValueError("Fae actual intent side/source/kind differs")
    if c.tier is None or c.excluded:
        return FaeSettlement(progress, gold, 0, "inactive_or_excluded")
    # Prefight Match intent is captured before deployment changes unit teams.
    # Compare stable identity portions; the actual result context binds teams.
    def stable(signature):
        return tuple((r[0], *r[2:]) for r in signature)
    if (len(facts) != 1 or facts[0].context.capability != c.capability
            or facts[0].context.progress != c.progress or progress != c.progress
            or stable(facts[0].context.signature) != stable(c.signature)
            or (facts[0].context.tier, facts[0].context.excluded, facts[0].context.adap,
                facts[0].context.heal, facts[0].context.heal_threshold)
            != (c.tier, c.excluded, c.adap, c.heal, c.heal_threshold)):
        raise ValueError("Fae result disagrees with actual owned intent")
    if not owner_alive or c.tier is None or c.excluded:
        return FaeSettlement(progress, gold, 0, "inactive_or_excluded")
    fact = facts[0]
    total = fact.attraction_after
    if not _finite(total) or total < progress.attraction or not all(_finite(v) for v in (fact.damage, fact.healing, fact.shielding)):
        raise ValueError("Fae result attraction invalid")
    if not math.isclose(total - progress.attraction, math.fsum((fact.damage, fact.healing, fact.shielding)), rel_tol=1e-10, abs_tol=1e-8):
        raise ValueError("Fae result accounting differs")
    eligible = c.tier == data.traits[TRAIT].breakpoints[-1].count
    paid = sum(total >= t for t in c.capability.golden_thresholds) if eligible else progress.golden_paid
    awarded = sum(c.capability.golden_gold[progress.golden_paid:paid])
    updated = FaeProgress(True, total, paid)
    validate_fae_progress(data, updated)
    return FaeSettlement(updated, gold + awarded, awarded, "settled")


def publish_receipt(receipt):
    """Observer only; Match consumes settlement authority before publishing."""


# Native V2 is an explicit optional branch. Legacy progress never becomes an
# inferred earned-count history: callback cadence is part of the native rule.
AUGMENT = "DA_18_FaeTraitAugment"
_AUGMENT_EFFECT = "augment_DA_18_FaeTraitAugment"
_COUNTER_KINDS = ("damage", "healing", "shielding")


def _native_require(condition, message):
    if not condition:
        raise ValueError("Fae native: " + message)


def native_fae_enabled(data):
    trait = data.traits.get(TRAIT)
    return trait is not None and any("FaeNative" in bp.params for bp in trait.breakpoints)


@dataclass(frozen=True)
class NativeFaeCapability:
    thresholds: tuple
    golden_thresholds: tuple
    golden_gold: tuple
    tiers: tuple
    golden_min_level: int
    awards_per_callback: int
    augment_upfront: float | None
    augment_bonus: float | None
    excluded_augment_effect_ids: tuple = ()

    @property
    def native(self):
        return True


def _positive_table(value, *, integral=False):
    _native_require(type(value) in (list, tuple) and bool(value), "complete positive table required")
    _native_require(all(_finite(v) and v > 0 and (not integral or type(v) is int) for v in value),
                    "positive finite table values required")
    return tuple(value)


def _compile_native_fae_capability(data):
    common, tiers = None, []
    for bp in data.traits[TRAIT].breakpoints:
        n = bp.params.get("FaeNative")
        keys = {"Version", "OrdinaryPixieMax", "HealTriggerHealthFraction", "HealOncePerCombat",
                "OrdinaryThresholds", "GoldenMinTraitLevel", "GoldenThresholds", "GoldenGoldRewards",
                "ThresholdComparison", "AwardsPerPositiveCounterCallbackMax", "NegativeCounterDelta",
                "CounterSources", "NativePlanningPhase", "NativePlanningGoldDelay", "ModelTerminalPolicy",
                "ModelPayoutBoundary", "NativeTraitLevel", "OrdinaryADAPPercentPerPixie", "HealMaxHPPercentPerPixie"}
        _native_require(type(n) is dict and set(n) == keys, "complete native tiers required")
        _native_require(type(n["Version"]) is int and n["Version"] == 1, "unsupported capability version")
        thresholds = _positive_table(n["OrdinaryThresholds"], integral=True)
        golden = _positive_table(n["GoldenThresholds"], integral=True)
        rewards = _positive_table(n["GoldenGoldRewards"], integral=True)
        _native_require(thresholds == tuple(sorted(set(thresholds))) and golden == tuple(sorted(set(golden)))
                        and golden[0] > thresholds[-1] and len(golden) == len(rewards), "ordered threshold/reward pairs required")
        _native_require(type(n["OrdinaryPixieMax"]) is int and n["OrdinaryPixieMax"] == len(thresholds)
                        and type(n["GoldenMinTraitLevel"]) is int and n["GoldenMinTraitLevel"] > 0,
                        "count/level bounds differ")
        _native_require(n["ThresholdComparison"] == "StrictGreaterThan" and n["HealOncePerCombat"] is True
                        and type(n["AwardsPerPositiveCounterCallbackMax"]) is int
                        and n["AwardsPerPositiveCounterCallbackMax"] == 1
                        and n["NegativeCounterDelta"] == "ClampToZero", "callback/heal policy differs")
        _native_require(n["CounterSources"] == ["Army.DamageDealtThisCombat", "Army.HealthHealedThisCombat", "Army.ShieldGainedThisCombat"]
                        and n["ModelTerminalPolicy"] == "SaturateAtAuthoredGoldenCount7"
                        and n["ModelPayoutBoundary"] == "NextOwnerPlanningEntryBeforePolicyActions",
                        "counter or settlement policy differs")
        _native_require(type(n["NativePlanningPhase"]) is int and n["NativePlanningPhase"] >= 0
                        and _finite(n["NativePlanningGoldDelay"]), "native planning witness malformed")
        _native_require(type(bp.count) is int and bp.count > 0 and type(n["NativeTraitLevel"]) is int
                        and n["NativeTraitLevel"] > 0, "tier identity invalid")
        _native_require(all(_finite(n[k]) and n[k] > 0 for k in
                            ("OrdinaryADAPPercentPerPixie", "HealMaxHPPercentPerPixie", "HealTriggerHealthFraction"))
                        and n["HealTriggerHealthFraction"] < 1, "native tier magnitudes invalid")
        current = tuple((k, tuple(v) if type(v) is list else v) for k, v in sorted(n.items())
                        if k not in {"NativeTraitLevel", "OrdinaryADAPPercentPerPixie", "HealMaxHPPercentPerPixie"})
        _native_require(common is None or current == common, "native tiers disagree on common policy")
        common = current
        tiers.append((bp.count, n["NativeTraitLevel"], n["OrdinaryADAPPercentPerPixie"],
                      n["HealMaxHPPercentPerPixie"], n["HealTriggerHealthFraction"]))
    _native_require(bool(tiers) and len({t[0] for t in tiers}) == len(tiers)
                    and [t[1] for t in tiers] == list(range(1, len(tiers)+1)), "native tiers must be complete and ordered")
    upfront = bonus = None
    definition = data.augments.get(AUGMENT)
    if definition is not None and "FaeAugmentNative" in definition.params:
        a = definition.params["FaeAugmentNative"]
        keys = {"Version", "TargetTraitID", "UpfrontADAPNative", "EarnedPixieADAPBonusMultiplier", "PixieCountSource",
                "AcquisitionTimeSubtraction", "HealBonusMultiplier", "ChangesThresholds", "InactiveTierPolicy", "BenchGrant"}
        _native_require(definition.effect_id == _AUGMENT_EFFECT and type(a) is dict and set(a) == keys,
                        "actual Embiggen capability required")
        _native_require(type(a["Version"]) is int and a["Version"] == 1 and a["TargetTraitID"] == TRAIT
                        and a["PixieCountSource"] == "LiveOrdinaryPixieCount" and a["AcquisitionTimeSubtraction"] is False
                        and type(a["HealBonusMultiplier"]) in (int, float) and a["HealBonusMultiplier"] == 1
                        and a["ChangesThresholds"] is False
                        and a["InactiveTierPolicy"] == "UpfrontActualFaeMembersEarnedBonusActiveTier", "Embiggen live policy differs")
        _native_require(_finite(a["UpfrontADAPNative"]) and _finite(a["EarnedPixieADAPBonusMultiplier"]),
                        "Embiggen magnitudes invalid")
        grant = a["BenchGrant"]
        _native_require(type(grant) is dict and type(grant.get("DataIDs")) is list and bool(grant["DataIDs"])
                        and all(type(i) is str and i for i in grant["DataIDs"])
                        and type(grant.get("CopiesAvailable")) is int and grant["CopiesAvailable"] > 0,
                        "Embiggen source grant missing")
        upfront, bonus = a["UpfrontADAPNative"], a["EarnedPixieADAPBonusMultiplier"]
    return NativeFaeCapability(thresholds, golden, rewards, tuple(tiers), n["GoldenMinTraitLevel"],
                               n["AwardsPerPositiveCounterCallbackMax"], upfront, bonus)


@dataclass(frozen=True)
class NativeFaeProgress:
    history_known: bool
    attraction: float | None
    ordinary_pixies: int | None
    golden_pixies: int | None
    golden_paid: int | None
    pending_gold: int | None
    version: int = 2


def _validate_native_fae_progress(cap, p):
    _native_require(type(p) is NativeFaeProgress and type(p.version) is int and p.version == 2
                    and type(p.history_known) is bool, "typed V2 owned history required")
    values = (p.attraction, p.ordinary_pixies, p.golden_pixies, p.golden_paid, p.pending_gold)
    if not p.history_known:
        _native_require(all(v is None for v in values), "unknown history must omit every value")
        return
    _native_require(_finite(p.attraction) and all(type(v) is int and v >= 0 for v in values[1:]),
                    "finite explicit attraction and integer counts required")
    _native_require(p.ordinary_pixies <= len(cap.thresholds) and p.golden_pixies <= len(cap.golden_thresholds)
                    and p.golden_paid <= p.golden_pixies, "earned/paid counts exceed authored bounds")
    _native_require(not p.golden_pixies or p.ordinary_pixies == len(cap.thresholds), "Golden count precedes ordinary completion")
    _native_require(not p.ordinary_pixies or p.attraction > cap.thresholds[p.ordinary_pixies-1],
                    "ordinary earned count exceeds strict crossed threshold")
    _native_require(not p.golden_pixies or p.attraction > cap.golden_thresholds[p.golden_pixies-1],
                    "Golden earned count exceeds strict crossed threshold")
    _native_require(p.pending_gold == sum(cap.golden_gold[p.golden_paid:p.golden_pixies]),
                    "pending gold differs from explicit earned-minus-paid rewards")


def _native_progress_from_primitive(data, raw):
    if raw is None:
        return unknown_fae_progress(data)
    _native_require(type(raw) is dict, "history object required")
    if set(raw) == {"history_known", "attraction", "golden_paid"}:
        _native_require(type(raw["history_known"]) is bool, "legacy history flag malformed")
        if raw["history_known"]:
            _native_require(_finite(raw["attraction"]) and type(raw["golden_paid"]) is int and raw["golden_paid"] >= 0,
                            "legacy history malformed")
        else:
            _native_require(raw["attraction"] is None and raw["golden_paid"] is None, "legacy unknown contradiction")
        return unknown_fae_progress(data)
    _native_require(set(raw) == {"history_known", "attraction", "ordinary_pixies", "golden_pixies", "golden_paid", "pending_gold", "version"},
                    "V2 history fields differ")
    value = NativeFaeProgress(**raw)
    validate_fae_progress(data, value)
    return value


def _native_project_context(player, units, side, cap, bp):
    definition = player.data.augments.get(AUGMENT)
    owned = any(a.id == AUGMENT and a.effect_id == _AUGMENT_EFFECT for a in player.augments)
    _native_require(not owned or (definition is not None and cap.augment_upfront is not None),
                    "owned Embiggen native capability missing")
    tier = next((t for t in cap.tiers if bp and t[0] == bp.count), None)
    return FaeContext(side, cap, player.fae_progress, _signature(units), bp.count if bp else None,
                      tier[2] if tier else 0, tier[3] if tier else 0, tier[4] if tier else 0, False, owned)


@dataclass(frozen=True)
class FaeCounterEvent:
    kind: str
    amount: float


@dataclass(frozen=True)
class NativeFaeCombatFact(FaeCombatFact):
    ordinary_pixies_after: int | None
    golden_pixies_after: int | None
    pending_gold_after: int | None
    events: tuple


def _native_counter_enabled(cap, p, tier):
    return tier is not None and p.history_known and (p.ordinary_pixies < len(cap.thresholds) or tier[1] >= cap.golden_min_level)


def _native_step(cap, p, tier, event):
    _native_require(type(event) is FaeCounterEvent and event.kind in _COUNTER_KINDS
                    and _finite(event.amount) and event.amount > 0, "ordered positive counter event required")
    _native_require(_native_counter_enabled(cap, p, tier), "event violates active native counter gate")
    total = p.attraction + event.amount
    _native_require(_finite(total), "counter total must remain finite")
    ordinary, golden, pending = p.ordinary_pixies, p.golden_pixies, p.pending_gold
    # Strict comparison and quota1 consume only the currently selected band.
    if ordinary < len(cap.thresholds):
        if total > cap.thresholds[ordinary]:
            ordinary += cap.awards_per_callback
    elif golden < len(cap.golden_thresholds) and total > cap.golden_thresholds[golden]:
        pending += cap.golden_gold[golden]
        golden += cap.awards_per_callback
    return replace(p, attraction=total, ordinary_pixies=ordinary, golden_pixies=golden, pending_gold=pending)


class _NativeFaeCombatTracker:
    def __init__(self, sim, incoming):
        self.sim = sim
        self.cap = compile_fae_capability(sim.data)
        self.native_damage_basis = self.cap.native
        self.contexts, self.progress = [], []
        for side, units in enumerate(incoming):
            context = units.fae_context if isinstance(units, FaeDeployment) else None
            if context is not None:
                bp = active_traits(units, sim.data).get(TRAIT)
                tier = next((t for t in self.cap.tiers if bp and t[0] == bp.count), None)
                _native_require(type(context) is FaeContext and type(context.side) is int and context.side == side
                                and context.capability == self.cap and context.signature == _signature(units)
                                and context.tier == (bp.count if bp else None) and context.excluded is False
                                and type(context.augment_owned) is bool and (not context.augment_owned or self.cap.augment_upfront is not None)
                                and (context.adap, context.heal, context.heal_threshold) == (tier[2:] if tier else (0, 0, 0)),
                                "deployment context differs")
                _validate_native_context(sim.data, context, side, self.cap)
            self.contexts.append(context)
            self.progress.append(context.progress if context else None)
        self.totals = [p.attraction if p else None for p in self.progress]
        self.counts = [p.ordinary_pixies if p else 0 for p in self.progress]
        self.ledgers = [{k: 0.0 for k in _COUNTER_KINDS} for _ in incoming]
        self.events = [[] for _ in incoming]
        self.pending, self.busy, self.healed = deque(), False, set()

    def _tier(self, side):
        c = self.contexts[side]
        return next((t for t in self.cap.tiers if c and t[0] == c.tier), None)

    def _active(self, side):
        return self.contexts[side] is not None and _native_counter_enabled(self.cap, self.progress[side], self._tier(side))

    def _members(self, side):
        return sorted((u for u in self.sim.teams[side] if u.alive and u.current_hp > 0
                       and self.sim.by_uid.get(u.uid) is u and any(v is u for v in self.sim.units)
                       and u.position in self.sim.board and TRAIT in unit_traits(u)), key=lambda u: u.uid)

    def setup(self):
        for side in range(len(self.contexts)):
            if self.contexts[side] is not None:
                self._refresh(side)
                self._heal(side)

    def _refresh(self, side):
        c, p = self.contexts[side], self.progress[side]
        if c is None:
            return
        count = p.ordinary_pixies if p.history_known and c.tier is not None else 0
        multiplier = 1 + self.cap.augment_bonus if c.augment_owned else 1
        upfront = self.cap.augment_upfront if c.augment_owned else 0
        amount = c.adap / 100 * count * multiplier + upfront
        self.counts[side] = count
        members = self._members(side)
        for unit in self.sim.teams[side]:
            unit.status_effects = [s for s in unit.status_effects if s.source != "fae_pixies"]
            unit._invalidate()
        for unit in members:
            if amount:
                unit.add_status(StatusEffect("fae_pixies", bonuses=StatBonuses({
                    "attack_damage_pct": amount, "ability_power": amount * BASE_ABILITY_POWER,
                })))

    def _heal(self, side):
        c, p = self.contexts[side], self.progress[side]
        if c is None or c.tier is None or not p.history_known or not p.ordinary_pixies:
            return
        for unit in self._members(side):
            maximum = unit.derived_stats().max_health
            key = (id(unit), unit._combat_generation)
            if key not in self.healed and unit.current_hp < maximum * c.heal_threshold:
                # Claim before the real heal callback can recursively update counters.
                self.healed.add(key)
                self.sim.heal(unit, maximum * c.heal / 100 * p.ordinary_pixies, source_label="fae_pixies")

    def record(self, side, kind, amount):
        _native_require(type(side) is int and 0 <= side < len(self.contexts) and kind in _COUNTER_KINDS,
                        "counter side/kind invalid")
        _native_require(type(amount) in (int, float) and _finite(abs(amount)), "counter amount must be finite")
        if amount <= 0 or not self._active(side):
            return
        self.pending.append((side, FaeCounterEvent(kind, amount)))
        if self.busy:
            return
        self.busy = True
        try:
            while self.pending:
                current_side, event = self.pending.popleft()
                updated = _native_step(self.cap, self.progress[current_side], self._tier(current_side), event)
                ledger = self.ledgers[current_side][event.kind] + event.amount
                _native_require(_finite(ledger), "counter ledger must remain finite")
                self.progress[current_side] = updated
                self.totals[current_side] = updated.attraction
                self.ledgers[current_side][event.kind] = ledger
                self.events[current_side].append(event)
                self._refresh(current_side)
                self._heal(current_side)
        finally:
            self.busy = False

    def damage(self, source, target, amount):
        for side in range(len(self.contexts)):
            self._refresh(side)
        if (source is not None and self.sim.by_uid.get(source.uid) is source
                and any(v is source for v in self.sim.teams[source.team])
                and self.sim.by_uid.get(target.uid) is target and source.team != target.team):
            self.record(source.team, "damage", amount)
        if self.contexts[target.team] is not None:
            self._heal(target.team)

    def healing(self, target, amount):
        if self.sim.by_uid.get(target.uid) is target and any(v is target for v in self.sim.teams[target.team]):
            self._refresh(target.team)
            self.record(target.team, "healing", amount)

    def shielding(self, target, amount):
        if self.sim.by_uid.get(target.uid) is target and any(v is target for v in self.sim.teams[target.team]):
            self._refresh(target.team)
            self.record(target.team, "shielding", amount)

    def finish(self):
        return tuple(NativeFaeCombatFact(c, self.totals[side], **self.ledgers[side],
                                        ordinary_pixies_after=self.progress[side].ordinary_pixies,
                                        golden_pixies_after=self.progress[side].golden_pixies,
                                        pending_gold_after=self.progress[side].pending_gold,
                                        events=tuple(self.events[side]))
                     for side, c in enumerate(self.contexts) if c is not None)


class FaeCombatTracker(_LegacyFaeCombatTracker):
    def __new__(cls, sim, incoming):
        if native_fae_enabled(sim.data):
            return _NativeFaeCombatTracker(sim, incoming)
        return super().__new__(cls)


def _native_gold_inputs(gold, owner_alive):
    _native_require(type(gold) is int and gold >= 0 and type(owner_alive) is bool, "actual gold/alive state required")


def _prepare_native_settlement_impl(data, progress, intent, result, side, *, gold, owner_alive):
    cap = compile_fae_capability(data)
    validate_fae_progress(data, progress)
    _native_gold_inputs(gold, owner_alive)
    _native_require(type(intent) is FaeIntent and type(side) is int and side in (0, 1), "actual typed intent required")
    if intent.context is None:
        return FaeSettlement(progress, gold, 0, "source_absent")
    c = intent.context
    _native_require(type(c) is FaeContext and c.side == side and c.capability == cap
                    and intent.kind in ("player_combat", "ghost", "pve") and c.excluded is False
                    and type(c.augment_owned) is bool and progress == c.progress, "actual intent source/history differs")
    _validate_native_context(data, c, side, cap)
    _native_require(type(result.fae_facts) is tuple, "immutable result fact collection required")
    facts = [f for f in result.fae_facts if type(f) is NativeFaeCombatFact
             and type(f.context) is FaeContext and f.context.side == side]
    def stable(signature):
        return tuple((r[0], *r[2:]) for r in signature)
    _native_require(len(facts) == 1, "exactly one native combat fact required")
    fact = facts[0]
    proposed = replace(progress, attraction=fact.attraction_after, ordinary_pixies=fact.ordinary_pixies_after,
                       golden_pixies=fact.golden_pixies_after, pending_gold=fact.pending_gold_after)
    _validate_native_fae_progress(cap, proposed)
    _native_require(replace(fact.context, signature=stable(fact.context.signature))
                    == replace(c, signature=stable(c.signature)), "result context differs from actual intent")
    tier = next((t for t in cap.tiers if t[0] == c.tier), None)
    _native_require(type(fact.events) is tuple and all(_finite(v) for v in (fact.damage, fact.healing, fact.shielding)),
                    "immutable events and finite ledgers required")
    replayed = progress
    ledger = {k: 0.0 for k in _COUNTER_KINDS}
    for event in fact.events:
        replayed = _native_step(cap, replayed, tier, event)
        ledger[event.kind] += event.amount
        _native_require(_finite(ledger[event.kind]), "replayed ledger overflow")
    _native_require((replayed.attraction, replayed.ordinary_pixies, replayed.golden_pixies, replayed.pending_gold)
                    == (fact.attraction_after, fact.ordinary_pixies_after, fact.golden_pixies_after, fact.pending_gold_after)
                    and all(math.isclose(ledger[k], getattr(fact, k), rel_tol=1e-12, abs_tol=1e-8) for k in ledger),
                    "ordered replay disagrees with result counts/ledger")
    validate_fae_progress(data, replayed)
    # Elimination blocks payout. Authenticated already-earned combat facts are
    # still retained as owner history; no currency is granted here to any owner.
    return FaeSettlement(replayed, gold, 0, "native_earned_pending" if owner_alive else "eliminated_earned_no_payout")


def prepare_planning_payout(data, progress, *, gold, owner_alive):
    _native_require(native_fae_enabled(data), "native planning payout requires native capability")
    validate_fae_progress(data, progress)
    _native_gold_inputs(gold, owner_alive)
    _native_require(progress.history_known, "planning payout requires known history")
    if not owner_alive:
        return FaeSettlement(progress, gold, 0, "eliminated_no_payout")
    amount = progress.pending_gold
    updated = replace(progress, pending_gold=0, golden_paid=progress.golden_pixies)
    validate_fae_progress(data, updated)
    return FaeSettlement(updated, gold + amount, amount, "native_planning_paid")


def _validate_native_context(data, context, side, cap):
    _native_require(type(context) is FaeContext and type(context.side) is int and context.side == side
                    and context.capability == cap and context.excluded is False
                    and type(context.augment_owned) is bool
                    and (not context.augment_owned or cap.augment_upfront is not None), "context side/capability/augment differs")
    tier = next((t for t in cap.tiers if t[0] == context.tier), None)
    _native_require((context.tier is None or (type(context.tier) is int and tier is not None))
                    and (context.adap, context.heal, context.heal_threshold) == (tier[2:] if tier else (0, 0, 0)),
                    "context native tier/magnitudes differ")
    signature = context.signature
    _native_require(type(signature) is tuple and all(type(row) is tuple and len(row) == 6
                    and type(row[0]) is int and type(row[1]) is int and row[1] in (0, 1)
                    and type(row[2]) is str and type(row[3]) is int and row[3] in (1, 2, 3)
                    and type(row[4]) is bool and type(row[5]) is tuple
                    and all(type(trait) is str for trait in row[5]) for row in signature)
                    and len({row[0] for row in signature}) == len(signature), "context signature malformed")
    validate_fae_progress(data, context.progress)
    _native_require(context.tier is None or context.progress.history_known, "active context requires known history")


def _prepare_native_settlement(data, progress, intent, result, side, *, gold, owner_alive):
    try:
        return _prepare_native_settlement_impl(data, progress, intent, result, side, gold=gold, owner_alive=owner_alive)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError) as error:
        raise ValueError("Fae native settlement rejected") from error

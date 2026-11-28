"""Bounded, source-gated one-native-provider Rival leaf (161.48).

Owner history, immutable combat facts and actual Match authority are separate.
This module does not register a whole-trait hook or recover missing branches.
"""

from __future__ import annotations

import math
from copy import deepcopy
from dataclasses import dataclass

from engine.stats import StatBonuses
from engine.traits import unit_traits
from engine.unit import StatusEffect

TRAIT = "DA_18_Rival"
EFFECT = "trait_DA_18_Rival_1"
UNRIVALED = "augment_DA_18_RivalsAugment"
_KEYS = frozenset(
    (
        "RengarGold",
        "RengarGold_2",
        "RengarGold_3",
        "RengarStackReq",
        "RengarADStackReq",
        "RengarThresholdAD",
        "RengarADPerStack",
        "RivalTakedownCredit",
        "RengarProviderAbilityEffectId",
    )
)


@dataclass(frozen=True)
class RivalProgress:
    history_known: bool
    takedowns: int | None


@dataclass(frozen=True)
class RivalCapability:
    trait_id: str
    source_effect_id: str
    provider_ability_effect_id: str
    gold_by_star: tuple[int, int, int]
    interval: int
    threshold: int
    threshold_ad: float
    ad_per_stack: float
    rival_credit: int
    unsupported_augment_effect_ids: tuple[str, ...] = (UNRIVALED,)
    count_initial_stack: bool = False
    native_dual_providers: tuple[str, ...] = ()


@dataclass(frozen=True)
class RivalEligibility:
    supported: bool
    reason: str
    provider_uid: int | None = None
    provider_star: int | None = None
    physical_rival_uids: tuple[int, ...] = ()


@dataclass(frozen=True)
class RivalCombatContext:
    side: int
    capability: RivalCapability
    progress: RivalProgress
    eligibility: RivalEligibility
    cohort_signature: tuple
    excluded_modifier: bool = False
    stack_multiplier: int = 1


class RivalDeployment(list):
    """Legacy list seam carrying immutable values, never settlement authority."""

    def __init__(
        self,
        units,
        context,
        *,
        wisp_context=None,
        wisp_effect_context=None,
        wisp_ownership_context=None,
    ):
        super().__init__(units)
        self._rival_context = context
        self._wisp_context = wisp_context
        self._wisp_effect_context = wisp_effect_context
        self._wisp_ownership_context = wisp_ownership_context

    def __deepcopy__(self, memo):
        # Authored definitions and registry are immutable/read-only dependencies;
        # ordinary deepcopy cannot pickle their MappingProxyType fields.
        for unit in self:
            memo[id(unit.champion)] = unit.champion
            if unit.registry is not None:
                memo[id(unit.registry)] = unit.registry
            for item in unit.items:
                memo[id(item)] = item
        copied = type(self)(
            [deepcopy(unit, memo) for unit in self],
            self.rival_context,
            wisp_context=self.wisp_context,
            wisp_effect_context=self.wisp_effect_context,
            wisp_ownership_context=self.wisp_ownership_context,
        )
        memo[id(self)] = copied
        return copied

    @property
    def wisp_ownership_context(self):
        return self._wisp_ownership_context

    @property
    def wisp_effect_context(self):
        return self._wisp_effect_context

    @property
    def wisp_context(self):
        return self._wisp_context

    @property
    def rival_context(self):
        return self._rival_context


@dataclass(frozen=True)
class RivalCombatIntent:
    owner_id: int
    round_id: tuple[int, int]
    kind: str
    prefight_context: RivalCombatContext | None


@dataclass(frozen=True)
class RivalTakedownFact:
    death_ordinal: int
    occurred_at: float
    source_uid: int
    source_team: int
    victim_uid: int
    victim_team: int
    victim_champion_id: str
    victim_is_summon: bool
    victim_trait_ids: tuple[str, ...]


@dataclass(frozen=True)
class RivalVictimIdentity:
    victim_uid: int
    victim_team: int
    victim_champion_id: str
    victim_is_summon: bool
    victim_trait_ids: tuple[str, ...]


@dataclass(frozen=True)
class RivalLeafDiagnostic:
    side: int
    available: bool
    reason: str


@dataclass(frozen=True)
class RivalSettlementReceipt:
    owner_id: int
    round_id: tuple[int, int]
    kind: str
    provider_uid: int | None
    provider_star: int | None
    supported: bool
    reason: str
    before_count: int | None
    credited_count: int
    after_count: int | None
    gold_bands: int
    requested_gold: int
    delivered_gold: int
    before_gold: int
    after_gold: int
    queued_gold: int = 0


@dataclass(frozen=True)
class RivalSettlementPlan:
    progress: RivalProgress
    gold: int
    receipt: RivalSettlementReceipt


def _integer(value, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, float) and (not math.isfinite(value) or int(value) != value):
        return False
    return value >= (1 if positive else 0)


def compile_rival_capability(data):
    trait = data.traits.get(TRAIT)
    if trait is None or not any(_KEYS & b.params.keys() for b in trait.breakpoints):
        return None
    candidates = [
        b for b in trait.breakpoints if b.count == 1 and b.effect_id == EFFECT
    ]
    if len(candidates) != 1:
        raise ValueError("Rival authored tier1 identity is invalid")
    bp = candidates[0]
    p = bp.params
    if not _KEYS <= p.keys() or any(
        _KEYS & b.params.keys() for b in trait.breakpoints if b is not bp
    ):
        raise ValueError("Rival authored contract is partial or inherited")
    integers = (
        "RengarGold",
        "RengarGold_2",
        "RengarGold_3",
        "RengarStackReq",
        "RengarADStackReq",
        "RivalTakedownCredit",
    )
    if any(not _integer(p[k], positive=True) for k in integers):
        raise ValueError("Rival authored integer must be positive integral")
    for key in ("RengarThresholdAD", "RengarADPerStack"):
        v = p[key]
        finite = not isinstance(v, bool) and isinstance(v, (int, float))
        if finite:
            try:
                finite = math.isfinite(v)
            except OverflowError:
                finite = False
        if not finite or v < 0:
            raise ValueError("Rival authored fraction must be finite nonnegative")
    provider = p["RengarProviderAbilityEffectId"]
    if not isinstance(provider, str) or not provider:
        raise ValueError("Rival provider identity is invalid")
    matches = [
        c
        for c in data.champions.values()
        if c.ability and c.ability.effect_id == provider and TRAIT in c.traits
    ]
    if len(matches) != 1:
        raise ValueError("Rival native provider does not resolve uniquely")
    cashout = p.get("RengarCashoutNative")
    if cashout is not None and cashout != {
        "Interval": int(p["RengarStackReq"]),
        "GoldByStar": [int(p[key]) for key in integers[:3]],
        "Currency": "Gold",
        "CollectionTiming": "Default",
    }:
        raise ValueError("Rengar native cashout contract differs")
    native = p.get("RivalTeamADNative")
    if native is not None:
        if (set(native) != {"Threshold", "ADPerStack", "BaseAtThreshold", "CapturesFullStack", "UnrivaledProviders"}
                or native["CapturesFullStack"] is not True
                or native["Threshold"] != int(p["RengarADStackReq"])
                or not math.isclose(native["ADPerStack"], p["RengarADPerStack"], rel_tol=1e-6)
                or not math.isclose(native["BaseAtThreshold"], p["RengarThresholdAD"], rel_tol=1e-6)
                or tuple(native["UnrivaledProviders"]) != ("DA_18_KhaZix", "DA_18_Rengar")):
            raise ValueError("Rival exact team AD contract differs")
    return RivalCapability(
        TRAIT,
        EFFECT,
        provider,
        tuple(int(p[k]) for k in integers[:3]),
        int(p["RengarStackReq"]),
        int(p["RengarADStackReq"]),
        native["BaseAtThreshold"] if native is not None else float(p["RengarThresholdAD"]),
        native["ADPerStack"] if native is not None else float(p["RengarADPerStack"]),
        int(p["RivalTakedownCredit"]),
        unsupported_augment_effect_ids=() if native is not None else (UNRIVALED,),
        count_initial_stack=native is not None,
        native_dual_providers=tuple(native["UnrivaledProviders"]) if native is not None else (),
    )


def fresh_rival_progress(data):
    return RivalProgress(True, 0)


def unknown_rival_progress(data):
    return RivalProgress(False, None)


def validate_rival_progress(data, progress):
    if (
        not isinstance(progress, RivalProgress)
        or type(progress.history_known) is not bool
        or (
            progress.history_known
            and (type(progress.takedowns) is not int or progress.takedowns < 0)
        )
        or (not progress.history_known and progress.takedowns is not None)
    ):
        raise ValueError(
            "Rival history must be known nonnegative integer or unknown None"
        )


def rival_progress_to_primitive(data, progress):
    validate_rival_progress(data, progress)
    return {"history_known": progress.history_known, "takedowns": progress.takedowns}


def rival_progress_from_primitive(data, raw):
    if raw is None:
        return unknown_rival_progress(data)
    if not isinstance(raw, dict) or raw.keys() != {"history_known", "takedowns"}:
        raise ValueError("Rival progress fields are invalid")
    value = RivalProgress(**raw)
    validate_rival_progress(data, value)
    return value


def _assess(cap, units, excluded=False):
    if cap is None:
        return RivalEligibility(False, "source_absent")
    members = [u for u in units if cap.trait_id in unit_traits(u)]
    ids = tuple(sorted(u.uid for u in members))
    if excluded:
        providers = {u.champion.id for u in members if not u.is_summon}
        if not cap.native_dual_providers or providers != set(cap.native_dual_providers):
            return RivalEligibility(False, "unsupported_unrivaled", physical_rival_uids=ids)
        members = [u for u in members if u.champion.ability
                   and u.champion.ability.effect_id == cap.provider_ability_effect_id]
        if members:
            members = [min(members, key=lambda u: (-u.combat_level, u.uid))]
    if len(members) != 1:
        return RivalEligibility(
            False, "unsupported_physical_rival_count", physical_rival_uids=ids
        )
    u = members[0]
    if (
        u.is_summon
        or cap.trait_id not in u.champion.traits
        or not u.champion.ability
        or u.champion.ability.effect_id != cap.provider_ability_effect_id
    ):
        return RivalEligibility(
            False, "unsupported_native_provider", physical_rival_uids=ids
        )
    if u.champion.trait_contributions.get(cap.trait_id, 1) != 1:
        return RivalEligibility(
            False, "unsupported_native_contribution", physical_rival_uids=ids
        )
    return RivalEligibility(True, "supported", u.uid, u.star_level, ids)


def assess_rival_board(data, units, *, augments=()):
    cap = compile_rival_capability(data)
    return _assess(cap, tuple(units), any(a.effect_id == UNRIVALED for a in augments))


def validate_rival_policy_projection(player):
    if compile_rival_capability(player.data) is not None:
        validate_rival_progress(player.data, player.rival_progress)
        if not player.rival_progress.history_known:
            raise ValueError("Rival policy projection requires known own history")


def validate_rival_combat_projection(player, units=None):
    if compile_rival_capability(player.data) is None:
        return
    validate_rival_progress(player.data, player.rival_progress)
    decision = assess_rival_board(
        player.data,
        player.board.values() if units is None else units,
        augments=player.augments,
    )
    if decision.supported:
        if not player.rival_progress.history_known:
            raise ValueError("Rival eligible combat projection requires known history")
        conditional_ad(
            compile_rival_capability(player.data), player.rival_progress.takedowns
        )


def _signature(units):
    return tuple(
        sorted(
            (
                u.uid,
                u.team,
                u.champion.id,
                u.star_level,
                u.is_summon,
                tuple(sorted(u.champion.traits)),
                tuple(sorted(unit_traits(u))),
                tuple(sorted(u.champion.trait_contributions.items())),
            )
            for u in units
        )
    )


def project_rival_context(player, deployed_units):
    from engine.set18_rival_native import trophy_multiplier

    units = tuple(deployed_units)
    validate_rival_combat_projection(player, units)
    cap = compile_rival_capability(player.data)
    if cap is None:
        return None
    sides = {u.team for u in units}
    if len(sides) > 1 or sides - {0, 1}:
        raise ValueError("Rival deployment side mismatch")
    side = next(iter(sides), 0)
    excluded = any(a.effect_id == UNRIVALED for a in player.augments)
    return RivalCombatContext(
        side,
        cap,
        player.rival_progress,
        _assess(cap, units, excluded),
        _signature(units),
        excluded,
        trophy_multiplier(player),
    )


def attach_rival_context(player, deployed_units):
    units = list(deployed_units)
    context = project_rival_context(player, units)
    wisp_context = getattr(deployed_units, "wisp_context", None)
    return (
        units
        if context is None and wisp_context is None
        else RivalDeployment(
            units,
            context,
            wisp_context=wisp_context,
            wisp_effect_context=getattr(deployed_units, "wisp_effect_context", None),
            wisp_ownership_context=getattr(
                deployed_units, "wisp_ownership_context", None
            ),
        )
    )


def conditional_ad(capability, takedowns):
    if takedowns < capability.threshold:
        return 0.0
    try:
        value = (
            capability.threshold_ad
            + (takedowns if capability.count_initial_stack else takedowns - capability.threshold) * capability.ad_per_stack
        )
    except OverflowError as exc:
        raise ValueError("Rival AD cannot be projected finitely") from exc
    if not math.isfinite(value):
        raise ValueError("Rival AD cannot be projected finitely")
    return value


def capture_rival_intent(player, round_id, kind):
    if kind not in ("player_combat", "ghost", "pve"):
        raise ValueError("Rival actual combat kind is invalid")
    return RivalCombatIntent(
        player.player_id,
        (round_id.stage, round_id.round),
        kind,
        project_rival_context(player, player.board.values()),
    )


class RivalCombatTracker:
    def __init__(self, simulator, incoming):
        from engine.set18_rival_native import trophy_program

        self.sim = simulator
        self.contexts = []
        self.counts = [None, None]
        self._facts = []
        self._victim_identities = []
        self._death_ordinal = 0
        self._seen = set()
        diagnostics = []
        cap = compile_rival_capability(simulator.data)
        trophy = trophy_program(simulator.data)
        for side, units in enumerate(incoming):
            context = (
                units.rival_context if isinstance(units, RivalDeployment) else None
            )
            if context is not None:
                if (
                    not isinstance(context, RivalCombatContext)
                    or context.capability != cap
                    or (units and context.side != side)
                    or context.cohort_signature != _signature(units)
                    or context.eligibility
                    != _assess(cap, units, context.excluded_modifier)
                    or type(context.stack_multiplier) is not int
                    or context.stack_multiplier not in (1, trophy["StackMultiplier"] if trophy is not None else 1)
                ):
                    raise ValueError("Rival deployment context is stale or invalid")
                validate_rival_progress(simulator.data, context.progress)
                if context.eligibility.supported and not context.progress.history_known:
                    raise ValueError("Rival eligible context has unknown history")
                self.counts[side] = context.progress.takedowns
                reason = context.eligibility.reason
                active = context.eligibility.supported
            else:
                reason = "no_owned_context" if cap else "source_absent"
                active = False
            self.contexts.append(context)
            diagnostics.append(RivalLeafDiagnostic(side, active, reason))
        self.diagnostics = tuple(diagnostics)

    @property
    def facts(self):
        return tuple(self._facts)

    @property
    def victim_identities(self):
        return tuple(self._victim_identities)

    def _fraction(self, side):
        c = self.contexts[side]
        return (
            conditional_ad(c.capability, self.counts[side])
            if c and c.eligibility.supported
            else 0.0
        )

    def register_unit(self, unit):
        fraction = self._fraction(unit.team)
        if fraction:
            unit.add_status(
                StatusEffect(
                    "rival_team_ad",
                    bonuses=StatBonuses({"attack_damage_pct": fraction}),
                )
            )

    def setup(self):
        for unit in self.sim.units:
            self.register_unit(unit)

    def _refresh(self, side):
        fraction = self._fraction(side)
        for unit in self.sim.teams[side]:
            if unit.alive:
                unit.status_effects[:] = [
                    s for s in unit.status_effects if s.source != "rival_team_ad"
                ]
                unit._invalidate()
                if fraction:
                    unit.add_status(
                        StatusEffect(
                            "rival_team_ad",
                            bonuses=StatBonuses({"attack_damage_pct": fraction}),
                        )
                    )

    def died(self, victim, contributors):
        if not any(c and c.eligibility.supported for c in self.contexts):
            return
        self._death_ordinal += 1
        self._victim_identities.append(
            RivalVictimIdentity(
                victim.uid,
                victim.team,
                victim.champion.id,
                victim.is_summon,
                tuple(sorted(unit_traits(victim))),
            )
        )
        if victim.is_summon:
            return
        for uid in sorted(contributors):
            source = self.sim.by_uid.get(uid)
            if source is None or source.team == victim.team:
                continue
            side = source.team
            context = self.contexts[side]
            if (
                not context
                or not context.eligibility.supported
                or uid != context.eligibility.provider_uid
            ):
                continue
            key = (uid, victim.uid, self._death_ordinal)
            if key in self._seen:
                continue
            self._seen.add(key)
            traits = tuple(sorted(unit_traits(victim)))
            self._facts.append(
                RivalTakedownFact(
                    self._death_ordinal,
                    self.sim.t,
                    uid,
                    side,
                    victim.uid,
                    victim.team,
                    victim.champion.id,
                    victim.is_summon,
                    traits,
                )
            )
            self.counts[side] += (
                context.capability.rival_credit
                if context.capability.trait_id in traits
                else 1
            ) * (context.stack_multiplier if self.sim.is_player_combat else 1)
            self._refresh(side)


def prepare_rival_settlement(
    data, progress, intent, result, side, *, owner_alive, gold, queue_gold=False
):
    validate_rival_progress(data, progress)
    if side not in (0, 1) or not isinstance(intent, RivalCombatIntent):
        raise ValueError("Rival settlement intent/side invalid")
    context = intent.prefight_context
    supported = bool(context and context.eligibility.supported)
    before = progress.takedowns
    credited = bands = delivered = requested = 0
    after = before
    reason = "source_absent" if context is None else context.eligibility.reason
    if supported:
        if context.progress != progress:
            raise ValueError("Rival prefight history is stale")
        cap = compile_rival_capability(data)
        if cap != context.capability or not progress.history_known:
            raise ValueError("Rival capability/history mismatch")
        eligibility = context.eligibility
        participants = {u.uid: u for u in result.participants}
        provider = participants.get(eligibility.provider_uid)
        if (
            provider is None
            or provider.team != side
            or provider.is_summon
            or provider.star_level != eligibility.provider_star
        ):
            raise ValueError("Rival provider participant mismatch")
        expected = {entry[0]: entry for entry in context.cohort_signature}
        if any(
            uid not in participants
            or participants[uid].team != side
            or participants[uid].champion_id != entry[2]
            or participants[uid].star_level != entry[3]
            or participants[uid].is_summon != entry[4]
            for uid, entry in expected.items()
        ):
            raise ValueError("Rival prefight cohort participant mismatch")
        victim_identities = {}
        for identity in result.rival_victim_identities:
            if (
                not isinstance(identity, RivalVictimIdentity)
                or identity.victim_uid in victim_identities
            ):
                raise ValueError("Rival victim identity ledger invalid")
            victim_identities[identity.victim_uid] = identity
        seen = set()
        seen_victims = set()
        previous = 0
        for fact in result.rival_takedown_facts:
            if not isinstance(fact, RivalTakedownFact):
                raise ValueError("Rival fact type invalid")
            if type(fact.source_team) is not int or fact.source_team not in (0, 1):
                raise ValueError("Rival fact source side invalid")
            source = participants.get(fact.source_uid)
            if source is None or source.team != fact.source_team:
                raise ValueError("Rival fact source participant invalid")
            identity = RivalVictimIdentity(
                fact.victim_uid,
                fact.victim_team,
                fact.victim_champion_id,
                fact.victim_is_summon,
                fact.victim_trait_ids,
            )
            if (
                victim_identities.get(fact.victim_uid) != identity
                or fact.victim_uid in seen_victims
            ):
                raise ValueError(
                    "Rival victim identity or duplicate physical victim invalid"
                )
            seen_victims.add(fact.victim_uid)
            victim = participants.get(fact.victim_uid)
            if (
                any(
                    type(v) is not int
                    for v in (
                        fact.source_uid,
                        fact.source_team,
                        fact.victim_uid,
                        fact.victim_team,
                    )
                )
                or type(fact.death_ordinal) is not int
                or fact.death_ordinal <= previous
                or isinstance(fact.occurred_at, bool)
                or not isinstance(fact.occurred_at, (int, float))
                or not math.isfinite(fact.occurred_at)
                or fact.occurred_at < 0
                or round(fact.occurred_at, 4) > result.duration
                or (
                    fact.source_team == side
                    and fact.source_uid != eligibility.provider_uid
                )
                or fact.victim_team != 1 - fact.source_team
                or victim is None
                or victim.team != fact.victim_team
                or victim.champion_id != fact.victim_champion_id
                or fact.victim_is_summon is not False
                or victim.is_summon
                or not isinstance(fact.victim_trait_ids, tuple)
                or any(t not in data.traits for t in fact.victim_trait_ids)
                or tuple(sorted(set(fact.victim_trait_ids))) != fact.victim_trait_ids
                or (fact.source_uid, fact.victim_uid, fact.death_ordinal) in seen
            ):
                raise ValueError("Rival victim fact invalid")
            seen.add((fact.source_uid, fact.victim_uid, fact.death_ordinal))
            previous = fact.death_ordinal
            if fact.source_team != side:
                continue
            credited += cap.rival_credit if cap.trait_id in fact.victim_trait_ids else 1
        if intent.kind != "pve":
            credited *= context.stack_multiplier
        if owner_alive:
            after = before + credited
            bands = after // cap.interval - before // cap.interval
            requested = cap.gold_by_star[eligibility.provider_star - 1] * bands
            delivered = 0 if queue_gold else requested
            reason = "settled"
        else:
            reason = "owner_dead"
    next_progress = (
        RivalProgress(True, after) if supported and owner_alive else progress
    )
    receipt = RivalSettlementReceipt(
        intent.owner_id,
        intent.round_id,
        intent.kind,
        context.eligibility.provider_uid if context else None,
        context.eligibility.provider_star if context else None,
        supported,
        reason,
        before,
        credited,
        after,
        bands,
        requested,
        delivered,
        gold,
        gold + delivered,
        requested if queue_gold else 0,
    )
    return RivalSettlementPlan(next_progress, gold + delivered, receipt)


def publish_receipt(receipt):
    """Observation only; Match commits and consumes before calling this seam."""

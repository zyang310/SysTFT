"""Coven's Essence ritual from the 18.3/B source (doc 99 entry 161.80).

Sourced (``scripts/native_sources/coven.py`` pins every statement):

* Essence lives on the army's trait actor, so it persists across rounds.
* During a PvP combat, each enemy champion death grants ``EssencePerDeath``
  and a PvP loss grants ``EssencePerLoss``, both at the trait's ability
  level (tier index 1..4). PvE combat grants nothing.
* At planning start the armory level is the highest ``RitualThresholds``
  entry that the Essence reaches. It is offered when it is above the last
  level passed, or when it equals the forced level. Levels up to
  ``ChoiceLevels`` offer "cash out" or "pass". The forced level always
  cashes out.
* Pass remembers the level, so the next offer needs a higher level.
  Cash out pays that level's threshold out of Essence, resets the passed
  level and picks one row (uniform, null weight 1) of that level's table.

Projections (preregistered in ``runs/set18_batch_161_80/coven/``). They keep
the trait partial:

* P1: authored enemy death admission is bound for the deployed champion and
  fresh Elder Riftbeast identities. Unclassified summon tags remain unknown.
* P2: the player's choice defaults to ``cash_out_when_offered``.
* P3 and P4: Match pays the compiled loot program at planning start. The
  legacy standalone player hook retains the gold equivalent if there is no
  owned loot context. Some leaf grants still need their item-use programs.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from engine.trait_effects import register_player_trait

log = logging.getLogger(__name__)

TRAIT_ID = "DA_18_Coven"
NATIVE_KEY = "CovenNative"
ESSENCE_KEY = "coven_essence"
PASSED_KEY = "coven_passed_level"
RITUAL_AP_KEY = "coven_ritual_ap"
GOLD_EQUIVALENT = "gold_equivalent"
NATIVE_CONTENT = "native_content"

_FIELDS = {"Version", "TierThresholds", "EssencePerDeath", "EssencePerLoss", "EssenceRequiresPvP",
           "LossRoundResult", "RitualThresholds", "GoldValues", "ChoiceLevels",
           "ForcedCashoutLevel", "CashoutPick", "CashoutTables"}
_STRATEGIES = {"Normal", "All", "Unique", "Repeat"}
_warned: set[str] = set()


def _int_list(value, name, *, length=None):
    if (not isinstance(value, (list, tuple)) or not value
            or any(type(v) is not int or v < 0 for v in value)
            or (length is not None and len(value) != length)):
        raise ValueError(f"Coven native {name} must be non-negative integers")
    return tuple(value)


def validate_augment(augment):
    program = augment.params["CovenAugmentNative"]
    common = {"Mode", "ArmyTag", "DataIDs"}
    if program.get("DataIDs") != ["DA_18_Camille", "DA_18_Elise", "DA_18_Caitlyn"]:
        raise ValueError("Coven augment bench grants differ")
    if augment.id == "DA_18_CovenTraitAugment":
        if (set(program) != common | {"PassHeal"} or program["Mode"] != "HealOnPass"
                or program["ArmyTag"] != "Set18.Trait.Coven.HealAugmentActive" or program["PassHeal"] != 2):
            raise ValueError("Coven Acolyte source binding differs")
    elif augment.id == "DA_18_CovenTraitAugment_LootToAP":
        if (set(program) != common | {"CashoutAP"} or program["Mode"] != "LootToAP"
                or program["ArmyTag"] != "Set18.Trait.Coven.LootToAPAugmentActive"):
            raise ValueError("Dark Ritual source binding differs")
        _int_list(program["CashoutAP"], "Dark Ritual cashout AP", length=9)
    else:
        raise ValueError("unknown Coven augment variant")
    return program


def _owned_augments(player):
    return [validate_augment(augment) for augment in player.augments if "CovenAugmentNative" in augment.params]


def cashout_replaces_loot(player):
    return any(program["Mode"] == "LootToAP" for program in _owned_augments(player))


def award_augment_outcome(player, cashout):
    programs = _owned_augments(player)
    if cashout is None:
        healing = sum(program["PassHeal"] for program in programs if program["Mode"] == "HealOnPass")
        if healing:
            player.gain_hp(healing)
        return
    gained = sum(program["CashoutAP"][cashout.level - 1] for program in programs if program["Mode"] == "LootToAP")
    if gained:
        player.trait_progress[RITUAL_AP_KEY] = player.trait_progress.get(RITUAL_AP_KEY, 0) + gained


def owner_bonuses(player, unit, baseline):
    earned = player.trait_progress.get(RITUAL_AP_KEY, 0)
    if not earned or not cashout_replaces_loot(player):
        return baseline
    from engine.stats import StatBonuses
    from engine.traits import unit_traits

    if TRAIT_ID in unit_traits(unit):
        return baseline.merged_with(StatBonuses({"ability_power": earned}))
    return baseline


@dataclass(frozen=True)
class CovenRules:
    tiers: tuple[int, ...]
    per_death: tuple[int, ...]
    per_loss: tuple[int, ...]
    thresholds: tuple[int, ...]
    gold_values: tuple[int, ...]
    choice_levels: int
    forced_level: int
    tables: Mapping[str, tuple]

    def ability_level(self, breakpoint_count: int) -> int:
        if breakpoint_count not in self.tiers:
            raise ValueError(f"Coven breakpoint {breakpoint_count} is not a source tier {self.tiers}")
        return self.tiers.index(breakpoint_count) + 1


def parse_coven_native(native) -> CovenRules:
    if not isinstance(native, Mapping) or set(native) != _FIELDS or native["Version"] != 1:
        raise ValueError("Coven native fields differ")
    tiers = _int_list(native["TierThresholds"], "TierThresholds")
    per_death = _int_list(native["EssencePerDeath"], "EssencePerDeath", length=len(tiers))
    per_loss = _int_list(native["EssencePerLoss"], "EssencePerLoss", length=len(tiers))
    thresholds = _int_list(native["RitualThresholds"], "RitualThresholds")
    gold = _int_list(native["GoldValues"], "GoldValues", length=len(thresholds))
    if list(thresholds) != sorted(set(thresholds)) or thresholds[0] <= 0:
        raise ValueError("Coven ritual thresholds must be positive and strictly increasing")
    choice, forced = native["ChoiceLevels"], native["ForcedCashoutLevel"]
    if (type(choice) is not int or type(forced) is not int
            or not 0 < choice < forced == len(thresholds)):
        raise ValueError("Coven choice/forced levels differ")
    if (native["EssenceRequiresPvP"] is not True or native["LossRoundResult"] != 2
            or native["CashoutPick"] != {"strategy": "Normal", "count": 1, "null_weight": 1}):
        raise ValueError("Coven accrual/pick contract differs")
    tables = native["CashoutTables"]
    if not isinstance(tables, Mapping) or set(tables) != {str(lv) for lv in range(1, forced + 1)}:
        raise ValueError("Coven needs one cashout table per level")
    return CovenRules(tiers, per_death, per_loss, thresholds, gold, choice, forced,
                      {k: tuple(v) for k, v in tables.items()})


# --------------------------------------------------------------------------
# Player-persistent state (the trait actor's Stack / Stack4 attributes)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class CovenState:
    essence: int = 0
    passed_level: int = 0


def read_state(player) -> CovenState:
    progress = player.trait_progress
    return CovenState(int(progress.get(ESSENCE_KEY, 0.0)), int(progress.get(PASSED_KEY, 0.0)))


def write_state(player, state: CovenState) -> None:
    if state.essence < 0 or state.passed_level < 0:
        raise ValueError("Coven state cannot be negative")
    player.trait_progress[ESSENCE_KEY] = float(state.essence)
    player.trait_progress[PASSED_KEY] = float(state.passed_level)


# --------------------------------------------------------------------------
# Accrual
# --------------------------------------------------------------------------


def combat_essence(rules: CovenRules, ability_level: int, enemy_deaths: int, *,
                   lost: bool, is_pvp: bool) -> int:
    """GrantCovenStacksIfPVP: deaths and a loss count only in a PvP combat."""
    if not 1 <= ability_level <= len(rules.tiers) or enemy_deaths < 0:
        raise ValueError("Coven accrual arguments out of range")
    if not is_pvp:
        return 0
    index = ability_level - 1
    return rules.per_death[index] * enemy_deaths + (rules.per_loss[index] if lost else 0)


def count_enemy_champion_deaths(result, side: int) -> int:
    """Consume live enemy death admissions or the historical participant projection."""
    from engine.combat import EventKind

    if side not in (0, 1):
        raise ValueError("Coven side must be 0 or 1")
    live_counts = getattr(result, "coven_death_counts", None)
    if live_counts is not None:
        return live_counts[side]
    enemies = {p.uid for p in result.participants if p.team != side and not p.is_summon}
    return sum(1 for e in result.log.events if e.kind is EventKind.DEATH and e.actor in enemies)


def observe_deaths(sim):
    trait = sim.data.traits.get(TRAIT_ID)
    if trait is None or not trait.breakpoints:
        return None
    source = trait.breakpoints[0].params.get("CovenDeathNative")
    if source is None:
        return None
    from engine.combat_children import identity_for
    from engine.native_damage import tag_matches

    riftbeasts = frozenset(source["FreshRiftbeasts"])
    exclusion = source["ExclusionTag"]
    minimum = source["MinTacticianDamage"]
    counts = [0, 0]

    def record(simulator, unit):
        direct = simulator.data.champions.get(unit.champion.id) is unit.champion
        fresh_riftbeast = unit.champion.id in riftbeasts and getattr(unit, "elder_created_by", None) is not None
        verified_child = identity_for(simulator, unit) is not None
        ordinary = (direct and (not unit.is_summon or fresh_riftbeast)) or verified_child
        damage = getattr(unit, "native_tactician_damage", None)
        excluded = any(status.native_granted_tags and not status.expired
                       and tag_matches(status.native_granted_tags, exclusion) for status in unit.status_effects)
        if (damage is not None and damage >= minimum) or (ordinary and not excluded):
            counts[1 - unit.team] += 1

    sim._death_observers.append(record)
    return counts


def _active_params(player):
    from engine.traits import active_traits

    breakpoint_ = active_traits(player.board_units, player.data).get(TRAIT_ID)
    return None if breakpoint_ is None else (breakpoint_.count, breakpoint_.params)


def _rules(params) -> CovenRules | None:
    native = params.get(NATIVE_KEY) if isinstance(params, Mapping) else None
    if native is None:
        if NATIVE_KEY not in _warned:
            _warned.add(NATIVE_KEY)
            log.warning("trait %r has no %s params -- ritual disabled", TRAIT_ID, NATIVE_KEY)
        return None
    return parse_coven_native(native)


def settle_combat(player, result, side: int, *, is_pvp: bool) -> int:
    """Add one combat's Essence to the owner. Returns the amount granted.

    Call once per owner per combat, with the owner's fielded board unchanged
    since deployment (the native ability level is the tier during combat).
    A draw (``winner is None``) is not RoundResult 2 and grants no loss Essence.
    """
    active = _active_params(player)
    if active is None:
        return 0
    rules = _rules(active[1])
    if rules is None:
        return 0
    lost = result.winner is not None and result.winner != side
    gained = combat_essence(rules, rules.ability_level(active[0]),
                            count_enemy_champion_deaths(result, side), lost=lost, is_pvp=is_pvp)
    if gained:
        state = read_state(player)
        write_state(player, CovenState(state.essence + gained, state.passed_level))
    return gained


# --------------------------------------------------------------------------
# Ritual offer and resolution
# --------------------------------------------------------------------------


def armory_level(rules: CovenRules, essence: int) -> int:
    """Highest level whose ArmoryToPoint threshold the Essence reaches (0 if none)."""
    return sum(1 for t in rules.thresholds if essence >= t)


def offer_level(rules: CovenRules, state: CovenState) -> int | None:
    level = armory_level(rules, state.essence)
    if level > state.passed_level or (level and level == rules.forced_level):
        return level
    return None


@dataclass(frozen=True)
class CovenCashout:
    level: int
    cost: int
    gold_value: int


def resolve_offer(rules: CovenRules, state: CovenState, level: int, *,
                  cash_out: bool) -> tuple[CovenState, CovenCashout | None]:
    if offer_level(rules, state) != level:
        raise ValueError(f"Coven level {level} is not on offer for {state}")
    if level > rules.choice_levels:
        cash_out = True  # GrantAndTryActivateAbility(CashoutAbility): no Pass choice exists.
    if not cash_out:
        return CovenState(state.essence, level), None
    cost = rules.thresholds[level - 1]
    return (CovenState(state.essence - cost, 0),
            CovenCashout(level, cost, rules.gold_values[level - 1]))


ChoicePolicy = Callable[[int, CovenState, CovenRules], bool]


def cash_out_when_offered(level: int, state: CovenState, rules: CovenRules) -> bool:
    """Projection P2: the greedy branch of the player's choice."""
    return True


def planning_check(player, params, *, choose: ChoicePolicy = cash_out_when_offered,
                   delivery: str = GOLD_EQUIVALENT) -> CovenCashout | None:
    """One planning-start check (projection P3). Returns the cashout, if any."""
    if delivery not in (GOLD_EQUIVALENT, NATIVE_CONTENT):
        raise ValueError(f"unknown Coven delivery {delivery!r}")
    rules = _rules(params)
    if rules is None:
        return None
    state = read_state(player)
    level = offer_level(rules, state)
    if level is None:
        return None
    cash_out = level > rules.choice_levels or bool(choose(level, state, rules))
    new_state, cashout = resolve_offer(rules, state, level, cash_out=cash_out)
    award_augment_outcome(player, cashout)
    write_state(player, new_state)
    if cashout is not None and delivery == GOLD_EQUIVALENT and not cashout_replaces_loot(player):
        player.gold += cashout.gold_value  # Projection P4.
    return cashout


@register_player_trait(TRAIT_ID)
def coven_round_end(player, count: int, params) -> None:
    if "CovenLootNative" in params and player.native_loot_state is not None:
        return
    planning_check(player, params)


# --------------------------------------------------------------------------
# Source table inspection without live loot state
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class DeferredTable:
    """An external table pick (shared item/champion tables) left unresolved."""

    table: str
    strategy: str
    count: int
    filters: tuple


def select_cashout_content(rules: CovenRules, level: int, rng) -> tuple:
    """PickFromDataTable(level table, Normal, 1), expanded like native_loot.sample_table.

    Returns leaf identities (repeated per copy) and ``DeferredTable`` entries
    for tables outside the Coven packages.
    """
    from engine.native_loot import weighted_index

    if str(level) not in rules.tables:
        raise ValueError(f"Coven level {level} has no cashout table")
    if rng is None or not callable(getattr(rng, "randrange", None)):
        raise ValueError("explicit RNG required")
    output: list = []
    excluded: set[str] = set()

    def visit(rows, mode, number, depth):
        if depth >= 32 or mode not in _STRATEGIES:
            raise ValueError("Coven cashout table traversal differs")
        iterations = 1 if mode in ("All", "Repeat") else number
        for _ in range(iterations):
            candidates = [r for r in rows if r["data"] not in excluded]
            if mode == "All":
                chosen = candidates
            else:
                index = weighted_index([1] * len(candidates), rng.randrange(32768) / 32767)
                chosen = [] if index is None else [candidates[index]]
            for row in chosen:
                if row["kind"] == "table":
                    child_mode = "Unique" if mode == "Unique" and row["strategy"] != "All" else row["strategy"]
                    child_count = row["count"] * number if mode == "Repeat" else row["count"]
                    visit(row["rows"], child_mode, child_count, depth + 1)
                elif row["kind"] == "external_table":
                    child_count = row["count"] * number if mode == "Repeat" else row["count"]
                    output.append(DeferredTable(row["data"], row["strategy"], child_count,
                                                tuple(f["class"] for f in row["filters"])))
                else:
                    output.extend([row["data"]] * (number if mode == "Repeat" else 1))
                    if mode == "Unique":
                        excluded.add(row["data"])

    visit(rules.tables[str(level)], "Normal", 1, 0)
    return tuple(output)

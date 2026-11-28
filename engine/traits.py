"""Trait activation counting and bonus application (doc 03 sec 2.5).

Counting follows TFT's rule: a trait counts **distinct champions** fielded on
the board, not unit copies -- two Jinxes give one Sniper, not two -- and bench
units never count (doc 01 sec 6). Authored native contributions can weight an
identity above one (161.42). Emblems add their trait to the wearer's set before
counting.

Only the highest breakpoint met applies, not the sum of all tiers passed
(doc 01 sec 6). Because breakpoints are an explicit sorted list per trait,
irregular tiers (a trait active at exactly 1 unit, or at 3/5) work without
special-casing.

A breakpoint's ``params`` may set the reserved key ``targets``:

* ``"trait_members"`` (default) -- bonuses apply only to units that have the
  trait, matching most TFT traits.
* ``"team"`` -- bonuses apply to the whole board.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Iterable, Mapping, Sequence

from engine.items import emblem_trait_id
from engine.schema import GameData, TraitBreakpoint
from engine.stats import StatBonuses, bonuses_from_params, trait_stat_fallback

if TYPE_CHECKING:  # avoids a runtime import cycle (unit -> items/stats -> ...)
    from engine.unit import UnitInstance

log = logging.getLogger(__name__)

TARGETS_PARAM = "targets"
TARGETS_TEAM = "team"
TARGETS_TRAIT_MEMBERS = "trait_members"
_VALID_TARGETS = (TARGETS_TEAM, TARGETS_TRAIT_MEMBERS)


# Some raw numeric fields belong to mutually exclusive states, not an
# unconditional stat grant. Keep these traits unimplemented until their state
# exists; suppressing fallback must never manufacture a registered no-op.
TRAIT_STAT_FALLBACK_EXCLUSIONS: Mapping[str, str] = {
    "DA_18_Fae": (
        "Fae bonuses require owned cumulative attraction; raw per-Pixie stats "
        "are not unconditional grants (doc 99 entry 161.61)"
    ),
    "DA_AluneUniqueTrait18": (
        "Attuned requires combat-owned moon-phase state; its numeric bonuses "
        "are mutually exclusive (doc 99 entry 161.66)"
    ),
}


def trait_stat_fallback_allowed(trait_id: str) -> bool:
    """Only unimplemented, unconditional stat parameters may fall back."""
    from engine.trait_effects import is_trait_implemented

    return not is_trait_implemented(trait_id) and trait_id not in TRAIT_STAT_FALLBACK_EXCLUSIONS


def unit_traits(unit: "UnitInstance") -> frozenset[str]:
    """A unit's innate, emblem and persistent granted traits."""
    granted = {
        trait_id
        for item in unit.items
        if (trait_id := emblem_trait_id(item)) is not None
    }
    return frozenset(unit.champion.traits) | granted | frozenset(getattr(unit, "granted_traits", ()))


def used_team_slots(units: Iterable["UnitInstance"]) -> int:
    """Capacity used by physical bodies, including duplicate champions (161.42)."""
    return sum(unit.champion.team_slots for unit in units)


def trait_counts(units: Iterable["UnitInstance"]) -> dict[str, int]:
    """Sum each distinct champion's greatest declared contribution per trait.

    Alternate forms share the source champion's identity. Combat-only summons
    never add an army member. Authored native contributions may exceed one. An emblem supplies ordinary membership; it never adds a second
    contribution to a trait already native to its holder (161.42).
    """
    champions_by_trait: dict[str, dict[str, int]] = {}
    for unit in units:
        if getattr(unit, "is_summon", False):
            continue
        for trait_id in unit_traits(unit):
            contribution = unit.champion.trait_contributions.get(trait_id, 1)
            champions = champions_by_trait.setdefault(trait_id, {})
            identity = getattr(unit.champion, "pool_id", unit.champion.id)
            champions[identity] = max(champions.get(identity, 0), contribution)
    return {trait_id: sum(champs.values()) for trait_id, champs in champions_by_trait.items()}


def active_traits(
    units: Sequence["UnitInstance"], data: GameData
) -> dict[str, TraitBreakpoint]:
    """The active breakpoint per trait for a fielded board.

    Traits present but below their lowest breakpoint are omitted entirely.
    """
    active: dict[str, TraitBreakpoint] = {}
    for trait_id, count in trait_counts(units).items():
        trait = data.traits.get(trait_id)
        if trait is None:
            log.warning(
                "trait %r is not present in the loaded trait data -- ignoring it",
                trait_id,
            )
            continue
        breakpoint_ = trait.active_breakpoint(count)
        if breakpoint_ is not None:
            active[trait_id] = breakpoint_
    return active


def _applies_to(
    breakpoint_: TraitBreakpoint, trait_id: str, unit: "UnitInstance"
) -> bool:
    targets = breakpoint_.params.get(TARGETS_PARAM, TARGETS_TRAIT_MEMBERS)
    if targets not in _VALID_TARGETS:
        log.warning(
            "trait %r breakpoint %d has unknown targets=%r; treating it as %r",
            trait_id,
            breakpoint_.count,
            targets,
            TARGETS_TRAIT_MEMBERS,
        )
        targets = TARGETS_TRAIT_MEMBERS
    if targets == TARGETS_TEAM:
        return True
    return trait_id in unit_traits(unit)


def trait_bonuses_for(
    unit: "UnitInstance", active: Mapping[str, TraitBreakpoint]
) -> StatBonuses:
    """The stat bonuses ``unit`` receives from the board's active traits.

    Params are read twice over, by two different name conventions, and only one
    of them ever fires for a given trait (doc 99 entry 152):

    * ``bonuses_from_params`` matches our schema names, for a trait whose data
      was written against them.
    * ``trait_stat_fallback`` matches **Riot's** names (``AS``,
      ``BonusHealth``), because `normalise_trait` deliberately does not rename
      -- a trait's magnitudes belong to its behaviour hook, which reads them
      via ``ctx.number``. This is the doc 02 sec 2 promise that an
      unimplemented entry still delivers its stat half.

    The fallback is **skipped for implemented traits**, whose hook already
    spends those params; applying both would grant every Set 17 trait its stats
    twice. Conditional fields are also excluded where the prerequisite state
    is not modelled (doc 99 entry 161.18); missing phase state is not evidence
    that either phase's bonus should be active.
    """
    bonuses = StatBonuses()
    for trait_id, breakpoint_ in active.items():
        if not _applies_to(breakpoint_, trait_id, unit):
            continue
        bonuses = bonuses.merged_with(bonuses_from_params(breakpoint_.params))
        if trait_stat_fallback_allowed(trait_id):
            bonuses = bonuses.merged_with(trait_stat_fallback(breakpoint_.params))
    return bonuses


class TraitState:
    """Active traits for one board, with per-unit bonuses computed once.

    Traits are fixed for the duration of a combat (units do not gain or lose
    traits mid-fight in v1), so this is built at combat start and reused.
    """

    def __init__(self, units: Sequence["UnitInstance"], data: GameData) -> None:
        self.data = data
        self.active: dict[str, TraitBreakpoint] = active_traits(units, data)
        self.counts: dict[str, int] = trait_counts(units)
        self._by_unit: dict[int, StatBonuses] = {
            id(unit): trait_bonuses_for(unit, self.active) for unit in units
        }

    def bonuses_for(self, unit: "UnitInstance") -> StatBonuses:
        cached = self._by_unit.get(id(unit))
        if cached is None:
            # A unit not present at construction (e.g. a summon) still gets
            # team-wide bonuses computed on demand.
            cached = trait_bonuses_for(unit, self.active)
            self._by_unit[id(unit)] = cached
        return cached

    def tier_of(self, trait_id: str) -> int:
        """The active breakpoint count for ``trait_id``, or 0 if inactive."""
        breakpoint_ = self.active.get(trait_id)
        return breakpoint_.count if breakpoint_ else 0

    def __repr__(self) -> str:
        parts = ", ".join(
            f"{tid} {bp.count}/{self.counts[tid]}"
            for tid, bp in sorted(self.active.items())
        )
        return f"TraitState({parts})"

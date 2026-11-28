"""Avatar (DA_18_LuxUniqueTrait): Lux's origin-form state machine (doc 99 entry 161.80).

Native 18.3/B ``GA_LuxUniqueTrait18`` has no combat effect. It keeps one
per-player ``ChosenTrait`` and a record of which origin each Lux shop slot
was rolled to, and converts Lux data assets between ``DA_Lux18_Base`` and the
nine form assets in ``TraitMap``. "Counted twice" is not behaviour here: each
form asset authors ``TraitContributions {origin: 2, Avatar: 1}``, which reaches
trait counting through ``ChampionDef.trait_contributions``.

Every structural fact comes from the compiled ``AvatarNative`` namespace
(``scripts/native_sources/avatar.py``). This module mutates only the state it
is handed: champion ids in a shop-slot list and the returned army identity.
Pool accounting, unit replacement and event wiring are the caller's
(runs/set18_batch_161_80/avatar/NOTES.md, projections P1-P6).
"""
from __future__ import annotations

import random
from collections.abc import Iterable, Mapping, MutableSequence
from dataclasses import dataclass, field, replace

NAMESPACE = "AvatarNative"
TRAIT = "DA_18_LuxUniqueTrait"


class AvatarError(ValueError):
    pass


@dataclass(frozen=True)
class AvatarProgram:
    trait: str
    base: str
    shop_slots: int
    trait_map: tuple[tuple[str, str], ...]  # (origin trait, form champion id), source order

    @classmethod
    def from_params(cls, params: Mapping) -> AvatarProgram:
        body = params.get(NAMESPACE, params)
        if body.get("version") != 1 or body.get("trait") != TRAIT:
            raise AvatarError("AvatarNative namespace missing or of an unknown version")
        pairs = tuple((str(origin), str(form)) for origin, form in body["trait_map"])
        origins = [origin for origin, _ in pairs]
        forms = [form for _, form in pairs]
        if not pairs or len(set(origins)) != len(pairs) or len(set(forms)) != len(pairs):
            raise AvatarError("TraitMap must map distinct origins to distinct forms")
        if body["base"] in forms:
            raise AvatarError("the base Lux cannot also be a form")
        for form, row in body["forms"].items():
            if dict(row["trait_contributions"]).get(TRAIT) != 1 or (row["origin"], form) not in pairs:
                raise AvatarError(f"form {form!r} disagrees with TraitMap")
        slots = body["shop_slots"]
        if isinstance(slots, bool) or not isinstance(slots, int) or slots <= 0:
            raise AvatarError("shop_slots must be a positive integer")
        return cls(trait=body["trait"], base=body["base"], shop_slots=slots, trait_map=pairs)

    @property
    def forms(self) -> tuple[str, ...]:
        return tuple(form for _, form in self.trait_map)

    def is_avatar(self, champion_id: str | None) -> bool:
        return champion_id == self.base or champion_id in self.forms

    def form_for(self, origin: str) -> str:
        for key, form in self.trait_map:
            if key == origin:
                return form
        raise AvatarError(f"{origin!r} is not an Avatar origin")

    def origin_of(self, champion_id: str) -> str | None:
        """``GetTraitByActorData``: the form's origin; None for the base (or any non-form)."""
        for origin, form in self.trait_map:
            if form == champion_id:
                return origin
        return None

    def pool_identity(self, champion_id: str) -> str:
        """Projection P3: a form takes and returns its base's pool copies."""
        return self.base if champion_id in self.forms else champion_id


@dataclass
class AvatarState:
    """Per-player ``ChosenTrait`` and ``ShopIndexesWithLux`` (slot -> origin)."""

    chosen: str | None = None
    shop_origins: dict[int, str] = field(default_factory=dict)


class AvatarController:
    def __init__(self, program: AvatarProgram, state: AvatarState | None = None) -> None:
        self.program = program
        self.state = state if state is not None else AvatarState()

    # -- RollLuxTrait / SetChosenLux / SetShopToChosenTrait ---------------
    def roll(self, rng: random.Random) -> str:
        if self.state.chosen is not None:
            return self.state.chosen
        taken = set(self.state.shop_origins.values())
        possible = [origin for origin, _ in self.program.trait_map if origin not in taken]
        if not possible:
            # Native Array_Random would return no trait; what follows is unsourced.
            raise AvatarError("every Avatar origin is already recorded in the shop")
        return rng.choice(possible)

    def _choose(self, origin: str) -> None:
        self.program.form_for(origin)
        self.state.chosen = origin

    def set_shop_to_chosen(self, shop: MutableSequence[str | None]) -> None:
        if self.state.chosen is None:
            raise AvatarError("SetShopToChosenTrait needs a chosen trait")
        form = self.program.form_for(self.state.chosen)
        for index in range(min(self.program.shop_slots, len(shop))):
            current = shop[index]
            if not self.program.is_avatar(current) or current == form:
                continue
            shop[index] = form
            if index in self.state.shop_origins:
                self.state.shop_origins[index] = self.state.chosen

    # -- shop events --------------------------------------------------------
    def shop_slot_changed(
        self, shop: MutableSequence[str | None], index: int, rng: random.Random
    ) -> None:
        """``OnShopSlotChanged``: ``shop[index]`` already holds the slot's new champion (or None).

        A recorded slot that becomes empty is a purchase. Projection P6: a full
        refresh is reported slot by slot, ascending, after every slot changed.
        """
        new = shop[index]
        if index in self.state.shop_origins:
            if new is None:
                if self.state.chosen is None:
                    self._choose(self.state.shop_origins[index])
                self.set_shop_to_chosen(shop)
            del self.state.shop_origins[index]
        if new == self.program.base:
            origin = self.roll(rng)
            shop[index] = self.program.form_for(origin)
            self.state.shop_origins[index] = origin

    def shop_refreshed(self, shop: MutableSequence[str | None], rng: random.Random) -> None:
        for index in range(min(self.program.shop_slots, len(shop))):
            if shop[index] is None:
                # A refresh can leave a tier exhausted. Only a purchase picks an origin.
                self.state.shop_origins.pop(index, None)
            else:
                self.shop_slot_changed(shop, index, rng)

    # -- army events (bench + board, projection P4) ------------------------
    def army_added(
        self, champion_id: str, shop: MutableSequence[str | None], rng: random.Random
    ) -> str:
        """``HandleLuxAddedToArmy``: returns the identity the added unit must have."""
        if not self.program.is_avatar(champion_id):
            return champion_id
        if self.state.chosen is None:
            if champion_id != self.program.base:
                self._choose(self.program.origin_of(champion_id))
                self.set_shop_to_chosen(shop)
                return champion_id
            self._choose(self.roll(rng))
        form = self.program.form_for(self.state.chosen)
        self.set_shop_to_chosen(shop)
        return form

    def army_removed(self, champion_id: str, remaining_army: Iterable[str]) -> None:
        """``HandleLuxRemovedFromArmy``; ``remaining_army`` excludes the removed unit (P2)."""
        if not self.program.is_avatar(champion_id):
            return
        origin = self.program.origin_of(champion_id)
        if any(
            self.program.is_avatar(other) and self.program.origin_of(other) == origin
            for other in remaining_army
        ):
            return
        self.state.chosen = None

    def activate(
        self, army: Iterable[str], shop: MutableSequence[str | None], rng: random.Random
    ) -> list[str]:
        """``K2_ActivateAbility``: conform every Avatar unit already in the army (P1)."""
        return [self.army_added(champion_id, shop, rng) for champion_id in army]


def program_for(data) -> AvatarProgram | None:
    trait = data.traits.get(TRAIT) if data is not None else None
    if trait and trait.breakpoints and NAMESPACE in trait.breakpoints[0].params:
        return AvatarProgram.from_params(trait.breakpoints[0].params)
    return None


def chosen_origin(program: AvatarProgram, units) -> str | None:
    return next((origin for unit in units if (origin := program.origin_of(unit.champion.id))), None)


def _offer_ids(offers):
    return [offer.champion_id if offer is not None else None for offer in offers]


def _replace_offer_ids(offers, identities):
    return tuple(replace(offer, champion_id=identity) if offer is not None and offer.champion_id != identity
                 else offer for offer, identity in zip(offers, identities, strict=True))


def _controller(program, origin, offers):
    state = AvatarState(origin, {index: form_origin for index, champion_id in enumerate(_offer_ids(offers))
                                 if (form_origin := program.origin_of(champion_id)) is not None})
    return AvatarController(program, state)


def refreshed_offers(data, prior_offers, offers, rng, *, origin=None):
    program = program_for(data)
    if program is None or all(offer is None or offer.champion_id != program.base for offer in offers):
        return offers
    slots = _offer_ids(offers)
    _controller(program, origin, prior_offers).shop_refreshed(slots, rng)
    return _replace_offer_ids(offers, slots)


def army_admission(program, champion_id, origin, offers, rng):
    slots = _offer_ids(offers)
    new_id = _controller(program, origin, offers).army_added(champion_id, slots, rng)
    return new_id, _replace_offer_ids(offers, slots)

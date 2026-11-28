"""The shared champion pool and per-player shop rolls (doc 01 sec 5, doc 03 sec 2.8).

One :class:`SharedPool` is owned by the whole lobby: copies are removed when
bought and returned when a unit is sold or its owner is eliminated
(doc 01 sec 7). Shop odds and pool sizes both come from ``config.json``, so a
future set's different tables are a data change rather than a code change.

All randomness is drawn from a caller-supplied ``random.Random`` so rolls are
reproducible under a fixed seed, exactly like combat.
"""

from __future__ import annotations

import random
from collections.abc import MutableSequence
from dataclasses import dataclass
from typing import Iterable, Mapping

from engine.schema import ChampionDef, GameConfig, GameData


class ShopError(ValueError):
    """Raised on an illegal pool or shop operation."""


class SharedPool:
    """Remaining copies of every champion, shared across all 8 players."""

    def __init__(self, data: GameData) -> None:
        self.data = data
        self.config = data.config
        self._remaining: dict[str, int] = {
            champ.id: data.config.pool_sizes[champ.cost]
            for champ in data.champions.values()
            if champ.pool_parent is None
        }
        self._by_cost: dict[int, tuple[str, ...]] = {}
        for identity in self._remaining:
            self._by_cost.setdefault(data.champions[identity].cost, ())
        for cost in self._by_cost:
            self._by_cost[cost] = tuple(
                sorted(identity for identity in self._remaining if data.champions[identity].cost == cost)
            )

    # -- inspection -------------------------------------------------------

    def remaining(self, champion_id: str) -> int:
        try:
            return self._remaining[self.data.champions[champion_id].pool_id]
        except KeyError:
            raise ShopError(f"unknown champion id {champion_id!r}") from None

    def available_in_tier(self, cost: int) -> list[str]:
        """Champion ids of ``cost`` that still have at least one copy left."""
        return [cid for cid in self._by_cost.get(cost, ()) if self._remaining[cid] > 0]

    def copies_in_tier(self, cost: int) -> int:
        return sum(self._remaining[cid] for cid in self._by_cost.get(cost, ()))

    @property
    def total_remaining(self) -> int:
        return sum(self._remaining.values())

    def snapshot(self) -> dict[str, int]:
        return dict(self._remaining)

    def detached(self) -> SharedPool:
        """Copy reservations without creating owners, rewards, or random draws."""
        other = object.__new__(SharedPool)
        other.data, other.config = self.data, self.config
        other._by_cost = self._by_cost
        other._remaining = self.snapshot()
        return other

    def replace_snapshot(self, counts: Mapping[str, int]) -> None:
        """Validate an entire detached reservation result before committing."""
        if set(counts) != set(self._remaining):
            raise ShopError("pool snapshot identities differ")
        copied = dict(counts)
        for cid, count in copied.items():
            cap = self.config.pool_sizes[self.data.champions[cid].cost]
            if isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= cap:
                raise ShopError("pool snapshot count is outside its source capacity")
        self._remaining = copied

    # -- mutation ---------------------------------------------------------

    def take(self, champion_id: str, count: int = 1) -> None:
        """Remove copies from the pool (a purchase)."""
        remaining = self.remaining(champion_id)
        if count > remaining:
            raise ShopError(
                f"cannot take {count} copies of {champion_id!r}; only {remaining} left"
            )
        self._remaining[self.data.champions[champion_id].pool_id] -= count

    def return_to_pool(self, champion_id: str, count: int = 1) -> None:
        """Return copies (a sale, or an eliminated player's board and bench)."""
        if count < 0:
            raise ShopError(f"cannot return a negative count: {count}")
        cap = self.config.pool_sizes[self.data.champions[champion_id].cost]
        current = self.remaining(champion_id)
        if current + count > cap:
            raise ShopError(
                f"returning {count} copies of {champion_id!r} would exceed the "
                f"pool size of {cap} (currently {current})"
            )
        self._remaining[self.data.champions[champion_id].pool_id] += count

    # -- drawing ----------------------------------------------------------

    def draw(self, cost: int, rng: random.Random, *, native_trait: str | None = None) -> str | None:
        """Draw one champion of ``cost``, removing it from the pool.

        Returns ``None`` when the tier is exhausted -- a real possibility late
        in a game where a tier has been bought out, and the caller's cue to
        leave the shop slot empty.
        """
        available = self.available_in_tier(cost)
        if native_trait is not None:
            available = [cid for cid in available if native_trait in self.data.champions[cid].traits]
        if not available:
            return None
        if self.config.shop_draw_weighting == "by_copies":
            weights = [self._remaining[cid] for cid in available]
            champion_id = rng.choices(available, weights=weights, k=1)[0]
        else:
            champion_id = rng.choice(available)
        self.take(champion_id)
        return champion_id

    def draw_offer(self, cost, rng, *, star_level=1, native_trait=None):
        from engine.shop_offers import ShopOffer, offer_copies

        count = offer_copies(ShopOffer("", star_level))
        if star_level == 1:
            cid = (
                self.draw(cost, rng)
                if native_trait is None
                else self.draw(cost, rng, native_trait=native_trait)
            )
            return None if cid is None else ShopOffer(cid, 1)
        available = [
            cid for cid in self._by_cost.get(cost, ()) if self.remaining(cid) >= count
        ]
        if native_trait is not None:
            available = [
                cid
                for cid in available
                if native_trait in self.data.champions[cid].traits
            ]
        if not available:
            return None
        if self.config.shop_draw_weighting == "by_copies":
            cid = rng.choices(
                available, weights=[self.remaining(x) for x in available], k=1
            )[0]
        else:
            cid = rng.choice(available)
        self.take(cid, count)
        return ShopOffer(cid, star_level)


# --- rolling -------------------------------------------------------------


def roll_cost_tier(config: GameConfig, level: int, rng: random.Random) -> int:
    """Roll one slot's cost tier from the level's odds row (doc 01 sec 5)."""
    odds = config.shop_odds_for_level(level)
    tiers = sorted(config.pool_sizes)
    if len(odds) != len(tiers):
        raise ShopError(
            f"shop odds row for level {level} has {len(odds)} entries but "
            f"there are {len(tiers)} cost tiers"
        )
    roll = rng.random()
    cumulative = 0.0
    for tier, probability in zip(tiers, odds, strict=True):
        cumulative += probability
        if roll < cumulative:
            return tier
    # Only reachable through floating-point drift at the very top of the range.
    return tiers[-1]


def roll_shop(
    config: GameConfig, level: int, pool: SharedPool, rng: random.Random,
    *, native_trait: str | None = None,
) -> list[str | None]:
    """Roll a full shop: each slot picks its tier independently, then a champion.

    A slot whose rolled tier is exhausted comes back empty (``None``) rather
    than silently falling back to another tier.
    """
    slots: list[str | None] = []
    for _ in range(config.shop_slots):
        tier = roll_cost_tier(config, level, rng)
        slots.append(pool.draw(tier, rng) if native_trait is None else pool.draw(tier, rng, native_trait=native_trait))
    return slots


# --- per-player shop state -----------------------------------------------


_REFRESH_KEY = object()


class _RefreshSeal:
    __slots__ = ("payload",)

    def __init__(self, payload, key):
        if key is not _REFRESH_KEY:
            raise ShopError("prepared refresh seal is internal")
        object.__setattr__(self, "payload", payload)

    def __setattr__(self, name, value):
        raise AttributeError("prepared refresh seal is immutable")


@dataclass(frozen=True)
class PreparedShopRefresh:
    expected: tuple
    new_slots: tuple[str | None, ...]
    new_pool: tuple[tuple[str, int], ...]
    new_rng: tuple
    new_state: object
    seal: object = None
    new_offers: tuple = ()
    new_guarantee: object = None
    guarantee_receipt: object = None


def _prepared_shop_refresh(
    expected,
    slots,
    pool,
    rng,
    state,
    *,
    offers=None,
    guarantee_state=None,
    guarantee_receipt=None,
):
    from engine.shop_offers import ShopOffer

    offers = (
        tuple(None if x is None else ShopOffer(x) for x in slots)
        if offers is None
        else tuple(offers)
    )
    payload = (
        expected,
        slots,
        pool,
        rng,
        state,
        offers,
        guarantee_state,
        guarantee_receipt,
    )
    return PreparedShopRefresh(
        expected,
        slots,
        pool,
        rng,
        state,
        _RefreshSeal(payload, _REFRESH_KEY),
        offers,
        guarantee_state,
        guarantee_receipt,
    )


class _SlotIds(MutableSequence):
    """Legacy ID writes reset only the metadata of the positions written."""

    def __init__(self, owner):
        self.owner = owner

    def __len__(self):
        return len(self.owner._offers)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [
                None if x is None else x.champion_id for x in self.owner._offers[index]
            ]
        x = self.owner._offers[index]
        return None if x is None else x.champion_id

    def __setitem__(self, index, value):
        from engine.shop_offers import ShopOffer

        result = list(self.owner._offers)
        if isinstance(index, slice):
            result[index] = [None if x is None else ShopOffer(x) for x in value]
        else:
            result[index] = None if value is None else ShopOffer(value)
        self.owner._offers = tuple(result)

    def __delitem__(self, index):
        result = list(self.owner._offers)
        del result[index]
        self.owner._offers = tuple(result)

    def insert(self, index, value):
        from engine.shop_offers import ShopOffer

        result = list(self.owner._offers)
        result.insert(index, None if value is None else ShopOffer(value))
        self.owner._offers = tuple(result)

    def __eq__(self, other):
        try:
            return list(self) == list(other)
        except TypeError:
            return False

    def __repr__(self):
        return repr(list(self))

    def copy(self):
        return list(self)


class Shop:
    """Reserved typed offers, with an ID-only compatibility facade."""

    def __init__(self, config, slots=None, data=None, revision=0, wisp_state=None):
        from engine import wisps
        from engine.shop_offers import fresh_shop_guarantee_state

        self.config, self.data, self.revision = config, data, revision
        self._offers = ()
        self._slots_view = _SlotIds(self)
        self.slots = slots or [None] * config.shop_slots
        self.wisp_state = (
            wisps.fresh_wisp_state(data) if wisp_state is None else wisp_state
        )
        self.guarantee_state = fresh_shop_guarantee_state(data)
        self._restore_epoch = object()

    @property
    def slots(self):
        return self._slots_view

    @slots.setter
    def slots(self, values):
        from engine.shop_offers import ShopOffer

        if values is self._slots_view:
            return
        self._offers = tuple(None if cid is None else ShopOffer(cid) for cid in values)

    @property
    def offers(self):
        return self._offers

    def restore_state(
        self, slots, *, revision, wisp_state, offers=None, guarantee_state=None
    ):
        from engine import wisps
        from engine.shop_offers import (
            ShopOffer,
            fresh_shop_guarantee_state,
            validate_shop_guarantee_state,
            validate_shop_offers,
        )

        copied = (
            tuple(None if cid is None else ShopOffer(cid) for cid in slots)
            if offers is None
            else tuple(offers)
        )
        if type(revision) is not int or revision < 0:
            raise ShopError("invalid restored shop revision")
        if self.data is not None:
            wisps.validate_wisp_state(
                self.data, wisp_state, shop_revision=revision, slots=slots
            )
            # Catalog-absent legacy fixture slots intentionally remain permissive.
            from engine.shop_offers import compile_shop_offer_capabilities

            if compile_shop_offer_capabilities(self.data).enabled:
                validate_shop_offers(self.data, copied, slots=slots)
        state = (
            fresh_shop_guarantee_state(self.data)
            if guarantee_state is None
            else guarantee_state
        )
        validate_shop_guarantee_state(self.data, state)
        self._offers, self.revision, self.wisp_state = copied, revision, wisp_state
        self.guarantee_state = state
        self._restore_epoch = object()

    def prepare_refresh(
        self,
        pool,
        rng,
        *,
        level=None,
        fixed_tier=None,
        native_trait=None,
        offer_star_level=1,
        avatar_origin=None,
    ):
        from engine import wisps
        from engine.set18_avatar import refreshed_offers
        from engine.shop_offers import (
            offer_copies,
            prepare_search_party_transform,
            validate_shop_refresh_facts,
        )

        validate_shop_refresh_facts(self)
        wisps.before_shop_refresh(self)
        if self.data is not None and pool.data is not self.data:
            raise ShopError("shop pool and owner data differ")
        if fixed_tier is not None and (
            type(fixed_tier) is not int or fixed_tier not in self.config.pool_sizes
        ):
            raise ShopError("invalid fixed shop tier")
        expected = self.refresh_fingerprint(pool, rng)
        prepared_pool, prepared_rng = pool.detached(), random.Random()
        prepared_rng.setstate(rng.getstate())
        for offer in self.offers:
            if offer is not None:
                prepared_pool.return_to_pool(offer.champion_id, offer_copies(offer))
        offers = []
        for _ in range(self.config.shop_slots):
            tier = (
                roll_cost_tier(self.config, level, prepared_rng)
                if fixed_tier is None
                else fixed_tier
            )
            offers.append(
                prepared_pool.draw_offer(
                    tier,
                    prepared_rng,
                    star_level=offer_star_level,
                    native_trait=native_trait,
                )
            )
        transformed = prepare_search_party_transform(
            self.data or pool.data,
            offers,
            prepared_pool,
            prepared_rng,
            self.guarantee_state,
            native_trait=native_trait,
            revision_before=self.revision,
        )
        prepared_rng.setstate(transformed.rng)
        offers = refreshed_offers(
            self.data or pool.data, self.offers, transformed.offers, prepared_rng, origin=avatar_origin
        )
        ids = tuple(None if x is None else x.champion_id for x in offers)
        return _prepared_shop_refresh(
            expected,
            ids,
            transformed.pool,
            prepared_rng.getstate(),
            wisps.refreshed_wisp_state(self.wisp_state),
            offers=offers,
            guarantee_state=self.guarantee_state,
            guarantee_receipt=transformed.receipt,
        )

    def refresh_fingerprint(self, pool, rng):
        return (
            id(self),
            id(pool),
            id(rng),
            self.offers,
            self.revision,
            self.wisp_state,
            self.guarantee_state,
            self._restore_epoch,
            tuple(sorted(pool.snapshot().items())),
            rng.getstate(),
        )

    def commit_refresh(self, prepared, pool, rng, *, publish=True):
        from engine import shop_offers, wisps

        if (
            not isinstance(prepared, PreparedShopRefresh)
            or self.refresh_fingerprint(pool, rng) != prepared.expected
        ):
            raise ShopError("stale prepared shop refresh")
        payload = (
            prepared.expected,
            prepared.new_slots,
            prepared.new_pool,
            prepared.new_rng,
            prepared.new_state,
            prepared.new_offers,
            prepared.new_guarantee,
            prepared.guarantee_receipt,
        )
        if (
            not isinstance(prepared.seal, _RefreshSeal)
            or prepared.seal.payload != payload
        ):
            raise ShopError("changed prepared shop refresh payload")
        check_pool, check_rng = pool.detached(), random.Random()
        check_pool.replace_snapshot(dict(prepared.new_pool))
        check_rng.setstate(prepared.new_rng)
        if self.data is not None:
            wisps.validate_wisp_state(
                self.data,
                prepared.new_state,
                shop_revision=self.revision + 1,
                slots=prepared.new_slots,
            )
            shop_offers.validate_shop_offers(
                self.data, prepared.new_offers, slots=prepared.new_slots
            )
        guarantee = (
            self.guarantee_state
            if prepared.new_guarantee is None
            else prepared.new_guarantee
        )
        shop_offers.validate_shop_guarantee_state(self.data, guarantee)
        pool._remaining = check_pool.snapshot()
        rng.setstate(check_rng.getstate())
        self._offers, self.wisp_state, self.guarantee_state = (
            prepared.new_offers,
            prepared.new_state,
            guarantee,
        )
        self.revision += 1
        if publish and prepared.guarantee_receipt is not None:
            shop_offers.publish_search_party_receipt(prepared.guarantee_receipt)
        return list(self.slots)

    def roll(self, level, pool, rng, *, avatar_origin=None):
        return self.commit_refresh(
            self.prepare_refresh(pool, rng, level=level, avatar_origin=avatar_origin), pool, rng
        )

    def discard(self, pool):
        from engine import wisps
        from engine.shop_offers import offer_copies

        wisps.before_shop_refresh(self)
        prepared = pool.detached()
        for offer in self.offers:
            if offer is not None:
                prepared.return_to_pool(offer.champion_id, offer_copies(offer))
        pool._remaining = prepared.snapshot()
        self._offers = (None,) * self.config.shop_slots
        self.revision += 1
        self.wisp_state = wisps.refreshed_wisp_state(self.wisp_state)

    def assert_champion_slot(self, index):
        if self.wisp_state.offer is not None and index == len(self.slots)-1:
            raise ShopError("rightmost shop slot is covered by a Wisp")
        if self.wisp_state.hidden_reservation == 'unknown' and index == len(self.slots)-1:
            raise ShopError("rightmost hidden Wisp reservation is unknown")

    def offer_at(self, index):
        from engine.shop_offers import ShopOffer, validate_shop_offers

        if not 0 <= index < len(self.offers):
            raise ShopError("shop slot out of range")
        self.assert_champion_slot(index)
        offer = self.offers[index]
        if not isinstance(offer, ShopOffer):
            raise ShopError("shop slot is empty or unknown")
        if self.data is not None:
            validate_shop_offers(self.data, self.offers)
        return offer

    def offer_price(self, index):
        from engine.shop_offers import offer_price

        return offer_price(self.data, self.offer_at(index))

    def offer_copies(self, index):
        from engine.shop_offers import offer_copies

        return offer_copies(self.offer_at(index))

    def take_offer(self, index):
        offer = self.offer_at(index)
        final = list(self.offers)
        final[index] = None
        self._offers = tuple(final)
        return offer

    def take_slot(self, index):
        offer = self.offer_at(index)
        if offer.star_level != 1:
            raise ShopError("starred offer requires typed acquisition")
        return self.take_offer(index).champion_id

    def peek(self, index):
        if not 0 <= index < len(self.slots):
            raise ShopError(
                f"shop slot {index} is out of range 0..{len(self.slots) - 1}"
            )
        return self.slots[index]

    def __len__(self):
        return len(self.offers)


def expected_tier_distribution(config: GameConfig, level: int) -> Mapping[int, float]:
    """The odds row as a ``{cost: probability}`` map. For tests and reporting."""
    tiers = sorted(config.pool_sizes)
    return dict(zip(tiers, config.shop_odds_for_level(level), strict=True))


def champions_of_cost(
    champions: Iterable[ChampionDef], cost: int
) -> tuple[ChampionDef, ...]:
    return tuple(c for c in champions if c.cost == cost)

"""A deterministic three-round environment for developing the harness."""

from copy import deepcopy
from dataclasses import asdict
from random import Random

from systft.env.base import ActResult, GameState, LegalAction, Offer, OfferChoice

_ROUNDS = ("1-1", "2-1", "2-2")
_AUGMENT_ROUND = "2-1"
_END_PLANNING = 0
_BUY = 3
_AUGMENTS = (
    OfferChoice(1, "Extra Gold", "Gain 4 gold."),
    OfferChoice(2, "Training", "Gain 4 XP."),
)
_ROUND_SECONDS = 30.0
_ROUND_ACTIONS = 50
_SHOP = (
    {"name": "Ashe", "cost": 1, "traits": ["Archer"]},
    {"name": "Braum", "cost": 2, "traits": ["Vanguard"]},
    {"name": "Lux", "cost": 3, "traits": ["Mage"]},
)


class MockEnvironment:
    """Run a seeded shop over fixed rounds, with a manually advanced clock."""

    def __init__(self) -> None:
        self.reset(0)

    def reset(self, seed: int) -> GameState:
        self._round_index = 0
        self._offer_picked = False
        self._actions_left = _ROUND_ACTIONS
        self._seconds_left = _ROUND_SECONDS
        self._rng = Random(seed)
        self._gold = 10
        self._xp = 0
        self._bench = []
        self._shop = self._rng.choice(_SHOP)
        return self.state()

    def advance(self, seconds: float) -> None:
        """Spend simulated time, including while a scripted agent thinks."""
        if seconds < 0:
            raise ValueError("cannot advance a clock by negative time")
        self._seconds_left = max(0.0, self._seconds_left - seconds)

    def state(self) -> GameState:
        offer = self.offers()
        return {
            "round": _ROUNDS[-1] if self.done else _ROUNDS[self._round_index],
            "seconds_left": self._seconds_left,
            "actions_left": self._actions_left,
            "hp": 100,
            "gold": self._gold,
            "level": 3,
            "xp": self._xp,
            "xp_to_next_level": 6 - self._xp,
            "streak": 0,
            "shop": [deepcopy(self._shop)],
            "bench": deepcopy(self._bench),
            "board": [],
            "item_bag": [],
            "active_traits": [],
            "opponents": [],
            "pending_offer": asdict(offer) if offer else None,
        }

    def legal_actions(self) -> list[LegalAction]:
        if self.done:
            return []
        offer = self.offers()
        if offer:
            return [(choice.index, f"Pick {choice.name}") for choice in offer.choices]
        actions = [(_END_PLANNING, "END_PLANNING")]
        if self._round_index and self._shop and self._gold >= self._shop["cost"]:
            actions.append((_BUY, f"Buy {self._shop['name']} ({self._shop['cost']}g)"))
        return actions

    def act(self, indices: list[int]) -> ActResult:
        if self.done:
            raise RuntimeError("the mock game is over")
        if not indices:
            raise ValueError("a batch needs at least one action")

        applied = 0
        phase_ended = illegal = late = False
        for index in indices:
            applied += 1
            if self._seconds_left <= 0:
                self._finish_round()
                phase_ended = late = True
                break
            if index not in dict(self.legal_actions()):
                illegal = True
                break
            if index == _END_PLANNING:
                self._finish_round()
                phase_ended = True
                break
            if index == _BUY:
                self._gold -= self._shop["cost"]
                self._bench.append({
                    "name": self._shop["name"], "star_level": 1, "items": [], "hex": None
                })
                self._shop = None
            else:
                self._pick(index)
            self._actions_left -= 1
            self.advance(0.5)
            if not self._actions_left or not self._seconds_left:
                self._finish_round()
                phase_ended = True
                break

        return ActResult(
            applied=applied,
            dropped=indices[applied:],
            illegal=illegal,
            late=late,
            phase_ended=phase_ended,
            game_over=self.done,
            placement=1 if self.done else None,
        )

    def offers(self) -> Offer | None:
        if (
            not self.done
            and _ROUNDS[self._round_index] == _AUGMENT_ROUND
            and not self._offer_picked
        ):
            return Offer("augment", list(_AUGMENTS))
        return None

    def close_round(self) -> ActResult:
        self._seconds_left = 0.0
        return self.act([_END_PLANNING])

    @property
    def done(self) -> bool:
        return self._round_index == len(_ROUNDS)

    def _pick(self, index: int) -> None:
        self._offer_picked = True
        if index == _AUGMENTS[0].index:
            self._gold += 4
        else:
            self._xp += 4

    def _finish_round(self) -> None:
        if self.done:
            raise RuntimeError("the mock game is over")
        if self.offers() is not None:
            self._pick(_AUGMENTS[0].index)
        self._round_index += 1
        self._actions_left = 0 if self.done else _ROUND_ACTIONS
        self._seconds_left = 0.0 if self.done else _ROUND_SECONDS
        if not self.done:
            self._gold += 5
            self._shop = self._rng.choice(_SHOP)

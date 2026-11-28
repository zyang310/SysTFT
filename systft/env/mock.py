"""A deterministic three-round environment for developing the harness."""

from dataclasses import asdict

from systft.env.base import ActResult, GameState, LegalAction, Offer, OfferChoice

_ROUNDS = ("1-1", "2-1", "2-2")
_AUGMENT_ROUND = "2-1"
_END_PLANNING = 0
_AUGMENTS = (
    OfferChoice(1, "Extra Gold", "Gain 4 gold."),
    OfferChoice(2, "Training", "Gain 4 XP."),
)
_ROUND_SECONDS = 30.0
_ROUND_ACTIONS = 50


class MockEnvironment:
    """Uses the same fixture for every seed. Call close_round to simulate a timeout."""

    def __init__(self) -> None:
        self._round_index = 0
        self._offer_picked = False
        self._actions_left = _ROUND_ACTIONS

    def reset(self, seed: int) -> GameState:
        self._round_index = 0
        self._offer_picked = False
        self._actions_left = _ROUND_ACTIONS
        return self.state()

    def state(self) -> GameState:
        offer = self.offers()
        return {
            "round": _ROUNDS[-1] if self.done else _ROUNDS[self._round_index],
            "seconds_left": 0.0 if self.done else _ROUND_SECONDS,
            "actions_left": self._actions_left,
            "hp": 100,
            "gold": 10,
            "level": 3,
            "xp": 0,
            "xp_to_next_level": 6,
            "streak": 0,
            "shop": [],
            "bench": [],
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
        return [(_END_PLANNING, "END_PLANNING")]

    def act(self, indices: list[int]) -> ActResult:
        if self.done:
            raise RuntimeError("the mock game is over")
        if not indices:
            raise ValueError("a batch needs at least one action")

        applied = 0
        phase_ended = illegal = False
        for index in indices:
            applied += 1
            if index not in dict(self.legal_actions()):
                illegal = True
                break
            if index == _END_PLANNING:
                self._finish_round()
                phase_ended = True
                break
            self._offer_picked = True
            self._actions_left -= 1

        return ActResult(
            applied=applied,
            dropped=indices[applied:],
            illegal=illegal,
            late=False,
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
        self._finish_round()
        return ActResult(
            applied=1,
            dropped=[],
            illegal=False,
            late=True,
            phase_ended=True,
            game_over=self.done,
            placement=1 if self.done else None,
        )

    @property
    def done(self) -> bool:
        return self._round_index == len(_ROUNDS)

    def _finish_round(self) -> None:
        if self.done:
            raise RuntimeError("the mock game is over")
        self._round_index += 1
        self._actions_left = 0 if self.done else _ROUND_ACTIONS

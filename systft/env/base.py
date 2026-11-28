"""The contract between the harness and a game environment."""

from dataclasses import dataclass
from typing import Any, Literal, Protocol

GameState = dict[str, Any]  # JSON-ready, including any pending offer.
LegalAction = tuple[int, str]  # Action index and display label.


@dataclass(frozen=True)
class OfferChoice:
    index: int  # Action index accepted by Environment.act.
    name: str
    description: str


@dataclass(frozen=True)
class Offer:
    kind: Literal["augment", "carousel"]
    choices: list[OfferChoice]


@dataclass(frozen=True)
class ActResult:
    """The outcome of an ordered batch within one planning phase.

    Applied counts the indices sent for processing, including an illegal or
    late index that stops the batch. Dropped holds the remaining indices.
    """

    applied: int
    dropped: list[int]
    illegal: bool
    late: bool
    phase_ended: bool
    game_over: bool
    placement: int | None


class Environment(Protocol):
    def reset(self, seed: int) -> GameState: ...

    def state(self) -> GameState:
        """Return the newest state, including seconds_left."""
        ...

    def legal_actions(self) -> list[LegalAction]: ...

    def act(self, indices: list[int]) -> ActResult:
        """Submit a nonempty batch that stops on an illegal or late action or a phase change."""
        ...

    def offers(self) -> Offer | None:
        """Return the pending augment or carousel choice, if any."""
        ...

    def close_round(self) -> ActResult:
        """Send the single action that ends an expired round."""
        ...

    @property
    def done(self) -> bool: ...

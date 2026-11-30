"""Schedule full plans independently of augment and carousel picks."""

from dataclasses import dataclass

from systft.env.base import GameState
from systft.ledger import Plan


@dataclass(frozen=True)
class TriggerSchedule:
    replan_missing_carry: bool = False

    def reasons(self, round_id: str, replan: str | None = None) -> list[str]:
        reasons = []
        if round_id.partition("-")[2] == "1":
            reasons.append("stage_start")
        if replan:
            reasons.append("replan")
        return reasons

    def carry_replan(
        self, round_id: str, state: GameState, plan: Plan | None
    ) -> str | None:
        if (
            not self.replan_missing_carry
            or round_id != "4-1"
            or not plan
            or not plan.carry
        ):
            return None
        carry = plan.carry
        owned_star = max(
            (
                unit.get("star_level") or 1
                for unit in (*state.get("board", ()), *state.get("bench", ()))
                if unit and unit["name"] == carry
            ),
            default=0,
        )
        if owned_star >= 2:
            return None
        status = "is only 1-star" if owned_star else "is not owned"
        return (
            f"At the 4-1 transition, {carry} {status} across the board and bench. "
            "Reassess the carry now. Prefer an upgraded carry you can field this round "
            "unless the current shop and resources give a credible immediate upgrade."
        )

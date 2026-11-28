"""Planner triggers derived from the simulator's round schedule."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

_DEFAULT_CONFIG = Path(__file__).resolve().parents[1] / "data" / "config.json"


@dataclass(frozen=True)
class TriggerSchedule:
    augments: frozenset[str]
    carousels: frozenset[str]

    @classmethod
    def load(cls, path: str | Path = _DEFAULT_CONFIG) -> "TriggerSchedule":
        with Path(path).open(encoding="utf-8") as file:
            return cls.from_config(json.load(file))

    @classmethod
    def from_config(cls, config: Mapping) -> "TriggerSchedule":
        return cls(
            frozenset(
                f"{stage}-{round_}" for stage, round_ in config["augments"]["rounds"]
            ),
            frozenset(
                f"{stage}-{round_}"
                for stage, round_ in config["realm"]["rounds"]
                if (stage, round_) != (1, 1)
            ),
        )

    def reasons(self, round_id: str, replan: str | None = None) -> list[str]:
        reasons = []
        if round_id in self.augments:
            reasons.append("augment")
        if round_id in self.carousels:
            reasons.append("carousel")
        if round_id.partition("-")[2] == "1":
            reasons.append("stage_start")
        if replan:
            reasons.append("replan")
        return reasons

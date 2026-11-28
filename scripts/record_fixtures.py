"""Record the replies the client tests replay (D-09, D-38).

Run after changing an arm's model settings or the sample requests:

    python scripts/record_fixtures.py

It makes one live call per role in configs/arm_a.toml, with made-up game data.
Old recordings aren't deleted.
"""

import sys
import tomllib
from pathlib import Path

from systft.models import make_client

ROOT = Path(__file__).resolve().parents[1]

# role -> (client method, its arguments). Small and synthetic, so prompt edits
# don't invalidate them.
SAMPLES = {
    "planner": (
        "call",
        {
            "instructions": "Pick the better option.",
            "input": "0: 2 gold a round for 8 rounds. 1: 20 gold now.",
            "schema": {
                "type": "object",
                "properties": {"choice": {"type": "integer"}},
                "required": ["choice"],
                "additionalProperties": False,
            },
            "schema_name": "pick",
        },
    ),
    "executor": (
        "decide",
        {
            "state": {"round": "2-1", "gold": 10, "shop": ["Unit A (2 gold)"]},
            "questions": {
                "action": {
                    "type": "choice",
                    "instructions": "Which action should the player take next?",
                    "criteria": {"0": "End planning", "1": "Buy Unit A"},
                },
                "replan_0": {"type": "noul", "instructions": "Is gold below 5?"},
            },
        },
    ),
}


def main() -> None:
    arm = tomllib.loads((ROOT / "configs" / "arm_a.toml").read_text())
    failed = False
    for role, (method, arguments) in SAMPLES.items():
        client = make_client(arm[role], mode="record")
        try:
            reply = getattr(client, method)(**arguments)
        except Exception as error:  # record the other role even if one fails
            print(f"{role}: {type(error).__name__}: {error}")
            failed = True
            continue
        print(f"{role}: recorded {reply.model_resolved} in {reply.latency_s:.2f} s")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()

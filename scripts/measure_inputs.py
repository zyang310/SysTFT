"""Measure what the agents will be sent (Phase 4, step 1; D-12, D-13, D-29).

    python scripts/measure_inputs.py --seed 1000 [--live-jev]

Plays one seeded game with the scripted seat and, at the first planning step
of each sampled round, records the legal-action count, label sizes and the
state's size as JSON. With --live-jev it also times one real Jev call with
and without the Jev cheat sheet in ``state`` (about $0.00002 a call).
"""

import argparse
import json
import logging
import sys
import time
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

ROUNDS = ("2-1", "3-2", "4-2", "5-1")


def sample(seed: int) -> dict[str, dict]:
    logging.getLogger("engine.loader").setLevel(logging.ERROR)
    from rl.evaluate import scripted_policy  # TEMPORARY, as in run.py (D-17)
    from rl.opponents import STRATEGIES
    from systft.env.tft import TftEnvironment

    env = TftEnvironment(clock_mode="sim")
    raw = env._env
    obs, _ = raw.reset(seed=seed)
    policy = scripted_policy(raw, econ=STRATEGIES["standard"])
    samples: dict[str, dict] = {}
    terminated = False
    while not terminated and len(samples) < len(ROUNDS):
        round_id = str(raw.match.round_id)
        if round_id in ROUNDS and round_id not in samples and not env.offers():
            state, legal = env.state(), env.legal_actions()
            samples[round_id] = {"state": state, "legal": legal}
        obs, _, terminated, _, _ = raw.step(policy(obs, raw.action_mask()))
    return samples


def describe(samples: dict[str, dict]) -> list[dict]:
    rows = []
    for round_id, s in samples.items():
        labels = [label for _, label in s["legal"]]
        kinds = Counter(label.split(" ")[0] for label in labels)
        rows.append(
            {
                "round": round_id,
                "legal_actions": len(labels),
                "over_255": len(labels) > 255,
                "label_chars_total": sum(map(len, labels)),
                "label_chars_max": max(map(len, labels)),
                "kinds": dict(kinds.most_common()),
                "state_json_chars": len(json.dumps(s["state"], separators=(",", ":"))),
            }
        )
    return rows


def time_jev(samples: dict[str, dict]) -> list[dict]:
    from systft.models import DecisionClient, role_settings

    sheet_path = REPO_ROOT / "prompts" / "cheat_sheet_jev.json"
    sheet = json.loads(sheet_path.read_text()) if sheet_path.is_file() else {}
    client = DecisionClient(role_settings({"model": "jev-1.14.0"}), mode="live")
    rows = []
    for round_id, s in samples.items():
        criteria = {str(i): label for i, label in s["legal"]}
        question = {
            "action": {
                "type": "choice",
                "instructions": "Pick the best next action for this TFT planning step.",
                "criteria": criteria,
            }
        }
        for with_sheet in (False, True):
            state = {"state": s["state"], **({"rules": sheet} if with_sheet else {})}
            start = time.perf_counter()
            reply = client.decide(state, question)
            rows.append(
                {
                    "round": round_id,
                    "cheat_sheet": with_sheet,
                    "seconds": round(time.perf_counter() - start, 3),
                    "tokens_in": reply.usage.tokens_in,
                }
            )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=1000)
    parser.add_argument("--live-jev", action="store_true")
    args = parser.parse_args()
    samples = sample(args.seed)
    print(json.dumps(describe(samples), indent=2))
    if args.live_jev:
        print(json.dumps(time_jev(samples), indent=2))


if __name__ == "__main__":
    main()

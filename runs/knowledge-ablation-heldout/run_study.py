"""Run the frozen, seed-paired held-out batches with a Jev spending guard."""
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
sys.path.insert(0, str(REPO))

from scripts.run import read_seeds
from systft.cheat_sheet import SECTIONS, section_selection
from systft.tracing import call_cost, prompts_sha, result_meta

DEV_CONFIG_SHA = "d5be0b10e34a094a7b3f7026b3cca5edc421333f9eec0fc6ade109040b0273f5"
DEV_PROMPTS_SHA = "aa2719070104e04ff7f4feca3690b376beea2a9d1ae53cac9ff492cf33847600"
BASE = REPO / "configs/arm_a_knowledge.toml"
BUDGET_HALT = 10.90  # Leave room for replies already in flight.
N_SEEDS = 25
LIVE_WORKERS = 10
BATCH_SEEDS = 5
PRICES = tomllib.loads((REPO / "configs/pricing.toml").read_text())["models"]
EXPECTED_MODELS = {"planner": "gpt-6.1-sol-2026-09-29", "executor": "jev-1.14.0"}
CONDITIONS = {
    "k-full": SECTIONS,
    "k-no-meta": tuple(s for s in SECTIONS if s not in {"live_meta", "sim_results"}),
    "k-sim-only": tuple(s for s in SECTIONS if s != "live_meta"),
    "k-no-primer": tuple(s for s in SECTIONS if s != "strategy_primer"),
    "k-min": ("champions", "traits", "items", "shop_odds", "xp_and_economy",
              "mechanics", "gold_and_hp", "utility_items"),
}


def json_new(path, payload):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(payload, stream, indent=2)
        stream.write("\n")


def freeze_fingerprint():
    files = subprocess.check_output(
        ["git", "ls-files", "-z", "--", "engine", "rl", "data", "systft",
         "scripts/run.py", "configs/pricing.toml"], cwd=REPO,
    ).decode().split("\0")
    paths = {p for p in files if p} | {"systft/cheat_sheet.py"}
    digest = hashlib.sha256()
    for name in sorted(paths):
        digest.update(name.encode() + b"\0")
        digest.update(hashlib.sha256((REPO / name).read_bytes()).digest())
    return digest.hexdigest()


def prepare():
    source = BASE.read_text(encoding="utf-8")
    assert hashlib.sha256(BASE.read_bytes()).hexdigest() == DEV_CONFIG_SHA
    assert prompts_sha(REPO / "prompts") == DEV_PROMPTS_SHA
    seeds = read_seeds(REPO / "seeds/heldout.txt")[:N_SEEDS]
    assert len(seeds) == len(set(seeds)) == N_SEEDS
    (ROOT / "seeds.txt").write_text("".join(f"{seed}\n" for seed in seeds))
    config_dir = ROOT / "configs"
    config_dir.mkdir()
    effective = {}
    baseline = tomllib.loads(source)
    for arm, sections in CONDITIONS.items():
        path = config_dir / f"{arm}.toml"
        text = source.replace('arm = "a"', f'arm = "{arm}"', 1)
        text = text.replace("[agents]\n", f"[agents]\ncheat_sheet_sections = {json.dumps(sections)}\n", 1)
        path.write_text(text, encoding="utf-8")
        parsed = tomllib.loads(text)
        assert parsed["arm"] == arm and section_selection(parsed) == sections
        parsed["arm"] = "a"
        parsed["agents"].pop("cheat_sheet_sections")
        assert parsed == baseline
        meta = result_meta(path, seeds[0], REPO)
        effective[arm] = {k: meta[k] for k in
                          ("cheat_sheet_sections", "planner_cheat_sheet_sha", "config_sha")}
    s2 = config_dir / "s2.toml"
    s2.write_bytes((REPO / "configs/arm_s2.toml").read_bytes())
    sheet = (REPO / "prompts/cheat_sheet_sol.md").read_bytes()
    assert effective["k-full"]["planner_cheat_sheet_sha"] == hashlib.sha256(sheet).hexdigest()
    assert len({row["planner_cheat_sheet_sha"] for row in effective.values()}) == len(effective)
    study = {
        "seeds": seeds,
        "selection": f"first {N_SEEDS} seeds from preregistered seeds/heldout.txt",
        "placement_target": 3.5,
        "cost_per_game_target_usd": 0.40,
        "jev_halt_usd": BUDGET_HALT,
        "live_workers": LIVE_WORKERS,
        "seeds_per_live_batch": BATCH_SEEDS,
        "prompts_sha": DEV_PROMPTS_SHA,
        "dev_config_sha": DEV_CONFIG_SHA,
        "harness_sha": freeze_fingerprint(),
        "s2_config_sha": hashlib.sha256(s2.read_bytes()).hexdigest(),
        "conditions": effective,
        "resolved_models": EXPECTED_MODELS,
    }
    json_new(ROOT / "study.json", study)
    (ROOT / "runtime.diff").write_bytes(
        subprocess.check_output(["git", "diff", "--binary", "HEAD"], cwd=REPO)
    )
    (ROOT / "cheat_sheet.py").write_bytes((REPO / "systft/cheat_sheet.py").read_bytes())
    return study


class Meter:
    def __init__(self):
        self.positions = {}
        self.jev_usd = 0.0
        self.limit = None

    def update(self):
        for trace in ROOT.glob("arm_k-*/*/trace.jsonl"):
            with trace.open("rb") as stream:
                stat = os.fstat(stream.fileno())
                key = (stat.st_dev, stat.st_ino)
                stream.seek(self.positions.get(key, 0))
                while line := stream.readline():
                    if not line.endswith(b"\n"):
                        break
                    event = json.loads(line)
                    self.positions[key] = stream.tell()
                    data = event["payload"]
                    role = event["agent"]
                    if event["kind"] == "model_call":
                        outcome = data["outcome"]
                        if role == "executor" and outcome != "fallback":
                            cost = call_cost(data, PRICES)
                            if cost is None:
                                self.limit = f"Unpriced Jev call in {trace}"
                            else:
                                self.jev_usd += cost
                        resolved = data.get("model_resolved")
                        if outcome == "ok" and resolved and resolved != EXPECTED_MODELS.get(role):
                            self.limit = f"Model changed for {role} to {resolved}"
                        if outcome == "rate_limited":
                            self.limit = f"{role} exhausted rate-limit retries in {trace}"
                    if event["kind"] in {"model_call", "pick", "plan", "action"}:
                        detail = f"{data.get('reason', '')} {data.get('error', '')}".casefold()
                        if any(tag in detail for tag in ("http 402", "http 401", "http 403",
                               "insufficient_quota", "insufficient credit", "billing limit",
                               "quota exceeded")):
                            self.limit = f"{role} provider limit or credentials in {trace}"
        if self.jev_usd >= BUDGET_HALT and self.limit is None:
            self.limit = "Jev spending cutoff"


def terminate(process):
    if process is not None and process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        process.wait()


def spawn(configs, seeds, workers, log):
    argv = [sys.executable, "scripts/run.py", *map(str, configs), str(seeds),
            "--workers", str(workers), "--out", str(ROOT), "--final"]
    with (ROOT / log).open("x", encoding="utf-8") as output:
        return subprocess.Popen(argv, cwd=REPO, stdout=output, stderr=subprocess.STDOUT,
                                start_new_session=True)


def run(study):
    meter = Meter()
    live = scripted = None
    exceptions = []
    try:
        scripted = spawn([ROOT / "configs/s2.toml"], ROOT / "seeds.txt", 2, "s2.log")
        configs = [ROOT / "configs" / f"{arm}.toml" for arm in CONDITIONS]
        seeds = study["seeds"]
        for ix in range(0, len(seeds), BATCH_SEEDS):
            if prompts_sha(REPO / "prompts") != DEV_PROMPTS_SHA or freeze_fingerprint() != study["harness_sha"]:
                raise RuntimeError("frozen harness or prompts changed")
            block = ",".join(map(str, seeds[ix: ix + BATCH_SEEDS]))
            stamp = f"live-{ix // BATCH_SEEDS + 1:02}"
            live = spawn(configs, block, LIVE_WORKERS, f"{stamp}.log")
            print(f"Started {stamp} on {block}", flush=True)
            while live.poll() is None and not meter.limit:
                time.sleep(1)
                meter.update()
            meter.update()
            if meter.limit:
                break
            if live.returncode:
                exceptions.append((stamp, live.returncode))
            print(f"Finished {stamp}, Jev ${meter.jev_usd:.4f}", flush=True)
        if not meter.limit:
            scripted.wait()
            if scripted.returncode:
                exceptions.append(("s2", scripted.returncode))
    finally:
        terminate(live)
        terminate(scripted)
        meter.update()
        json_new(ROOT / "run-status.json", {"jev_usd": meter.jev_usd, "limit": meter.limit,
                                           "runner_failures": exceptions})
    return 3 if meter.limit else int(bool(exceptions))


if __name__ == "__main__":
    study = prepare()
    if "--prepare-only" not in sys.argv:
        raise SystemExit(run(study))

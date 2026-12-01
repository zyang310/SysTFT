"""Run D-84 through the frozen lobby runner with a live Jev spending guard."""

import argparse
import json
import math
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.analyze_lobby import (  # noqa: E402
    CONTROL,
    PRICES,
    read_json,
    read_lobby,
    trace_events,
)
from scripts.run import read_seeds  # noqa: E402
from systft.tracing import call_cost, prompts_sha, result_meta  # noqa: E402

CAP = 7.0
FIRST_SEED = 200000
MAX_REMAINING = 12
PILOT_MINUTES = 25
PILOT_COST = 1.0
PAUSED = "Paused after active lobbies at user request"
FROZEN = "5d3c8a5"
FROZEN_PATHS = (
    "engine",
    "rl",
    "data",
    "systft",
    "prompts",
    "scripts/run.py",
    "configs/knowledge_ablation/k-full.toml",
    "configs/pricing.toml",
    "uv.lock",
)
LIMIT_MARKERS = (
    "http 402",
    "http 429",
    "insufficient_quota",
    "insufficient_credit",
    "insufficient quota",
    "insufficient credit",
    "quota exceeded",
    "billing limit",
    "credit limit",
    "out of credits",
    "rate limit",
    "rate_limit",
    "too many requests",
    "payment required",
    "credit balance",
)
KNOWN_FAILURES = (
    "native fishbones candidate original is unobserved",
    "native artifact occurrence inventory is not a bijection",
)


def is_provider_limit(detail):
    return any(marker in detail.casefold() for marker in LIMIT_MARKERS)


def remaining_count(spent, pilot):
    return min(MAX_REMAINING, max(0, math.floor((CAP - spent) / pilot)))


class Meter:
    """Adapted from the held-out meter, including fallback record handling."""

    def __init__(self, run):
        self.run = run
        self.positions = {}
        self.by_lobby = {}
        self.stop = None

    @property
    def jev_usd(self):
        return math.fsum(self.by_lobby.values())

    def update(self):
        for trace in self.run.glob("arm_lobby_checkpoint_*/*/seat*/trace.jsonl"):
            self.read(trace)
        if self.jev_usd >= CAP and self.stop is None:
            self.stop = "Jev reached the $7.00 study cutoff"

    def read(self, trace):
        if trace.stat().st_size == self.positions.get(trace, 0):
            return
        folder = trace.parents[1]
        with trace.open("rb") as stream:
            stream.seek(self.positions.get(trace, 0))
            for event in trace_events(stream):
                kind, data = event["kind"], event["payload"]
                if (
                    kind == "model_call"
                    and event["agent"] == "executor"
                    and data["outcome"] != "fallback"
                ):
                    cost = call_cost(data, PRICES)
                    if cost is None:
                        self.stop = f"Unpriced Jev attempt in lobby {folder.name}"
                    else:
                        self.by_lobby[folder] = self.by_lobby.get(folder, 0.0) + cost
                if kind in {"model_call", "plan", "pick", "action"} and (
                    data.get("outcome") == "rate_limited"
                    or is_provider_limit(
                        f"{data.get('reason', '')} {data.get('error', '')}"
                    )
                ):
                    self.stop = f"Provider credit or rate limit from {event['agent']} in lobby {folder.name}"
            self.positions[trace] = stream.tell()


@dataclass
class LiveLobby:
    seed: int
    arm: str
    folder: Path
    started: float
    process: subprocess.Popen

    @property
    def wall_minutes(self):
        return (time.monotonic() - self.started) / 60


def check_frozen():
    if subprocess.run(
        ["git", "diff", "--quiet", FROZEN, "--", *FROZEN_PATHS], cwd=ROOT
    ).returncode:
        raise RuntimeError(
            "Frozen harness, prompts, simulator, or K-full config changed"
        )


def start(run, seed):
    check_frozen()
    parity = "even" if seed % 2 == 0 else "odd"
    arm = f"lobby_checkpoint_{parity}"
    folder = run / f"arm_{arm}" / str(seed)
    folder.mkdir(parents=True)
    argv = [
        sys.executable,
        "scripts/run.py",
        f"configs/lobby/{parity}.toml",
        str(seed),
        "--out",
        str(run),
    ]
    started = time.monotonic()
    with (folder / "runner.log").open("x", encoding="utf-8") as log:
        process = subprocess.Popen(
            argv,
            cwd=ROOT,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env={**os.environ, "SYSTFT_MODEL_MODE": "live"},
        )
    print(f"Started lobby {seed} ({parity})", flush=True)
    return LiveLobby(seed, arm, folder, started, process)


def stop_process(lobby):
    if lobby.process.poll() is None:
        try:
            os.killpg(lobby.process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


def finish(lobby, meter, stopped=None):
    log = (lobby.folder / "runner.log").read_text(encoding="utf-8")
    error = next(
        (
            line.partition(": FAILED ")[2]
            for line in log.splitlines()
            if ": FAILED " in line
        ),
        None,
    )
    report = read_lobby(lobby.folder, {})
    error = error or report["error"]
    if not error and lobby.process.returncode:
        error = f"Runner exited with status {lobby.process.returncode}"
    ok = error is None and stopped is None and report["status"] == "ok"
    row = {
        "seed": lobby.seed,
        "arm": lobby.arm,
        "status": "ok" if ok else "failed",
        "wall_minutes": lobby.wall_minutes,
        "jev_usd": meter.by_lobby.get(lobby.folder, 0.0),
        "error": stopped or error or (None if ok else "Lobby validation failed"),
        "known_simulator_failure": any(
            reason in (error or "").casefold() for reason in KNOWN_FAILURES
        ),
    }
    if is_provider_limit(error or ""):
        meter.stop = f"Provider credit or rate limit in lobby {lobby.seed}"
    print(
        f"Lobby {lobby.seed} {row['status']}, {row['wall_minutes']:.2f} min, "
        f"Jev ${row['jev_usd']:.4f} lobby / ${meter.jev_usd:.4f} study",
        flush=True,
    )
    return row


def write_json(path, payload):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def prepare(run):
    candidates = range(FIRST_SEED, FIRST_SEED + MAX_REMAINING + 1)
    reserved = {
        seed for path in (ROOT / "seeds").glob("*.txt") for seed in read_seeds(path)
    }
    if reserved.intersection(candidates):
        raise ValueError("The study seeds overlap the repository's seed lists")
    run.mkdir(parents=True)
    write_json(
        run / "study.json",
        {
            "frozen_reference": FROZEN,
            "runtime_head": subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
            ).strip(),
            "prompts_sha": prompts_sha(ROOT / "prompts"),
            "conditions": {
                arm: {
                    key: metadata[key]
                    for key in (
                        "config_sha",
                        "planner_cheat_sheet_sha",
                        "planner_model",
                        "executor_model",
                        "clock",
                    )
                }
                for arm, path in (
                    ("k-full", "configs/knowledge_ablation/k-full.toml"),
                    (CONTROL, "configs/lobby/k-no-checkpoint.toml"),
                )
                for metadata in (result_meta(ROOT / path, FIRST_SEED),)
            },
            "pilot_seed": FIRST_SEED,
            "candidate_seeds": list(candidates),
            "lobby_patterns": {"even": "KNKNKNKN", "odd": "NKNKNKNK"},
            "jev_cutoff_usd": CAP,
        },
    )


def run_study(run, *, resume=False):
    check_frozen()
    status_path = run / "run-status.json"
    if resume:
        previous = read_json(status_path)
        if previous.get("active_seeds") or previous.get("stop") != PAUSED:
            raise ValueError("The study must be paused with no active lobbies")
        attempts = previous["attempts"]
        remaining = previous["planned_remaining_after_pilot"]
        next_seed = max(row["seed"] for row in attempts) + 1
    else:
        prepare(run)
        attempts, remaining, next_seed = [], None, FIRST_SEED

    meter = Meter(run)
    meter.update()
    active = []
    stop = meter.stop
    consecutive_failures = 0
    for attempt in reversed(attempts):
        if attempt["status"] == "ok":
            break
        consecutive_failures += 1

    def save():
        write_json(
            status_path,
            {
                "attempts": attempts,
                "active_seeds": [lobby.seed for lobby in active],
                "planned_remaining_after_pilot": remaining,
                "jev_usd": meter.jev_usd,
                "stop": stop,
            },
        )

    def launch_remaining():
        nonlocal next_seed, stop
        estimate = max(row["jev_usd"] for row in attempts)
        while len(active) < 2 and next_seed <= FIRST_SEED + remaining:
            reserved_cost = sum(
                max(0, estimate - meter.by_lobby.get(lobby.folder, 0))
                for lobby in active
            )
            if meter.jev_usd + reserved_cost + estimate >= CAP:
                if not active:
                    stop = "The next lobby could reach the Jev cutoff at observed costs"
                break
            active.append(start(run, next_seed))
            next_seed += 1
            save()

    try:
        if not stop and remaining is None:
            active.append(start(run, next_seed))
            next_seed += 1
            save()
        elif not stop:
            launch_remaining()
        while active and not stop:
            time.sleep(0.1)
            meter.update()
            stop = meter.stop
            if remaining is None:
                pilot = active[0]
                if pilot.wall_minutes > PILOT_MINUTES:
                    stop = stop or "Pilot exceeded 25 minutes"
                if meter.jev_usd > PILOT_COST:
                    stop = stop or "Pilot exceeded $1.00 in Jev usage"
            if stop:
                break
            for lobby in active[:]:
                if lobby.process.poll() is None:
                    continue
                meter.update()
                row = finish(lobby, meter)
                active.remove(lobby)
                attempts.append(row)
                consecutive_failures = (
                    consecutive_failures + 1 if row["status"] == "failed" else 0
                )
                if meter.stop:
                    stop = meter.stop
                elif row["status"] == "failed" and not row["known_simulator_failure"]:
                    stop = f"Lobby {lobby.seed} failed for a new reason"
                elif consecutive_failures >= 2:
                    stop = "Two lobbies failed in a row"
                elif remaining is None:
                    if row["jev_usd"] <= 0:
                        stop = "The pilot provides no Jev usage for sizing"
                    else:
                        remaining = remaining_count(meter.jev_usd, row["jev_usd"])
                        print(
                            f"Pilot budget allows up to {remaining} additional lobbies",
                            flush=True,
                        )
                save()
                if stop:
                    break
            if remaining is not None and not stop:
                launch_remaining()
    except BaseException as error:
        stop = f"Study supervisor stopped ({type(error).__name__})"
        raise
    finally:
        for lobby in active:
            stop_process(lobby)
        for lobby in active:
            lobby.process.wait()
            meter.update()
            attempts.append(finish(lobby, meter, stopped=stop))
        active.clear()
        stop = meter.stop or stop
        save()
        print(stop or "All scheduled lobbies finished", flush=True)
    return int(bool(stop and "could reach" not in stop))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="the study folder")
    parser.add_argument("--resume", action="store_true", help="resume a paused study")
    args = parser.parse_args()
    return run_study(args.run, resume=args.resume)


if __name__ == "__main__":
    raise SystemExit(main())

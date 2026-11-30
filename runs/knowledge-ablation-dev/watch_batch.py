"""Run a dev batch, stopping if the provider limits a request or spend approaches $5."""

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import tomllib
from pathlib import Path

root = Path(__file__).resolve().parent
repo = root.parents[1]
sys.path.insert(0, str(repo))

from systft.tracing import call_cost

prices = tomllib.loads((repo / "configs/pricing.toml").read_text())["models"]
positions = {}
spend = 0.0


def usage():
    global spend
    limit = None
    for trace in root.glob("*/arm_a/*/trace.jsonl"):
        with trace.open("rb") as stream:
            stream.seek(positions.get(trace, 0))
            while line := stream.readline():
                if not line.endswith(b"\n"):
                    break
                event = json.loads(line)
                positions[trace] = stream.tell()
                if event["kind"] != "model_call":
                    continue
                data = event["payload"]
                if event["agent"] == "executor" and data["outcome"] != "fallback":
                    spend += call_cost(data, prices) or 0
                reason = data.get("reason", "").casefold()
                if data["outcome"] == "rate_limited" or any(
                    text in reason
                    for text in ("http 402", "insufficient_quota", "insufficient credit",
                                 "billing limit", "quota exceeded")
                ):
                    limit = (event["agent"], trace, data["outcome"], data.get("reason"))
    return limit


def stop(proc):
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    proc.wait()


def write_result(target, result):
    temporary = target / "budget.json.tmp"
    temporary.write_text(json.dumps(result, indent=2) + "\n")
    temporary.rename(target / "budget.json")


def main():
    batch, seeds, *config_paths = sys.argv[1:]
    config = config_paths[0] if config_paths else "configs/arm_a.toml"
    target = root / batch
    command = [
        sys.executable, "scripts/run.py", config, seeds, "--workers", "5",
        "--out", str(target),
    ]
    limit = usage()
    if limit or spend >= 4.90:
        print(f"No batch started. Recorded Jev USD: {spend:.5f}. Limit: {limit}", flush=True)
        return 3
    with (target / "runtime.diff").open("xb") as patch:
        subprocess.run(["git", "diff", "--binary", "HEAD"], check=True, stdout=patch)
    if Path(config).resolve() != (target / "arm_a.toml").resolve():
        shutil.copyfile(config, target / "arm_a.toml")
    with (target / "batch.log").open("x") as log:
        proc = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                start_new_session=True)
        try:
            while proc.poll() is None:
                limit = usage()
                if limit or spend >= 4.90:
                    stop(proc)
                    usage()
                    result = {"jev_usd": spend, "stop": str(limit or "Jev spend cutoff")}
                    write_result(target, result)
                    print(result, flush=True)
                    return 3
                time.sleep(1)
        finally:
            if proc.poll() is None:
                stop(proc)
        limit = usage()
        result = {"jev_usd": spend, "exit_code": proc.returncode, "limit": str(limit)}
        write_result(target, result)
        print(result, flush=True)
        return 3 if limit else proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())

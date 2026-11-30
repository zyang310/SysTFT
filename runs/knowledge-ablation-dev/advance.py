"""Start a prepared dev cohort after its predecessor completes."""
import json
import subprocess
import sys
import time
from pathlib import Path

root = Path(__file__).resolve().parent
before, batch = sys.argv[1:3]
verdict_path = root / before / "budget.json"
while not verdict_path.exists():
    time.sleep(2)
verdict = json.loads(verdict_path.read_text())
if verdict.get("exit_code") != 0 or verdict.get("limit") != "None":
    raise SystemExit(f"{before} did not complete: {verdict}")
config = root / batch / "arm_a.toml"
raise SystemExit(subprocess.call([
    sys.executable, str(root / "watch_batch.py"), batch,
    (root / "dev-cohort.txt").read_text().strip(),
    *(sys.argv[3:] or ([str(config)] if config.is_file() else [])),
]))

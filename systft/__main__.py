"""``python -m systft``: see systft/cli.py.

Run with any Python 3: if this isn't the project's .venv, it restarts itself
with .venv's Python, which has the dependencies installed.
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"
VENV_PYTHON = next(
    (
        p
        for p in (VENV / "bin" / "python", VENV / "Scripts" / "python.exe")
        if p.is_file()
    ),
    None,
)

if VENV_PYTHON and Path(sys.prefix).resolve() != VENV.resolve():
    os.chdir(ROOT)  # so `-m systft` finds this package from any folder
    os.execv(VENV_PYTHON, [str(VENV_PYTHON), "-m", "systft", *sys.argv[1:]])

try:
    import gymnasium  # noqa: F401  (the simulator's main dependency)
except ImportError:
    sys.exit(
        "The project's dependencies aren't installed. From the repository root:\n"
        "  python3.12 -m venv .venv\n"
        "  .venv/bin/python -m pip install -e '.[dev]'"
    )

from systft.cli import main  # noqa: E402

sys.exit(main())

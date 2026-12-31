"""Run a Git check using this checkout's tools even without venv activation."""

import os
import subprocess
import sys
from pathlib import Path

venv = Path(__file__).resolve().parents[1] / ".venv"
bin_dir = venv / ("Scripts" if os.name == "nt" else "bin")
tool = bin_dir / (sys.argv[1] + (".exe" if os.name == "nt" else ""))
if not tool.is_file():
    sys.exit(f"Missing {tool}. Follow the Development setup in README.md.")

os.environ["VIRTUAL_ENV"] = str(venv)
os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
sys.exit(subprocess.call([str(tool), *sys.argv[2:]]))

"""Importing the package must not load the process-pool machinery."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import packvium


def test_importing_packvium_does_not_load_the_process_pool_module() -> None:
    # The child is a fresh interpreter: it finds the same package this test imported, whether
    # that is installed or put on the path by pytest's configuration, as in the public mirror.
    package_root = str(Path(packvium.__file__).resolve().parents[1])
    environment = os.environ | {"PYTHONPATH": os.pathsep.join(filter(None, (package_root, os.environ.get("PYTHONPATH"))))}
    probe = "import sys, packvium; print('concurrent.futures.process' in sys.modules)"
    loaded = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True, env=environment)
    assert loaded.stdout.strip() == "False"

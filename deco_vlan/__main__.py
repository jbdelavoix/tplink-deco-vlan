"""Run with `python -m deco_vlan` from a checkout, without installing the package."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPENDENCIES = ("paramiko", "rich")
REQUIREMENTS = ROOT / "requirements.txt"


def _venv_python() -> Path | None:
    folder = "Scripts" if sys.platform == "win32" else "bin"
    name = "python.exe" if sys.platform == "win32" else "python"
    candidate = ROOT / ".venv" / folder / name
    return candidate if candidate.is_file() else None


def _dependencies_import() -> bool:
    return all(importlib.util.find_spec(name) is not None for name in DEPENDENCIES)


def _reexec(python: Path) -> None:
    env = os.environ.copy()
    env["DECO_VLAN_BOOTSTRAPPED"] = "1"
    os.execve(python, [str(python), "-m", "deco_vlan", *sys.argv[1:]], env)


def _run(command: list[str]) -> None:
    try:
        subprocess.run(command, cwd=ROOT, check=True)
    except subprocess.CalledProcessError:
        raise SystemExit(1) from None


def _prepare_venv() -> Path:
    python = _venv_python()
    if python is None:
        _run([sys.executable, "-m", "venv", str(ROOT / ".venv")])
        python = _venv_python()
        if python is None:
            sys.stderr.write("Could not create .venv.\n")
            raise SystemExit(1)
    _run([str(python), "-m", "pip", "install", "-r", str(REQUIREMENTS)])
    return python


def main() -> None:
    """Run the command, switching to the checkout's environment when this Python lacks it."""
    if not _dependencies_import():
        if os.environ.get("DECO_VLAN_BOOTSTRAPPED") == "1":
            sys.stderr.write("The project environment is missing tplink-deco-vlan's dependencies.\n")
            raise SystemExit(1)
        _reexec(_prepare_venv())
    from .cli import main as cli_main

    cli_main()


if __name__ == "__main__":
    main()

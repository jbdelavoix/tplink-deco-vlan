"""A checkout `.env` supplies the TP-Link ID without an install step."""

import os
from pathlib import Path

from deco_vlan.cli import load_dotenv


def test_env_file_fills_only_what_is_missing(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / ".env").write_text(
        'export DECO_VLAN_EMAIL="a@b.c"\nDECO_VLAN_PASSWORD=secret\n# skip\n\n'
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DECO_VLAN_EMAIL", raising=False)
    kept = "already"
    monkeypatch.setenv("DECO_VLAN_PASSWORD", kept)
    load_dotenv()
    assert os.environ["DECO_VLAN_EMAIL"] == "a@b.c"
    assert os.environ["DECO_VLAN_PASSWORD"] == kept
    os.environ.pop("DECO_VLAN_EMAIL", None)

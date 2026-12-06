"""Host-key checks. Nothing here opens a connection."""

from pathlib import Path

import paramiko
import pytest

from deco_vlan.device import DecoError, KnownHosts, require_host_key


def test_rsa_host_key_is_refused() -> None:
    key = paramiko.RSAKey.generate(2048)
    with pytest.raises(DecoError, match="password was not sent"):
        require_host_key(key)


def test_ecdsa_host_key_is_accepted() -> None:
    require_host_key(paramiko.ECDSAKey.generate())


def test_a_new_key_is_recorded_only_when_asked(tmp_path: Path) -> None:
    path = tmp_path / "known_hosts"
    key = paramiko.ECDSAKey.generate()
    known = KnownHosts(path)
    note = known.assess("192.168.1.20", key)
    assert note is not None
    assert "is new" in note
    assert "SHA256:" in note
    assert not path.exists()
    known.record("192.168.1.20", key)
    assert KnownHosts(path).assess("192.168.1.20", key) is None
    assert path.stat().st_mode & 0o777 == 0o600


def test_a_changed_key_is_refused_until_replacement_is_allowed(tmp_path: Path) -> None:
    path = tmp_path / "known_hosts"
    first, second = paramiko.ECDSAKey.generate(), paramiko.ECDSAKey.generate()
    known = KnownHosts(path)
    known.record("192.168.1.20", first)
    with pytest.raises(DecoError, match="password was not sent"):
        KnownHosts(path).assess("192.168.1.20", second)
    replaced = KnownHosts(path, accept_changed=True)
    note = replaced.assess("192.168.1.20", second)
    assert note is not None
    assert "replaces" in note
    # The file still holds the first key until record() is called.
    assert path.read_text().split()[2] == first.get_base64()
    replaced.record("192.168.1.20", second)
    assert KnownHosts(path).assess("192.168.1.20", second) is None

"""Finding a Deco on the local network without being given an address."""

import socket
import threading
from ipaddress import IPv4Address, IPv4Network

from deco_vlan import cli
from deco_vlan.find import WIDEST, Scan, find_decos, local_networks, networks_of, speaks_ssh

LAN = (IPv4Address("192.168.20.15").packed, IPv4Address("255.255.255.0").packed)
WIDE = (IPv4Address("10.1.2.3").packed, IPv4Address("255.0.0.0").packed)
LOOP = (IPv4Address("127.0.0.1").packed, IPv4Address("255.0.0.0").packed)
LINK = (IPv4Address("169.254.1.1").packed, IPv4Address("255.255.0.0").packed)


def test_this_computer_reports_its_own_networks() -> None:
    usable, _skipped = local_networks()
    assert all(network.prefixlen >= WIDEST for network in usable)
    assert all(not network.is_loopback and not network.is_link_local for network in usable)


def test_a_home_network_is_kept_and_a_wide_one_is_not() -> None:
    usable, skipped = networks_of([LAN, WIDE, LOOP, LINK, LAN])
    assert usable == [IPv4Network("192.168.20.0/24")]
    assert skipped == ["10.0.0.0/8"]
    assert all(network.prefixlen >= WIDEST for network in usable)


def test_search_returns_matches_lowest_address_first() -> None:
    scan = find_decos(
        [IPv4Network("192.168.20.0/29")],
        probe=lambda host: host.endswith(("1", "6")),
    )
    assert scan == Scan(("192.168.20.1", "192.168.20.6"), ())


def test_a_wide_network_is_not_probed() -> None:
    def probe(host: str) -> bool:
        raise AssertionError(host)

    scan = find_decos([IPv4Network("10.0.0.0/8")], probe=probe)
    assert scan == Scan((), ("10.0.0.0/8",))


def test_an_ssh_banner_is_a_deco_and_anything_else_is_not() -> None:
    with Banner(b"SSH-2.0-dropbear\r\n") as address:
        assert speaks_ssh(*address, timeout=1)
    with Banner(b"HTTP/1.1 200\r\n") as address:
        assert not speaks_ssh(*address, timeout=1)
    with Banner(b"") as address:
        assert not speaks_ssh(*address, timeout=1)


class Banner:
    """A server on 127.0.0.1 that sends the given bytes and closes."""

    def __init__(self, banner: bytes) -> None:
        self.banner = banner
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    def __enter__(self) -> tuple[str, int]:
        self.socket.bind(("127.0.0.1", 0))
        self.socket.listen(1)
        host, port = self.socket.getsockname()
        threading.Thread(target=self._serve, daemon=True).start()
        return host, port

    def _serve(self) -> None:
        connection, _ = self.socket.accept()
        if self.banner:
            connection.sendall(self.banner)
        connection.close()

    def __exit__(self, *_) -> None:
        self.socket.close()


def test_a_missing_address_uses_the_deco_that_was_found(monkeypatch) -> None:
    monkeypatch.setattr(cli, "find_decos", lambda: Scan(("192.168.20.43", "192.168.20.41"), ()))
    assert cli.host_of(None) == "192.168.20.41"
    assert cli.host_of("192.168.1.20") == "192.168.1.20"


def test_status_without_an_address_scans(monkeypatch) -> None:
    monkeypatch.delenv("DECO_VLAN_HOST", raising=False)
    seen: dict[str, str | None] = {}

    def fake(login, host, only):
        seen["host"] = host
        return []

    monkeypatch.setattr(cli, "discover", fake)
    monkeypatch.setattr(cli, "show", lambda _units: None)
    args = cli.parse(["status"])
    args.func(args)
    assert seen["host"] is None

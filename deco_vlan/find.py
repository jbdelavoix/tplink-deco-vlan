"""Find a Deco on the local network, so a command can run without an address.

Every Deco listens for SSH on TCP port 20001. The search covers the IPv4 networks configured
on this computer and keeps a host whose banner starts with ``SSH-``. A network wider than a
/22 is left out: that is no longer one LAN, and probing it would mean tens of thousands of
connections.
"""

import ctypes
import ipaddress
import socket
import sys
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from ctypes import util
from dataclasses import dataclass

from .device import SSH_PORT, DecoError

# Widest prefix that is still one LAN. A /22 holds 1022 addresses.
WIDEST = 22
TIMEOUT = 0.3
WORKERS = 64

# getifaddrs flags. The values match on Linux and macOS.
_UP = 0x1
_LOOPBACK = 0x8

# sockaddr_in keeps the IPv4 address at byte 4 on both. The family is a 16-bit word at the
# start on Linux, and the second byte on macOS, after sa_len.
_FAMILY = slice(1, 2) if sys.platform == "darwin" else slice(0, 2)
_ADDRESS = slice(4, 8)


class _Ifaddrs(ctypes.Structure):
    pass


_Ifaddrs._fields_ = [
    ("ifa_next", ctypes.POINTER(_Ifaddrs)),
    ("ifa_name", ctypes.c_char_p),
    ("ifa_flags", ctypes.c_uint),
    ("ifa_addr", ctypes.c_void_p),
    ("ifa_netmask", ctypes.c_void_p),
    ("ifa_dstaddr", ctypes.c_void_p),
    ("ifa_data", ctypes.c_void_p),
]


@dataclass(frozen=True)
class Scan:
    """What a search of the local networks found."""

    found: tuple[str, ...]
    skipped: tuple[str, ...]


def networks_of(
    pairs: Iterable[tuple[bytes, bytes]],
) -> tuple[list[ipaddress.IPv4Network], list[str]]:
    """Split address/netmask pairs into networks small enough to scan, and the ones that are not.

    Loopback and link-local addresses are dropped. A repeated network is kept once.
    """
    usable: list[ipaddress.IPv4Network] = []
    skipped: list[str] = []
    seen: set[ipaddress.IPv4Network] = set()
    for address, netmask in pairs:
        prefix = int.from_bytes(netmask, "big").bit_count()
        network = ipaddress.IPv4Network((int.from_bytes(address, "big"), prefix), strict=False)
        if network in seen or network.is_loopback or network.is_link_local:
            continue
        seen.add(network)
        if network.prefixlen < WIDEST:
            skipped.append(str(network))
        else:
            usable.append(network)
    return usable, skipped


def local_networks() -> tuple[list[ipaddress.IPv4Network], list[str]]:
    """IPv4 networks of the interfaces that are up."""
    return networks_of(_interface_addresses())


def speaks_ssh(host: str, port: int = SSH_PORT, timeout: float = TIMEOUT) -> bool:
    """Report whether the host sends an SSH banner on the port."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    banner = b""
    try:
        sock.connect((host, port))
        banner = sock.recv(64)
    except OSError:
        return False
    finally:
        sock.close()
    return banner.startswith(b"SSH-")


def find_decos(
    networks: Iterable[ipaddress.IPv4Network] | None = None,
    probe: Callable[[str], bool] | None = None,
) -> Scan:
    """Return the addresses of Decos on the given networks, lowest first.

    With no networks, the interfaces of this computer are used. `probe` decides whether one
    address is a Deco; the default looks for an SSH banner on port 20001.
    """
    if networks is None:
        usable, skipped = local_networks()
    else:
        usable, skipped = networks_of(_packed(network) for network in networks)
    check = probe or _on_deco_port
    hosts = [str(host) for network in usable for host in network.hosts()]
    if not hosts:
        return Scan((), tuple(skipped))
    with ThreadPoolExecutor(min(WORKERS, len(hosts))) as pool:
        hits = pool.map(_guard(check), hosts)
        found = tuple(host for host, hit in zip(hosts, hits, strict=True) if hit)
    return Scan(tuple(sorted(found, key=ipaddress.IPv4Address)), tuple(skipped))


def _packed(network: ipaddress.IPv4Network) -> tuple[bytes, bytes]:
    return network.network_address.packed, _prefix_mask(network.prefixlen)


def _prefix_mask(length: int) -> bytes:
    return int(ipaddress.IPv4Network(f"0.0.0.0/{length}").netmask).to_bytes(4, "big")


def _on_deco_port(host: str) -> bool:
    return speaks_ssh(host)


def _guard(probe: Callable[[str], bool]) -> Callable[[str], bool]:
    def check(host: str) -> bool:
        try:
            return probe(host)
        except OSError:
            return False

    return check


def _interface_addresses() -> Iterator[tuple[bytes, bytes]]:
    library = util.find_library("c")
    if library is None:
        raise DecoError("cannot list network interfaces")
    libc = ctypes.CDLL(library, use_errno=True)
    libc.getifaddrs.argtypes = [ctypes.POINTER(ctypes.POINTER(_Ifaddrs))]
    libc.getifaddrs.restype = ctypes.c_int
    libc.freeifaddrs.argtypes = [ctypes.POINTER(_Ifaddrs)]
    libc.freeifaddrs.restype = None
    head = ctypes.POINTER(_Ifaddrs)()
    if libc.getifaddrs(ctypes.byref(head)) != 0:
        raise DecoError("cannot list network interfaces")
    try:
        current = head
        while current:
            entry = current.contents
            address, netmask = _ipv4(entry.ifa_addr), _ipv4(entry.ifa_netmask)
            up = bool(entry.ifa_flags & _UP) and not (entry.ifa_flags & _LOOPBACK)
            if address and netmask and up:
                yield address, netmask
            current = entry.ifa_next
    finally:
        libc.freeifaddrs(head)


def _ipv4(sockaddr: int) -> bytes | None:
    """Return the IPv4 address in a sockaddr, or None when it is not one."""
    if not sockaddr:
        return None
    raw = ctypes.string_at(sockaddr, 8)
    family = int.from_bytes(raw[_FAMILY], sys.byteorder)
    if family != socket.AF_INET:
        return None
    return raw[_ADDRESS]

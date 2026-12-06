"""Put the IoT and guest Wi-Fi networks of a TP-Link Deco mesh on their own VLANs.

For Decos that run in access point mode.
"""

import argparse
import ipaddress
import os
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from getpass import getpass
from pathlib import Path
from typing import Any, NoReturn

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from . import __version__, mesh
from .device import Deco, DecoError, KnownHosts, LoginError
from .find import find_decos
from .mesh import Connect, Readiness, Status, Step, Unit
from .tmp import Opcode, ProtocolError, RequestError

CONFIG_HOME = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
KNOWN_HOSTS = CONFIG_HOME / "deco-vlan" / "known_hosts"
NETWORKS = {"iot": "IoT", "guest": "Guest"}
VLAN_MIN = 5
VLAN_MAX = 4094
_ON = frozenset({"1", "true", "yes", "on"})

out = Console(highlight=False)
err = Console(highlight=False, stderr=True)


@dataclass
class Login:
    """The options every command shares: who logs in, and how host keys are treated."""

    email: str | None
    password_file: Path | None
    new_host_key: bool

    def connector(self) -> Connect:
        """Ask for whatever is missing, once, and return a function that opens a Deco."""
        email = self.email or _prompt("TP-Link ID e-mail")
        if self.password_file:
            if not self.password_file.is_file():
                fail(f"no password file at {self.password_file}")
            password = self.password_file.read_text().strip("\r\n")
        elif os.environ.get("DECO_VLAN_PASSWORD"):
            password = os.environ["DECO_VLAN_PASSWORD"]
        else:
            password = _prompt("TP-Link ID password", secret=True)
        known_hosts = KnownHosts(KNOWN_HOSTS, accept_changed=self.new_host_key)
        # Discovery talks to every unit at once. The questions have to stay one at a time.
        prompt_lock = threading.Lock()

        def connect(host: str) -> Deco:
            def confirm(message: str) -> bool:
                with prompt_lock, _without_spinner():
                    err.print(escape(message))
                    err.print("Send the password to this Deco? [y/N] ", end="")
                    return input().strip().lower() in {"y", "yes"}

            return Deco(host, email, password, known_hosts, confirm=confirm)

        return connect


@contextmanager
def _without_spinner() -> Iterator[None]:
    """Stop the status spinner so a question is not drawn over."""
    live = err._live_stack[-1] if err._live_stack else None
    if live is not None:
        live.stop()
    try:
        yield
    finally:
        if live is not None:
            live.start()


def _prompt(text: str, *, secret: bool = False) -> str:
    if secret:
        return getpass(f"{text}: ")
    err.print(f"{text}: ", end="")
    return input().strip()


def parse(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse the command line. Defaults come from the environment."""
    return build_parser().parse_args(argv)


def build_parser() -> argparse.ArgumentParser:
    """Build the parser. Each option has a short form, a long form and a variable."""
    parser = argparse.ArgumentParser(
        prog="tplink-deco-vlan",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Every command accepts -H/--host, -e/--email, -p/--password-file,\n"
            "-k/--new-host-key and -V/--version.\n"
            "The TP-Link ID password is DECO_VLAN_PASSWORD, or it is asked for.\n"
            "It is never a command-line option."
        ),
    )
    _version(parser)
    common = shared_options()
    commands = parser.add_subparsers(dest="command", required=True)
    add_status(commands, common)
    add_check(commands, common)
    add_install(commands, common)
    add_uninstall(commands, common)
    add_auto_update(commands, common)
    add_run(commands, common)
    add_read(commands, common)
    return parser


def shared_options() -> argparse.ArgumentParser:
    """Options every command accepts."""
    parser = argparse.ArgumentParser(add_help=False)
    _version(parser)
    parser.add_argument(
        "-H",
        "--host",
        default=os.environ.get("DECO_VLAN_HOST"),
        metavar="HOST",
        help=_env(
            "Address of one Deco. Mesh commands scan the local network when this is omitted.",
            "DECO_VLAN_HOST",
        ),
    )
    parser.add_argument(
        "-e",
        "--email",
        default=os.environ.get("DECO_VLAN_EMAIL"),
        metavar="ADDRESS",
        help=_env("TP-Link ID e-mail. Asked for when missing.", "DECO_VLAN_EMAIL"),
    )
    parser.add_argument(
        "-p",
        "--password-file",
        type=Path,
        default=_password_file(),
        metavar="FILE",
        help=_env(
            "File holding the TP-Link ID password. Asked for when missing.",
            "DECO_VLAN_PASSWORD_FILE",
        ),
    )
    parser.add_argument(
        "-k",
        "--new-host-key",
        action="store_true",
        default=_flag("DECO_VLAN_NEW_HOST_KEY"),
        help=_env(
            "Ask before accepting a changed host key. A Deco makes a new one at every boot. "
            "The password is sent only after you agree.",
            "DECO_VLAN_NEW_HOST_KEY",
        ),
    )
    return parser


def add_status(commands: Any, common: argparse.ArgumentParser) -> None:
    parser = commands.add_parser(
        "status",
        parents=[common],
        help="Show every unit of the mesh and what its watcher is doing.",
    )
    _only(parser)
    parser.set_defaults(func=command_status)


def add_check(commands: Any, common: argparse.ArgumentParser) -> None:
    parser = commands.add_parser(
        "check",
        parents=[common],
        help="Show whether every unit has what the watcher needs.",
        description=(
            "Show whether every unit has what the watcher needs. Nothing is installed. "
            "The check reads the tools and files the watcher uses. It also writes and removes "
            "one file under /tp_data/user_data, and it adds and removes an ingress filter on "
            "the loopback interface. The first run can take two minutes, while cron starts "
            "a runner."
        ),
    )
    _only(parser)
    parser.set_defaults(func=command_check)


def add_install(commands: Any, common: argparse.ArgumentParser) -> None:
    parser = commands.add_parser(
        "install",
        parents=[common],
        help="Install on every unit of the mesh, or change an installation.",
        description=(
            "Install on every unit of the mesh, or change an installation. "
            "A network that is given no VLAN ID stays in, or returns to, the LAN. "
            "The units are checked first. Nothing is written when a unit is missing "
            "something the watcher needs."
        ),
    )
    parser.add_argument(
        "-i",
        "--iot",
        type=vlan_id,
        default=_vlan("DECO_VLAN_IOT"),
        metavar="VLAN",
        help=_env(f"VLAN ID for the IoT network. {vlan_help()}", "DECO_VLAN_IOT"),
    )
    parser.add_argument(
        "-g",
        "--guest",
        type=vlan_id,
        default=_vlan("DECO_VLAN_GUEST"),
        metavar="VLAN",
        help=_env(f"VLAN ID for the guest network. {vlan_help()}", "DECO_VLAN_GUEST"),
    )
    _only(parser)
    parser.set_defaults(func=command_install)


def add_uninstall(commands: Any, common: argparse.ArgumentParser) -> None:
    parser = commands.add_parser(
        "uninstall",
        parents=[common],
        help="Remove from every unit. Both networks return to the LAN.",
    )
    _only(parser)
    parser.set_defaults(func=command_uninstall)


def add_auto_update(commands: Any, common: argparse.ArgumentParser) -> None:
    parser = commands.add_parser(
        "auto-update",
        parents=[common],
        help="Show or set automatic firmware updates, a setting of the whole mesh.",
    )
    parser.add_argument(
        "-s",
        "--set",
        choices=("on", "off"),
        default=_choice("DECO_VLAN_AUTO_UPDATE", frozenset({"on", "off"})),
        help=_env(
            "Turn automatic updates on or off. Omit this to show the setting.",
            "DECO_VLAN_AUTO_UPDATE",
        ),
    )
    parser.set_defaults(func=command_auto_update)


def add_run(commands: Any, common: argparse.ArgumentParser) -> None:
    parser = commands.add_parser(
        "run", parents=[common], help="Run a shell command as root on one unit."
    )
    parser.add_argument(
        "-t",
        "--timeout",
        type=int,
        default=_number("DECO_VLAN_TIMEOUT", 60),
        metavar="SECONDS",
        help=_env("Seconds to wait for the command.", "DECO_VLAN_TIMEOUT"),
    )
    parser.add_argument(
        "command", nargs=argparse.REMAINDER, help="Shell command, after the options."
    )
    parser.set_defaults(func=command_run)


def add_read(commands: Any, common: argparse.ArgumentParser) -> None:
    parser = commands.add_parser("read", parents=[common], help="Print a file from one unit.")
    parser.add_argument("path", help="File on the Deco.")
    parser.set_defaults(func=command_read)


def _version(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-V", "--version", action="version", version=__version__)


def _only(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-o",
        "--only",
        action="append",
        default=None,
        metavar="ADDRESS",
        help=_env("Limit to this unit. Repeat the option for several units.", "DECO_VLAN_ONLY"),
    )


def _env(text: str, variable: str) -> str:
    return f"{text} [{variable}]"


def vlan_help() -> str:
    return "From 5 to 4094. 1 is the LAN, and 2-4 are the switch's own port VLANs."


def vlan_id(text: str) -> int:
    """Return a VLAN ID the watcher is allowed to create."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("a VLAN ID is a number from 5 to 4094") from None
    if value < VLAN_MIN or value > VLAN_MAX:
        raise argparse.ArgumentTypeError("a VLAN ID is a number from 5 to 4094")
    return value


def _flag(name: str) -> bool:
    return os.environ.get(name, "").lower() in _ON


def _password_file() -> Path | None:
    raw = os.environ.get("DECO_VLAN_PASSWORD_FILE")
    return Path(raw) if raw else None


def _vlan(name: str) -> int | None:
    raw = os.environ.get(name)
    if not raw:
        return None
    try:
        return vlan_id(raw)
    except argparse.ArgumentTypeError as error:
        fail(f"{name}: {error}")


def _number(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        fail(f"{name} is not a number")


def _choice(name: str, choices: frozenset[str]) -> str | None:
    raw = os.environ.get(name) or None
    if raw is not None and raw not in choices:
        fail(f"{name} is {' or '.join(sorted(choices))}")
    return raw


def selected(args: argparse.Namespace) -> list[str]:
    """Return the units a command is limited to. The option wins over the variable."""
    if args.only:
        return list(args.only)
    raw = os.environ.get("DECO_VLAN_ONLY", "")
    return [part for part in raw.replace(",", " ").split() if part]


def command_status(args: argparse.Namespace) -> None:
    show(discover(login_from(args), args.host, selected(args)))


def command_check(args: argparse.Namespace) -> None:
    units = discover(login_from(args), args.host, selected(args))
    with err.status("Checking each unit, which can take two minutes..."):
        reports = mesh.examine(units)
    show_readiness(reports)
    if any(not report.ready for report in reports):
        sys.exit(1)


def command_install(args: argparse.Namespace) -> None:
    if args.iot is None and args.guest is None:
        fail("give at least one of -i and -g")
    if args.iot == args.guest:
        fail("the two networks need different VLAN IDs")
    units = discover(login_from(args), args.host, selected(args))
    require(units)
    with progress() as step:
        mesh.install(units, args.iot, args.guest, step)
    show(units)


def command_uninstall(args: argparse.Namespace) -> None:
    units = discover(login_from(args), args.host, selected(args))
    with progress() as step:
        removed = mesh.uninstall(units, step)
    for unit in units:
        out.print(f"{unit.ip}  {'uninstalled' if unit in removed else '[dim]was not installed[/]'}")


def command_auto_update(args: argparse.Namespace) -> None:
    deco = next(unit.deco for unit in discover(login_from(args), args.host, None) if unit.main)
    setting = deco.call(Opcode.AUTO_UPDATE_GET)
    if args.set:
        setting = {
            "enable_auto_update": args.set == "on",
            "time_begin": int(setting["time_begin"]),
            "time_end": int(setting["time_end"]),
        }
        deco.call(Opcode.AUTO_UPDATE_SET, setting)
        setting = deco.call(Opcode.AUTO_UPDATE_GET)
    enabled = setting["enable_auto_update"]
    out.print(f"Automatic firmware updates are [bold]{'on' if enabled else 'off'}[/].")


def command_run(args: argparse.Namespace) -> None:
    host = one_host(args.host)
    command = list(args.command)
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        fail("give the shell command after the options")
    connect = login_from(args).connector()
    with err.status("Starting a command runner, which can take two minutes..."):
        deco = connect(host)
        deco.start_runner()
    code, output = deco.run(" ".join(command), args.timeout)
    sys.stdout.write(output)
    sys.exit(code)


def command_read(args: argparse.Namespace) -> None:
    host = one_host(args.host)
    data = login_from(args).connector()(host).read(args.path)
    if data is None:
        fail(f"{host}: cannot read {args.path}")
    sys.stdout.buffer.write(data)


def one_host(host: str | None) -> str:
    """Return the address of the one unit `run` and `read` talk to."""
    if not host:
        fail("pass -H with the address of the Deco")
    return host


def login_from(args: argparse.Namespace) -> Login:
    return Login(args.email, args.password_file, args.new_host_key)


def host_of(host: str | None) -> str:
    """Use the given address, or the lowest Deco found on the local network."""
    if host:
        return host
    with err.status("Looking for a Deco on the local network..."):
        scan = find_decos()
    if not scan.found:
        if scan.skipped:
            fail(f"no Deco on a network small enough to scan; pass an address ({scan.skipped[0]})")
        fail("no Deco answered on this network; pass an address")
    chosen, *rest = sorted(scan.found, key=ipaddress.IPv4Address)
    if rest:
        err.print(f"Using {chosen}  [dim](also {', '.join(rest)})[/]")
    else:
        err.print(f"Using {chosen}")
    return chosen


def discover(login: Login, host: str | None, only: list[str] | None) -> list[Unit]:
    host = host_of(host)
    connect = login.connector()
    with err.status("Connecting to the mesh..."):
        return mesh.discover(host, connect, only or ())


def require(units: list[Unit]) -> None:
    """Stop, and say why, when a unit is missing something the watcher needs."""
    with err.status("Checking each unit, which can take two minutes..."):
        reports = mesh.examine(units, keep_runners=True)
    if all(report.ready for report in reports):
        return
    for report in reports:
        if report.ready:
            continue
        err.print(f"[red]refusing[/]  {report.unit.ip}")
        for line in report.lines:
            kind, _detail = split_result(line)
            if kind != "ok":
                err.print(f"  {escape(line)}")
    for unit in units:
        unit.deco.stop_runner()
    fail("nothing was installed")


def show_readiness(reports: list[Readiness]) -> None:
    """Print each unit's prerequisite report."""
    for index, report in enumerate(reports):
        if index:
            out.print()
        out.print(f"[bold]{report.unit.ip}[/]  {role(report.unit)}  {device(report.unit)}")
        for line in report.lines:
            kind, detail = split_result(line)
            color = "green" if kind == "ok" else "red"
            out.print(f"  [{color}]{kind:<7}[/]  {escape(detail)}")


def split_result(line: str) -> tuple[str, str]:
    kind, separator, detail = line.partition(" ")
    if separator and kind in {"ok", "missing", "bad"}:
        return kind, detail
    return "bad", line


@contextmanager
def progress() -> Iterator[Step]:
    """Show a spinner whose text follows the steps of a long operation."""
    with err.status("") as spinner:
        yield lambda text: spinner.update(f"{text}...")


def show(units: list[Unit]) -> None:
    """Print one row per unit, with a column for every network that is set up somewhere."""
    with err.status("Reading the state of each unit..."):
        states = [unit.status() for unit in units]
    shown = {name: ids for name in NETWORKS if (ids := vlan_ids(states, name))}
    table = Table(box=None, header_style="bold", pad_edge=False, padding=(0, 2, 0, 0))
    for column in ("Unit", "Role", "Device", "Watcher", "Uplink"):
        table.add_column(column, no_wrap=True)
    for name, ids in shown.items():
        table.add_column(f"{NETWORKS[name]} {ids}", no_wrap=True)
    for unit, state in zip(units, states, strict=True):
        cells = [unit.ip, role(unit), device(unit), watcher(state), uplink(state)]
        table.add_row(*cells, *(radios(state, name) for name in shown))
    out.print(table)


def vlan_ids(states: list[Status], name: str) -> str:
    """Give the VLAN ID a network has across the units, or all of them if the units differ."""
    ids = {network.vlan for state in states if (network := state.network(name))}
    return "/".join(map(str, sorted(ids)))


def role(unit: Unit) -> str:
    """Say where the unit sits in the mesh: main, on a cable, or so many wireless hops out."""
    if unit.main:
        return "main"
    if unit.wired_backhaul:
        return "wired"
    return f"{unit.level} hop{'' if unit.level == 1 else 's'}"


def uplink(state: Status) -> str:
    if not state.alive:
        return ""
    return escape(state.uplink) if state.uplink else "[red]none[/]"


def device(unit: Unit) -> str:
    """Describe the unit by its model, revision and firmware."""
    parts = [unit.model]
    if unit.hardware not in ("", "?"):
        parts.append(f"v{unit.hardware}")
    if unit.firmware not in ("", "?"):
        parts.append(unit.firmware)
    return escape(" ".join(parts))


def watcher(state: Status) -> str:
    if not state.installed:
        return "[dim]not installed[/]"
    if not state.alive:
        return "[red]not running[/]"
    shown = escape(state.state)
    text = f"[green]{shown}[/]" if state.state == "active" else f"[yellow]{shown}[/]"
    if state.version != __version__:
        text += f" [yellow](version {escape(state.version)})[/]"
    return text


def radios(state: Status, name: str) -> str:
    """List the radios of a network: green in the VLAN bridge, red when still in the LAN."""
    network = state.network(name)
    if not state.alive:
        return ""
    if network is None:
        return "[yellow]not set up[/]"
    if not network.radios:
        return "[dim]switched off[/]"
    text = " ".join(
        f"[green]{escape(radio)}[/]"
        if radio in network.members
        else f"[red]{escape(radio)} (in the LAN)[/]"
        for radio in network.radios
    )
    if name == "guest" and not network.isolated:
        text += " [yellow](local access)[/]"
    return text


def fail(message: str) -> NoReturn:
    err.print(f"[red]error[/]  {escape(message)}")
    sys.exit(1)


def load_dotenv() -> None:
    """Read a checkout `.env` into the environment. Variables already set win."""
    seen: set[Path] = set()
    for directory in (Path.cwd(), Path(__file__).resolve().parent.parent):
        path = directory / ".env"
        if path.is_file() and path.resolve() not in seen:
            seen.add(path.resolve())
            for key, value in _env_assignments(path):
                os.environ.setdefault(key, value)


def _unquote(value: str) -> str:
    for quote in "'\"":
        if value.startswith(quote) and value.endswith(quote):
            return value[1:-1]
    return value


def _env_assignments(path: Path) -> Iterator[tuple[str, str]]:
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if line.startswith("export "):
            line = line.removeprefix("export ").strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = _unquote(value.strip())
        if key:
            yield key, value


def main(argv: list[str] | None = None) -> None:
    load_dotenv()
    try:
        args = parse(argv)
        args.func(args)
    except LoginError as e:
        fail(f"{e}. Stopping: ten rejected logins lock a unit for two hours.")
    except (DecoError, ProtocolError, RequestError, OSError) as e:
        fail(str(e))

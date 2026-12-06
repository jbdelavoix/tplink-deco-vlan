"""The prerequisite probe, against the same captured tool output as the watcher."""

import os
import subprocess
from pathlib import Path

from deco_vlan.device import DecoError
from deco_vlan.mesh import Readiness, Unit, examine

FIXTURES = Path(__file__).parent / "fixtures"
SCRIPT = Path(__file__).parents[1] / "deco_vlan" / "payload" / "check.sh"

COMMANDS = (
    "brctl",
    "vconfig",
    "ifconfig",
    "ip",
    "hostapd_cli",
    "logger",
    "saveconfig",
)


def stub(directory: Path, name: str, body: str = "exit 0\n") -> None:
    path = directory / name
    path.write_text(f"#!/bin/sh\n{body}")
    path.chmod(0o755)


def passing(tmp_path: Path) -> dict[str, str]:
    """Build the environment of a unit that has every prerequisite."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name in COMMANDS:
        stub(bindir, name)
    stub(bindir, "hyctl", f'cat "{FIXTURES / "hyctl-show-main.txt"}"\n')
    stub(bindir, "ssdk_sh", f'cat "{FIXTURES / "ssdk-vlan-entry-show.txt"}"\n')
    stub(bindir, "swconfig", "exit 1\n")
    stub(bindir, "ebtables", "exit 1\n")
    stub(bindir, "iptables", "exit 1\n")
    stub(bindir, "ip6tables", "exit 1\n")
    stub(bindir, "tc", "exit 0\n")
    stub(
        bindir,
        "uci",
        """
case "$*" in
  "-q get sysmode.sysmode.mode") printf '%s\\n' "$DECO_CHECK_MODE" ;;
  "-q show wireless") cat "$DECO_CHECK_WIRELESS" ;;
  "-q show firewall") echo firewall.ok=1 ;;
  "-q get wireless."*.device) echo wifi0 ;;
esac
exit 0
""",
    )
    (tmp_path / "work_mode").write_text('{"work_mode":"FAP"}\n')
    port = tmp_path / "br-lan" / "brif" / "eth0.1"
    port.mkdir(parents=True)
    (port / "isolated").write_text("0\n")
    (tmp_path / "gw_mac").write_text("aa:bb:cc:dd:ee:ff\n")
    (tmp_path / "user_data").mkdir()
    (tmp_path / "crontabs").mkdir()
    proc = tmp_path / "proc" / "1"
    proc.mkdir(parents=True)
    (proc / "cmdline").write_text("crond")
    (tmp_path / "net" / "ath08").mkdir(parents=True)
    (tmp_path / "run" / "hostapd-wifi0").mkdir(parents=True)
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bindir}:{env['PATH']}",
            "DECO_CHECK_MODE": "AP",
            "DECO_CHECK_WIRELESS": str(FIXTURES / "uci-show-wireless.txt"),
            "DECO_VLAN_WORK_MODE": str(tmp_path / "work_mode"),
            "DECO_VLAN_BR_LAN": str(tmp_path / "br-lan"),
            "DECO_VLAN_GW_MAC": str(tmp_path / "gw_mac"),
            "DECO_VLAN_USER_DATA": str(tmp_path / "user_data"),
            "DECO_VLAN_CRONTABS": str(tmp_path / "crontabs"),
            "DECO_VLAN_PROC": str(tmp_path / "proc"),
            "DECO_VLAN_NET": str(tmp_path / "net"),
            "DECO_VLAN_HOSTAPD_RUN": str(tmp_path / "run"),
        }
    )
    return env


def invoke(env: dict[str, str]) -> list[str]:
    result = subprocess.run(
        ["sh", str(SCRIPT)], env=env, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.splitlines()


def test_a_unit_with_every_prerequisite_passes(tmp_path: Path) -> None:
    env = passing(tmp_path)
    lines = invoke(env)
    assert not [line for line in lines if not line.startswith("ok ")]
    assert "ok hyctl lists 7 backhaul links" in lines
    assert "ok switch via ssdk" in lines
    assert "ok hostapd sockets" in lines
    assert "ok tc u32 ingress filter" in lines
    assert not (Path(env["DECO_VLAN_USER_DATA"]) / ".deco-vlan-check").exists()


def test_router_mode_is_reported(tmp_path: Path) -> None:
    env = passing(tmp_path)
    env["DECO_CHECK_MODE"] = "Router"
    lines = invoke(env)
    assert "bad sysmode is Router, not access point" in lines
    assert "ok command uci" in lines


def test_a_switch_table_that_is_not_ssdk_fails(tmp_path: Path) -> None:
    env = passing(tmp_path)
    stub(Path(env["PATH"].split(":")[0]), "ssdk_sh", "echo Realtek\n")
    assert "bad switch vlan table" in invoke(env)


def test_swconfig_is_accepted_when_ssdk_has_no_vlan_table(tmp_path: Path) -> None:
    env = passing(tmp_path)
    bindir = Path(env["PATH"].split(":")[0])
    stub(bindir, "ssdk_sh", "echo 'This request is not support'\n")
    stub(
        bindir,
        "swconfig",
        """
case "$*" in
  list) printf '%s\\n' 'Found: switch0 - QCA MP' 'Found: switch1 - RTL8367SC' ;;
  "dev switch0 get enable_vlan") echo 0 ;;
  "dev switch1 get enable_vlan") echo 1 ;;
  "dev switch1 vlan 4 get ports") echo '2 6t' ;;
esac
exit 0
""",
    )
    assert "ok switch via swconfig" in invoke(env)


def test_a_missing_switch_tool_is_named(tmp_path: Path) -> None:
    env = passing(tmp_path)
    bindir = Path(env["PATH"].split(":")[0])
    (bindir / "ssdk_sh").unlink()
    (bindir / "swconfig").unlink()
    lines = invoke(env)
    assert "missing switch tool" in lines
    assert not any("switch via" in line for line in lines)


def test_hyctl_output_without_a_backhaul_link_fails(tmp_path: Path) -> None:
    env = passing(tmp_path)
    stub(Path(env["PATH"].split(":")[0]), "hyctl", "echo header only\n")
    assert "bad hyctl show lists no backhaul link" in invoke(env)


def test_tc_probe_uses_the_watchers_filter_and_removes_it(tmp_path: Path) -> None:
    env = passing(tmp_path)
    log = tmp_path / "tc.log"
    stub(
        Path(env["PATH"].split(":")[0]),
        "tc",
        f"""
printf '%s\\n' "$*" >> "{log}"
case $1 in
  filter) exit 1 ;;
esac
exit 0
""",
    )
    assert "bad uplink filter" in invoke(env)
    text = log.read_text()
    assert "qdisc add dev lo handle ffff: ingress" in text
    assert "at -8" in text
    assert "qdisc del dev lo ingress" in text


def test_missing_bridge_isolation_is_reported(tmp_path: Path) -> None:
    env = passing(tmp_path)
    (tmp_path / "br-lan" / "brif" / "eth0.1" / "isolated").unlink()
    assert "missing bridge port isolation" in invoke(env)


def test_isolate_mode_counts_as_bridge_isolation(tmp_path: Path) -> None:
    env = passing(tmp_path)
    port = tmp_path / "br-lan" / "brif" / "eth0.1"
    (port / "isolated").unlink()
    (port / "isolate_mode").write_text("0\n")
    assert "ok bridge port isolation" in invoke(env)


def test_iptables_covers_the_uplink_when_tc_and_ebtables_do_not(tmp_path: Path) -> None:
    env = passing(tmp_path)
    bindir = Path(env["PATH"].split(":")[0])
    stub(bindir, "tc", "exit 1\n")
    log = tmp_path / "ipt.log"
    stub(bindir, "iptables", f'printf \'%s\\n\' "$*" >> "{log}"\nexit 0\n')
    lines = invoke(env)
    assert "ok uplink filter via iptables" in lines
    text = log.read_text()
    assert "--physdev-in eth0.1" in text
    assert "-X dvprobe" in text
    assert "FORWARD" not in text


def test_ebtables_covers_isolation_and_the_uplink_filter(tmp_path: Path) -> None:
    env = passing(tmp_path)
    bindir = Path(env["PATH"].split(":")[0])
    (tmp_path / "br-lan" / "brif" / "eth0.1" / "isolated").unlink()
    stub(bindir, "tc", "exit 1\n")
    log = tmp_path / "eb.log"
    stub(bindir, "ebtables", f'printf \'%s\\n\' "$*" >> "{log}"\nexit 0\n')
    lines = invoke(env)
    assert "ok bridge isolation via ebtables" in lines
    assert "ok uplink filter via ebtables" in lines
    text = log.read_text()
    assert "--logical-in br-lan" in text
    assert "-X dv-probe" in text


def test_a_missing_router_address_file_is_reported(tmp_path: Path) -> None:
    env = passing(tmp_path)
    env["DECO_VLAN_GW_MAC"] = str(tmp_path / "absent")
    assert "missing /proc/hyfi_filter/gw_mac" in invoke(env)


def test_user_data_that_is_not_a_directory_is_reported(tmp_path: Path) -> None:
    env = passing(tmp_path)
    path = tmp_path / "not-a-dir"
    path.write_text("x")
    env["DECO_VLAN_USER_DATA"] = str(path)
    assert "missing /tp_data/user_data is writable" in invoke(env)


def test_crond_that_is_not_running_is_reported(tmp_path: Path) -> None:
    env = passing(tmp_path)
    (tmp_path / "proc" / "1" / "cmdline").unlink()
    assert "missing crond is running" in invoke(env)


def test_a_radio_without_a_hostapd_socket_is_named(tmp_path: Path) -> None:
    env = passing(tmp_path)
    (tmp_path / "run" / "hostapd-wifi0").rmdir()
    assert "missing hostapd socket for ath08" in invoke(env)


def test_hostapd_is_fine_while_the_networks_are_switched_off(tmp_path: Path) -> None:
    env = passing(tmp_path)
    (tmp_path / "net" / "ath08").rmdir()
    assert "ok hostapd sockets, no IoT or guest radio is up" in invoke(env)


def test_readiness_needs_every_line_to_be_ok() -> None:
    unit = Unit(object(), True, 0, "X50", "1", "1.4.5", False)
    assert Readiness(unit, ("ok access point mode",)).ready
    assert not Readiness(unit, ()).ready
    assert not Readiness(unit, ("ok access point mode", "missing command ssdk_sh")).ready
    assert not Readiness(unit, ("ok access point mode", "hello")).ready


class Runner:
    def __init__(self, result: tuple[int, str] | Exception) -> None:
        self.result = result
        self.calls: list[str] = []
        self.script = ""

    def start_runner(self) -> None:
        self.calls.append("start")

    def stop_runner(self) -> None:
        self.calls.append("stop")

    def run(self, script: str, timeout: float = 60) -> tuple[int, str]:
        self.calls.append("run")
        self.script = script
        assert timeout == 60
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def unit_with(runner: Runner) -> Unit:
    return Unit(runner, True, 0, "X50", "1", "1.4.5", False)


def test_examine_runs_the_probe_and_stops_the_runner() -> None:
    runner = Runner((0, "ok access point mode\n"))
    report = examine([unit_with(runner)])[0]
    assert report.ready
    assert runner.script == SCRIPT.read_text()
    assert runner.calls == ["start", "run", "stop"]


def test_examine_can_leave_the_runner_for_an_install() -> None:
    runner = Runner((0, "ok access point mode\n"))
    examine([unit_with(runner)], keep_runners=True)
    assert runner.calls == ["start", "run"]


def test_examine_reports_a_probe_that_exits_with_an_error() -> None:
    runner = Runner((1, "boom\n"))
    report = examine([unit_with(runner)])[0]
    assert report.lines == ("bad prerequisite check exited 1: boom",)


def test_examine_reports_a_runner_that_does_not_answer() -> None:
    runner = Runner(DecoError("192.168.1.20: command did not finish within 60 s"))
    report = examine([unit_with(runner)])[0]
    assert report.lines == ("bad 192.168.1.20: command did not finish within 60 s",)
    assert runner.calls[-1] == "stop"

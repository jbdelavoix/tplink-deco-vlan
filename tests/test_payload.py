"""The watcher's parsers against output captured from a Deco BE63 V2.6, firmware 1.3.5.

The watcher depends on the output format of the firmware's own tools. These tests load the
script as a library and put stand-ins for those tools on the PATH that print the captures.
"""

import os
import subprocess
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
SCRIPT = Path(__file__).parents[1] / "deco_vlan" / "payload" / "deco-vlan.sh"


@pytest.fixture
def run(tmp_path):
    """Run shell code with the watcher's functions defined and stand-in tools on the PATH."""

    def stand_in(name, fixture):
        tool = tmp_path / name
        tool.write_text(f'#!/bin/sh\ncat "{FIXTURES / fixture}"\n')
        tool.chmod(0o755)

    def run(code, **tools):
        for name, fixture in tools.items():
            stand_in(name, fixture)
        result = subprocess.run(
            ["sh", "-c", f'. "{SCRIPT}"\n{code}'],
            env={"DECO_VLAN_LIB": "1", "PATH": f"{tmp_path}:{os.environ['PATH']}"},
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout.strip()

    return run


def test_backhaul_links_of_a_satellite(run):
    assert run("backhaul", hyctl="hyctl-show-satellite.txt").splitlines() == [
        "ath23 norelay enable",
        "ath22 relay enable",
        "ath13 norelay disable",
        "ath03 norelay disable",
        "ath12 relay enable",
        "ath02 relay enable",
        "eth1.4 relay enable",
        "eth1.3 relay enable",
        "eth0.2 relay enable",
        "eth0.1 relay enable",
    ]


def test_satellite_uses_the_one_uplink_the_mesh_broadcasts_on(run):
    out = run('sort_backhaul; echo "$uplink|$children"', hyctl="hyctl-show-satellite.txt")
    assert out == "ath23| ath22 ath12 ath02"


def test_satellite_on_a_cable_uses_the_port_the_mesh_broadcasts_on(run):
    out = run('sort_backhaul; echo "$uplink|$children"', hyctl="hyctl-show-wired.txt")
    assert out == "eth1.4| ath22 ath12 ath02"


def test_main_unit_has_children_and_no_uplink_radio(run):
    out = run('sort_backhaul; echo "$uplink|$children"', hyctl="hyctl-show-main.txt")
    assert out == "| ath22 ath12 ath02"


def test_last_view_stands_when_the_mesh_tool_prints_nothing(run):
    code = 'hyctl() { :; }; children=" ath22" uplink=ath23; links || echo "$uplink|$children"'
    assert run(code) == "ath23| ath22"


def test_satellite_on_a_radio_forgets_its_cable(run):
    out = run('CABLE=eth0.1; links; echo "$uplink|$CABLE"', hyctl="hyctl-show-satellite.txt")
    assert out == "ath23|"


def test_unit_without_an_uplink_radio_uses_the_port_towards_the_gateway(run):
    code = 'wired_uplink() { echo eth0.1; }; links; echo "$uplink"'
    assert run(code, hyctl="hyctl-show-main.txt") == "eth0.1"


def test_cable_stays_known_while_the_gateway_is_not_seen(run):
    code = 'wired_uplink() { return 1; }; CABLE=eth0.1 TICK=1; links; echo "$uplink"'
    assert run(code, hyctl="hyctl-show-main.txt") == "eth0.1"


def test_no_uplink_without_a_radio_or_a_cable(run):
    code = 'wired_uplink() { return 1; }; links; echo "[$uplink]"'
    assert run(code, hyctl="hyctl-show-main.txt") == "[]"


@pytest.mark.parametrize(
    ("vlan", "kind", "mask"),
    [
        ("1", "tagged", "0x20"),
        ("1", "untagged", "0x2"),
        ("4", "untagged", "0x10"),
        ("70", "tagged", "0x22"),
        ("7", "tagged", ""),
    ],
)
def test_switch_members(run, vlan, kind, mask):
    code = f"ssdk_sh vlan entry show | switch_members {vlan} {kind}"
    assert run(code, ssdk_sh="ssdk-vlan-entry-show.txt") == mask


GUARD = """
ROUTER="{router}" BR=br-guest ISOLATE={isolate}
log() {{ :; }}
cat() {{ echo 0x3; }}
brctl() {{ printf '  {port}\\ta4:f8:ff:1e:ae:60\\tno\\t   0.11\\n'; }}
tc() {{ case "$1 $2" in "filter show") {shown} ;; "qdisc del") return 1 ;; *) echo "$*" ;; esac; }}
guard eth1.80
"""


@pytest.fixture
def guard(run, tmp_path):
    """Run the filter for guests on an uplink that is bridge port 3, with tc recorded."""
    router = tmp_path / "gw_mac"
    router.write_text("A4:F8:FF:1E:AE:60\n")

    def guard(isolate=1, port=3, shown=":", mac="A4:F8:FF:1E:AE:60\n"):
        router.write_text(mac)
        code = GUARD.format(router=router, isolate=isolate, port=port, shown=shown)
        return run(code).splitlines()

    return guard


def test_isolated_network_hears_only_the_router_through_its_uplink(guard):
    rule = "filter add dev eth1.80 parent ffff: prio {} protocol all u32 match {}"
    assert guard() == [
        "qdisc add dev eth1.80 handle ffff: ingress",
        rule.format(1, "u32 0xa4f8ff1e 0xffffffff at -8 match u16 0xae60 0xffff at -4 action ok"),
        rule.format(2, "u32 0 0 at 0 action drop"),
    ]


def test_uplink_drops_every_frame_until_the_router_address_is_known(guard):
    assert guard(mac="") == [
        "qdisc add dev eth1.80 handle ffff: ingress",
        (
            "filter add dev eth1.80 parent ffff: prio 2 protocol all u32 "
            "match u32 0 0 at 0 action drop"
        ),
    ]


def test_no_filter_for_a_network_that_is_not_isolated(guard):
    assert guard(isolate=0) == []


def test_filter_that_is_in_place_is_left_alone(guard):
    shown = "echo 'match a4f8ff1e/ffffffff at -8'; echo 'match ae600000/ffff0000 at -4'"
    assert guard(shown=shown) == []


@pytest.mark.parametrize(("mask", "port"), [("0x2", "1"), ("0x20", "5"), ("0x1", "0")])
def test_port_of(run, mask, port):
    assert run(f"port_of {mask}") == port


@pytest.mark.parametrize(
    ("kinds", "radios"),
    [
        ("iot", "ath08 ath18"),
        ("guest owe_guest", "ath01 ath11 ath21 ath07 ath17"),
        ("nothing", ""),
    ],
)
def test_radios_by_kind_of_network(run, kinds, radios):
    assert run(f"radios {kinds}", uci="uci-show-wireless.txt") == radios


@pytest.mark.parametrize(("text", "role"), [('{"work_mode":"FAP","level":0}', "FAP"), ("", "")])
def test_role(run, tmp_path, text, role):
    (tmp_path / "work_mode").write_text(text)
    assert run(f'WORK_MODE="{tmp_path}/work_mode"; role') == role


def test_each_network_has_its_bridge_vlan_and_radios(run):
    code = """
        IOT_VLAN=70 GUEST_VLAN=80 IOT_RADIOS=ath08 GUEST_RADIOS='ath01 ath11'
        for network in $NETWORKS; do use $network; echo "$BR $VID $ISOLATE $RADIOS"; done
    """
    assert run(code).splitlines() == ["br-iot 70 0 ath08", "br-guest 80 1 ath01 ath11"]


def test_guests_are_not_isolated_when_the_app_allows_local_access(run, tmp_path):
    uci = tmp_path / "uci"
    uci.write_text('#!/bin/sh\n[ "$3" = wifi.guest.host_isolation ] && echo 0\n')
    uci.chmod(0o755)
    assert run('refresh; use guest; echo "$ISOLATE"') == "0"


def test_a_network_without_a_vlan_is_left_alone(run):
    assert run('IOT_VLAN=70; use guest; echo "[$VID]"') == "[]"


@pytest.mark.parametrize(
    "text",
    ["IOT_VLAN=70\nGUEST_VLAN=\nVERSION=1\n", "IOT_VLAN='70'\nGUEST_VLAN=''\nVERSION='1'\n"],
)
def test_vlan_ids_are_read_from_a_configuration_file(run, tmp_path, text):
    (tmp_path / "config").write_text(text)
    code = f'echo "[$(configured {tmp_path}/config iot)][$(configured {tmp_path}/config guest)]"'
    assert run(code) == "[70][]"


def test_switch_leaves_a_firmware_port_vlan_in_place(run):
    code = r"""
        log() { printf '%s\n' "$*"; }
        ssdk_sh() {
            if [ "$1 $2 $3" = "vlan entry show" ]; then
                printf '%s\n' \
                    '[vid]:1' '[tagged_member]:0x20    [untagged_member]:0x2' \
                    '[vid]:2' '[tagged_member]:0x20    [untagged_member]:0x4'
            fi
        }
        VID=2
        switch_vlan eth0.1 || true
        switch_vlan ath23 || true
    """
    out = run(code)
    assert out.count("firmware port VLAN") == 2
    assert "tagged on port" not in out
    assert "removed" not in out


def test_switch_recreates_a_vlan_that_has_no_untagged_member(run):
    code = r"""
        log() { printf '%s\n' "$*"; }
        ssdk_sh() {
            if [ "$1 $2 $3" = "vlan entry show" ]; then
                printf '%s\n' \
                    '[vid]:1' '[tagged_member]:0x20    [untagged_member]:0x2' \
                    '[vid]:70' '[tagged_member]:0x20    [untagged_member]:0x0'
            fi
        }
        VID=70
        switch_vlan eth0.1
        switch_vlan ath23
    """
    out = run(code)
    assert "VLAN 70 tagged on port" in out
    assert "VLAN 70 removed" in out
    assert "firmware" not in out


def test_swconfig_tags_the_uplink_port_and_the_cpu(run, tmp_path):
    log = tmp_path / "sw"
    code = rf"""
        log() {{ printf '%s\n' "$*"; }}
        ssdk_sh() {{ echo 'This request is not support'; }}
        swconfig() {{
            printf '%s\n' "$*" >> "{log}"
            case "$*" in
                list) printf '%s\n' 'Found: switch0 - QCA MP' 'Found: switch1 - RTL8367SC' ;;
                "dev switch0 get enable_vlan") echo 0 ;;
                "dev switch1 get enable_vlan") echo 1 ;;
                "dev switch1 vlan 4 get ports") echo '2 6t' ;;
                "dev switch1 vlan 70 get ports") echo ;;
            esac
        }}
        VID=70
        switch_vlan eth1.4
    """
    out = run(code)
    assert "VLAN 70 tagged on port 2 and CPU port 6" in out
    text = log.read_text()
    assert "dev switch1 vlan 70 set ports 2t 6t" in text
    assert "dev switch1 set apply" in text
    assert "dev switch0 vlan" not in text


def test_swconfig_leaves_a_firmware_port_vlan_in_place(run, tmp_path):
    log = tmp_path / "sw"
    code = rf"""
        log() {{ printf '%s\n' "$*"; }}
        ssdk_sh() {{ echo 'This request is not support'; }}
        swconfig() {{
            printf '%s\n' "$*" >> "{log}"
            case "$*" in
                list) echo 'Found: switch1 - RTL8367SC' ;;
                "dev switch1 get enable_vlan") echo 1 ;;
                "dev switch1 vlan 4 get ports") echo '2 6t' ;;
            esac
        }}
        VID=4
        switch_vlan eth1.4 || true
    """
    out = run(code)
    assert "firmware port VLAN" in out
    assert "set ports" not in log.read_text()


def test_swconfig_removes_a_tagged_vlan_when_the_uplink_is_a_radio(run, tmp_path):
    log = tmp_path / "sw"
    code = rf"""
        log() {{ printf '%s\n' "$*"; }}
        ssdk_sh() {{ echo 'This request is not support'; }}
        swconfig() {{
            printf '%s\n' "$*" >> "{log}"
            case "$*" in
                list) echo 'Found: switch1 - RTL8367SC' ;;
                "dev switch1 vlan 70 get ports") echo '2t 6t' ;;
            esac
        }}
        VID=70
        switch_vlan ath23
    """
    out = run(code)
    assert "VLAN 70 removed" in out
    text = log.read_text()
    assert "dev switch1 vlan 70 set ports" in text
    assert "dev switch1 set apply" in text


def test_ebtables_accepts_only_the_router_on_the_uplink(run, tmp_path):
    router = tmp_path / "gw"
    router.write_text("A4:F8:FF:1E:AE:60\n")
    log = tmp_path / "eb"
    code = rf"""
        log() {{ :; }}
        ebtables() {{ printf '%s\n' "$*" >> "{log}"; }}
        ROUTER="{router}" BR=br-guest ISOLATE=1
        eb_apply eth1.80
        eb_apply eth1.80
    """
    run(code)
    assert log.read_text().splitlines() == [
        "-N dv-guest",
        "-F dv-guest",
        "-A dv-guest -i eth1.80 -s a4:f8:ff:1e:ae:60 -j ACCEPT",
        "-A dv-guest -i eth1.80 -j DROP",
        "-A dv-guest -o eth1.80 -j ACCEPT",
        "-A dv-guest -j DROP",
        "-D FORWARD --logical-in br-guest -j dv-guest",
        "-A FORWARD --logical-in br-guest -j dv-guest",
    ]


def test_uplink_drops_every_frame_in_ebtables_until_the_router_is_known(run, tmp_path):
    router = tmp_path / "gw"
    router.write_text("\n")
    log = tmp_path / "eb"
    code = rf"""
        log() {{ :; }}
        ebtables() {{ printf '%s\n' "$*" >> "{log}"; }}
        ROUTER="{router}" BR=br-guest ISOLATE=1
        eb_apply eth1.80
    """
    run(code)
    lines = log.read_text().splitlines()
    assert "-A dv-guest -i eth1.80 -s" not in "\n".join(lines)
    assert "-A dv-guest -i eth1.80 -j DROP" in lines
    assert "-A dv-guest -o eth1.80 -j ACCEPT" in lines


def test_guard_uses_ebtables_when_the_u32_filter_is_refused(run, tmp_path):
    router = tmp_path / "gw"
    router.write_text("A4:F8:FF:1E:AE:60\n")
    log = tmp_path / "eb"
    code = rf"""
        log() {{ :; }}
        tc() {{ return 1; }}
        ebtables() {{ printf '%s\n' "$*" >> "{log}"; }}
        ROUTER="{router}" BR=br-guest ISOLATE=1
        guard eth1.80
    """
    run(code)
    assert "-s a4:f8:ff:1e:ae:60" in log.read_text()


def test_guard_uses_iptables_when_ebtables_has_no_kernel_table(run, tmp_path):
    router = tmp_path / "gw"
    router.write_text("A4:F8:FF:1E:AE:60\n")
    log = tmp_path / "ipt"
    code = rf"""
        log() {{ :; }}
        tc() {{ return 1; }}
        ebtables() {{ return 1; }}
        iptables() {{ printf '%s\n' "$*" >> "{log}"; }}
        ip6tables() {{ printf '%s\n' "v6 $*" >> "{log}"; }}
        ROUTER="{router}" BR=br-guest ISOLATE=1
        guard eth1.80
        guard eth1.80
    """
    run(code)
    lines = log.read_text().splitlines()
    rule = (
        "-A dvguest -m physdev --physdev-in eth1.80 -m mac ! --mac-source a4:f8:ff:1e:ae:60 -j DROP"
    )
    assert lines.count(rule) == 1
    assert "-I FORWARD 1 -j dvguest" in lines
    assert "v6 -I FORWARD 1 -j dvguest" in lines


def test_a_reboot_stays_stock_for_five_minutes_and_a_later_start_does_not(run):
    assert run("boot_wait 45.2") == "255"
    assert run("boot_wait 200") == "100"
    assert run("boot_wait 300") == "0"
    assert run("boot_wait 4000.1") == "0"


def test_guest_radios_keep_client_isolation(run, tmp_path):
    log = tmp_path / "hostapd"
    code = f"""
        exists() {{ return 0; }}
        uci() {{ echo wifi0; }}
        hostapd_cli() {{ printf '%s\\n' "$*" >> "{log}"; }}
        pin_ap_isolate ath01 1
    """
    run(code)
    assert log.read_text().strip() == "-i ath01 -p /var/run/hostapd-wifi0 set ap_isolate 1"

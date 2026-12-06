#!/bin/sh
#
# Report what deco-vlan.sh needs on this Deco. One line per prerequisite, each starting with
# "ok", "missing" or "bad". The watcher is not installed.
#
# Probes change the unit and are undone before this script exits: a file .deco-vlan-check
# in /tp_data/user_data, an ingress filter on the loopback interface, and, when a fallback
# is tried, an ebtables chain dv-probe or an iptables chain dvprobe.
#
# The DECO_VLAN_* variables override paths so the tests can point at fixtures.

exec 2>/dev/null

WORK_MODE=${DECO_VLAN_WORK_MODE:-/tmp/work_mode}
BR_LAN=${DECO_VLAN_BR_LAN:-/sys/class/net/br-lan}
GW_MAC=${DECO_VLAN_GW_MAC:-/proc/hyfi_filter/gw_mac}
USER_DATA=${DECO_VLAN_USER_DATA:-/tp_data/user_data}
CRONTABS=${DECO_VLAN_CRONTABS:-/etc/crontabs}
PROC=${DECO_VLAN_PROC:-/proc}
NET=${DECO_VLAN_NET:-/sys/class/net}
HOSTAPD_RUN=${DECO_VLAN_HOSTAPD_RUN:-/var/run}

added=0
eb=0
ipt=0
probe=

cleanup() {
    [ "$added" = 1 ] && tc qdisc del dev lo ingress >/dev/null 2>&1
    if [ "$eb" = 1 ]; then
        ebtables -F dv-probe >/dev/null 2>&1
        ebtables -X dv-probe >/dev/null 2>&1
    fi
    if [ "$ipt" = 1 ]; then
        iptables -F dvprobe >/dev/null 2>&1
        iptables -X dvprobe >/dev/null 2>&1
    fi
    [ -n "$probe" ] && rm -f "$probe"
}
trap cleanup EXIT

say() { echo "$1 $2"; }
have() { command -v "$1" >/dev/null 2>&1; }

# crond's command line, as the kernel shows it. pidof is not on every firmware.
crond_up() {
    for _pid in "$PROC"/[0-9]*; do
        [ -r "$_pid/cmdline" ] || continue
        _comm=$(tr '\0' ' ' <"$_pid/cmdline")
        case "$_comm" in
            *crond*) return 0 ;;
        esac
    done
    return 1
}

if have uci; then
    mode=$(uci -q get sysmode.sysmode.mode)
    if [ "$mode" = AP ]; then
        say ok "access point mode"
    else
        say bad "sysmode is ${mode:-unset}, not access point"
    fi
fi

role=$(sed -n 's/.*"work_mode":"\([A-Z]*\)".*/\1/p' "$WORK_MODE")
case "$role" in
    FAP | RE) say ok "work mode $role" ;;
    *) say bad "work mode is missing" ;;
esac

if [ -d "$CRONTABS" ] && crond_up; then
    say ok "crond is running"
else
    say missing "crond is running"
fi

for cmd in uci hyctl brctl vconfig ifconfig ip awk sed grep tr cat \
    hostapd_cli logger saveconfig; do
    if have "$cmd"; then
        say ok "command $cmd"
    else
        say missing "command $cmd"
    fi
done

if have uci; then
    types=$(
        uci -q show wireless |
            sed -n "s/^wireless\.[^.]*\.type='\([^']*\)'$/\1/p" |
            sort -u |
            tr '\n' ' '
    )
    types=${types% }
    if [ -n "$types" ]; then
        say ok "wireless types: $types"
    else
        say bad "wireless configuration"
    fi
fi

# The same shape backhaul() in deco-vlan.sh reads: "<link> <type> <broadcast>".
if have hyctl && have awk; then
    n=$(
        hyctl show | awk '
            {
                for (i = 1; i <= NF; i++) if ($i ~ /^(ath|eth)[0-9]+\.[0-9]+$/) {
                    type = $(i + 2)
                    if (type == "relay" || type == "norelay") print $i
                }
            }
        ' | grep -c .
    )
    n=${n:-0}
    if [ "$n" -eq 1 ]; then
        say ok "hyctl lists 1 backhaul link"
    elif [ "$n" -gt 1 ]; then
        say ok "hyctl lists $n backhaul links"
    else
        say bad "hyctl show lists no backhaul link"
    fi
fi

# ssdk_sh when its table has the member masks, swconfig when a switch has VLAN mode on and a
# per-port VLAN with one untagged port and one tagged port.
switch_line() {
    local table dev on vid ports p plain tagged
    if have ssdk_sh; then
        table=$(ssdk_sh vlan entry show)
        if printf '%s\n' "$table" | grep -q '\[vid\]:' &&
            printf '%s\n' "$table" | grep -q '\[tagged_member\]:' &&
            printf '%s\n' "$table" | grep -q '\[untagged_member\]:'; then
            say ok "switch via ssdk"
            return
        fi
    fi
    if have swconfig; then
        for dev in $(swconfig list | sed -n 's/^Found: \([^ ]*\) .*/\1/p'); do
            on=$(swconfig dev "$dev" get enable_vlan) || continue
            [ "$on" = 1 ] || continue
            for vid in 1 2 3 4 5 6 7 8; do
                ports=$(swconfig dev "$dev" vlan "$vid" get ports) || continue
                plain=0 tagged=0
                for p in $ports; do
                    case $p in
                        *t) tagged=1 ;;
                        *) plain=1 ;;
                    esac
                done
                if [ "$plain" = 1 ] && [ "$tagged" = 1 ]; then
                    say ok "switch via swconfig"
                    return
                fi
            done
        done
    fi
    if have ssdk_sh || have swconfig; then
        say bad "switch vlan table"
    else
        say missing "switch tool"
    fi
}

# A private chain, never jumped to. Success means bridged IP can be matched by port and MAC.
ipt_works() {
    local port status
    port=
    for port in "$BR_LAN/brif"/*; do
        [ -e "$port" ] || return 1
        port=${port##*/}
        break
    done
    [ -n "$port" ] || return 1
    iptables -N dvprobe || return 1
    ipt=1
    iptables -A dvprobe -m physdev --physdev-in "$port" -m mac ! --mac-source 00:11:22:33:44:55 -j DROP
    status=$?
    iptables -F dvprobe
    iptables -X dvprobe && ipt=0
    return "$status"
}

# A chain that is never jumped to. Success means ebtables can match a bridge and a MAC.
eb_works() {
    local status
    ebtables -N dv-probe
    eb=1
    ebtables -A dv-probe --logical-in br-lan -s 00:11:22:33:44:55 -j ACCEPT
    status=$?
    ebtables -F dv-probe
    ebtables -X dv-probe && eb=0
    return "$status"
}

switch_line

if [ -d "$BR_LAN" ]; then
    say ok "bridge br-lan"
    found=0
    for path in "$BR_LAN/brif"/*; do
        [ -e "$path/isolated" ] || [ -e "$path/isolate_mode" ] || continue
        found=1
        break
    done
    if [ "$found" = 1 ]; then
        say ok "bridge port isolation"
    elif have ebtables && eb_works; then
        say ok "bridge isolation via ebtables"
    else
        say missing "bridge port isolation"
    fi
else
    say missing "bridge br-lan"
fi

if have uci && have hostapd_cli; then
    radios=$(uci -q show wireless | sed -n \
        -e "s/^wireless\.\([^.]*\)\.type='iot'$/\1/p" \
        -e "s/^wireless\.\([^.]*\)\.type='guest'$/\1/p" \
        -e "s/^wireless\.\([^.]*\)\.type='owe_guest'$/\1/p")
    missing_sockets=
    seen=0
    for radio in $radios; do
        [ -e "$NET/$radio" ] || continue
        seen=1
        dev=$(uci -q get "wireless.$radio.device")
        if [ -n "$dev" ] && [ -d "$HOSTAPD_RUN/hostapd-$dev" ]; then
            continue
        fi
        missing_sockets="$missing_sockets $radio"
    done
    if [ -n "$missing_sockets" ]; then
        say missing "hostapd socket for${missing_sockets}"
    elif [ "$seen" = 1 ]; then
        say ok "hostapd sockets"
    else
        say ok "hostapd sockets, no IoT or guest radio is up"
    fi
fi

if [ -e "$GW_MAC" ]; then
    say ok "/proc/hyfi_filter/gw_mac"
else
    say missing "/proc/hyfi_filter/gw_mac"
fi

uplink_filter() {
    if have tc && tc qdisc add dev lo handle ffff: ingress >/dev/null; then
        added=1
        if tc filter add dev lo parent ffff: prio 1 protocol all u32 \
            match u32 0x00112233 0xffffffff at -8 \
            match u16 0x4455 0xffff at -4 action ok >/dev/null &&
            tc filter add dev lo parent ffff: prio 2 protocol all u32 \
                match u32 0 0 at 0 action drop >/dev/null; then
            tc qdisc del dev lo ingress >/dev/null
            added=0
            say ok "tc u32 ingress filter"
            return
        fi
        tc qdisc del dev lo ingress >/dev/null
        added=0
    fi
    if have ebtables && eb_works; then
        say ok "uplink filter via ebtables"
        return
    fi
    if have iptables && ipt_works; then
        say ok "uplink filter via iptables"
        return
    fi
    say bad "uplink filter"
}

uplink_filter

if [ -d "$USER_DATA" ]; then
    probe=$USER_DATA/.deco-vlan-check
    if echo x >"$probe"; then
        say ok "/tp_data/user_data is writable"
    else
        say missing "/tp_data/user_data is writable"
    fi
    rm -f "$probe"
    probe=
else
    say missing "/tp_data/user_data is writable"
fi

if have uci && have saveconfig; then
    if uci -q show firewall >/dev/null; then
        say ok "firewall configuration"
    else
        say missing "firewall configuration"
    fi
fi

exit 0

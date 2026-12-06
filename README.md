# tplink-deco-vlan: TP-Link Deco IoT and guest VLANs

A TP-Link Deco mesh in access point mode bridges its IoT and guest Wi-Fi into the same LAN as
everything else, and offers no VLAN setting. `tplink-deco-vlan` sends each of those networks out
as tagged 802.1Q frames, so your router decides what those devices may reach.

Nothing is flashed. The stock firmware, the Deco app and the mesh keep working.
`tplink-deco-vlan` adds one shell script to each Deco and a line of configuration that starts it
at boot.

## Status

This is alpha software. It has been tried on the author's Decos, on the following models.

| Model | Hardware | Firmware | Backhaul |
|---|---|---|---|
| Deco BE63 | V2.6 | 1.3.5 Build 26071712 | Wi-Fi over one and two hops, and a cable to a switch |
| Deco X50 | V1.2 | 1.4.5 Build 20240828 Rel. 84587 | A cable from each satellite to the main Deco |

`python -m deco_vlan check` looks on every unit for the tools and files the watcher needs,
and `install` runs that check before it writes anything. Both models above passed that check.
The watcher has been installed on the BE63. The architecture notes list
[what the check looks for](docs/architecture.md#what-it-relies-on).

## Requirements

- The Decos run in access point mode.
- Every Deco on a cable is on a switch port that carries your LAN untagged and the new VLANs
  tagged. The main Deco always is on a cable.
- Loop protection is switched off on those switch ports. That means spanning tree, BPDU guard
  and loop detection.
- Your router serves those VLANs.
- You have the TP-Link ID that owns the Decos. It is the only credential, and nothing works
  without it.
- You have a computer on the same LAN with Python 3.10 or newer.

## Install

Clone the repository and install the two dependencies.

```sh
git clone https://github.com/jbdelavoix/tplink-deco-vlan.git
cd tplink-deco-vlan
python -m pip install -r requirements.txt
python -m deco_vlan status
```

If that Python does not already have them, `python -m deco_vlan` creates a `.venv`, installs
them with pip, and continues in it.

## Usage

Leave the address out and the command looks for Decos on the local network: every unit listens
on TCP port 20001. Pass an address when you want a particular one. The rest of the mesh is
found from whichever unit answers.

```sh
python -m deco_vlan status
python -m deco_vlan check
python -m deco_vlan auto-update -s off
python -m deco_vlan install -i 70 -g 80
python -m deco_vlan uninstall
```

```text
Unit          Role    Device         Watcher  Uplink  IoT 70  Guest 80
192.168.1.20  main    BE63 v2 1.3.5  active   eth0.1  ath08   ath01 ath11
192.168.1.21  1 hop   BE63 v2 1.3.5  active   ath23   ath08   ath01 ath11
192.168.1.22  2 hops  BE63 v2 1.3.5  active   ath23   ath08   ath01 ath11
```

The command asks for the e-mail address and password of the TP-Link ID. Every option has a
short form, a long form and an environment variable. A `.env` file in the checkout is read too,
and a variable already set in the environment wins over that file. An option on the command
wins over both.

| Option | Variable | Meaning |
|---|---|---|
| `-H`, `--host` | `DECO_VLAN_HOST` | one Deco; the local network is scanned when this is omitted |
| `-e`, `--email` | `DECO_VLAN_EMAIL` | TP-Link ID e-mail |
| `-p`, `--password-file` | `DECO_VLAN_PASSWORD_FILE` | file holding the password |
| | `DECO_VLAN_PASSWORD` | the password itself, never a command-line option |
| `-k`, `--new-host-key` | `DECO_VLAN_NEW_HOST_KEY` | set to `1` to accept a changed host key |
| `-o`, `--only` | `DECO_VLAN_ONLY` | limit to these units; repeat `-o`, or separate the variable with commas |
| `-i`, `--iot` | `DECO_VLAN_IOT` | VLAN ID for the IoT network |
| `-g`, `--guest` | `DECO_VLAN_GUEST` | VLAN ID for the guest network |
| `-s`, `--set` | `DECO_VLAN_AUTO_UPDATE` | `on` or `off` |
| `-t`, `--timeout` | `DECO_VLAN_TIMEOUT` | seconds `run` waits |
| `-V`, `--version` | | print the version and exit |

Two more commands help when you look around one Deco, and those two take its address with `-H`.
`python -m deco_vlan run -H 192.168.1.20 uname -a` runs a shell command as root, and
`python -m deco_vlan read -H 192.168.1.20 /proc/version` prints a file.

### Installing

`check` prints one line per prerequisite on every unit. It can take two minutes the first time,
while cron starts a runner. It writes and removes one file in `/tp_data/user_data`, and it adds
and removes an ingress filter on the loopback interface. Where that filter cannot match a
source address, it tries an ebtables chain and then an iptables chain, and deletes whichever
it created. It does not install the watcher.

Give `install` a VLAN ID for the IoT network, the guest network, or both. `install` runs `check`
first and stops when a unit is missing something. The VLAN ID is from 5 to 4094. On the Decos
this has been run on, 1 is the LAN and 2, 3 and 4 are the switch's own VLANs, one per Ethernet
port. The tool refuses those IDs, and on the device it will not delete
a switch VLAN that still has an untagged member. A network without a VLAN ID stays in the LAN.
You can run `install` again to change the choice. A network that loses its VLAN ID returns to
the LAN, and a network that gets a different ID moves to it.

The installation takes a few minutes. From then on the radios of each network are in its VLAN on
every Deco, and they stay there across reboots. After a reboot the Deco stays as stock until it
has been up for five minutes. That outlasts the time cron needs to start a command, so
`uninstall` launched once the Deco answers removes the installation before the watcher runs.
Guests stay on the LAN for those five minutes. A network that is switched off in the Deco app
is picked up when you switch it on.

Devices on a network that moves are disconnected once, so that they reconnect and ask for an
address in their new network. Most devices are back within a couple of minutes. A device that
holds on to its old address stays offline until it gives up, and switching it off and on is
quicker.

`uninstall` puts all radios back into the LAN and removes everything from the Decos.

### Cables

A satellite can be on Wi-Fi or on a cable, and you can plug it in and unplug it at any time.
Both networks follow the path the Deco uses. `status` shows that path in the Uplink column. It
is a radio such as `ath23`, or an Ethernet port such as `eth0.1`, which is port 1.

The switch port has to carry the VLANs tagged. On a port that carries only the LAN, the main
network works and the other two have no connection.

A Deco bridges its cable and its Wi-Fi backhaul for a moment when it is plugged in, which is a
loop. This is the stock firmware's behaviour, with or without `tplink-deco-vlan`. A managed switch
that reacts to the loop can shut the port of the main Deco and take the whole mesh down with
it. With loop protection off on the Decos' ports, the change took about ten seconds, and
devices on other Decos lost their connection for that long.

### Guests

Guests reach your router and nothing else. They cannot reach each other, whether they are on the
same Deco or on different ones. The "Allow Local Access" switch in the guest settings of the
Deco app changes this. When you switch it on, guests can reach each other inside the guest
VLAN. What they reach beyond the VLAN is still up to your router.

On one Deco the bridge does this: every port is isolated except the one towards upstream, and
each guest radio keeps the firmware's client isolation (`ap_isolate`). The watcher puts that
back if it changes. The flag is `isolated` on Linux 4.18 and newer, and `isolate_mode` on
older Qualcomm kernels.

On a cable, guests of two Decos would otherwise meet in the switch. Each Deco drops, on its
uplink, every frame that did not come from the router. The router's address is the one the
firmware records for the LAN. The router has to use that same address in the guest network,
which a router that serves both normally does. Until that address is known, the uplink drops
every frame, so the guests have no path rather than a path to each other. The filter is a `tc`
rule when the kernel accepts it. When it does not, and when the kernel has no ebtables table,
it is an iptables rule on the uplink port matching the router's MAC address, for IPv4 and IPv6.

A guest who puts the router's address on their own frames can send traffic in. Replies are
dropped, because they come from the guest and not from the router.

### Host keys

A Deco makes a new SSH host key at every boot, and every unit of a model shares one RSA key
that only signs with SHA-1. `tplink-deco-vlan` accepts the ECDSA key and refuses the RSA key. On first
contact, and whenever the ECDSA key has changed, it shows the fingerprint and asks before it
sends the password. It then records the key. After a Deco has restarted, and only then, add
`-k` once. The question is asked again: a new key is also what another machine on
the LAN would present.

```sh
python -m deco_vlan status -k
```

### Firmware updates

A firmware update can remove the access that `tplink-deco-vlan` depends on, or change what the script
relies on. Switch automatic updates off with `python -m deco_vlan auto-update -s off` and
update by hand. After an update, run `status`, and run `install` again if the installation is
gone. If TP-Link closes the access, the Decos behave as stock and both networks are back in
the LAN.

## Limits

- `tplink-deco-vlan` delivers the networks on VLANs. What they may reach is decided by your router.
- It does not tag the main network.
- It does not give either network to the Ethernet ports of the Decos.
- A Deco that is plugged into another Deco, instead of into a switch, gets neither network.
- Devices on these networks can no longer be found from the LAN by broadcast or mDNS, unless
  your router relays mDNS between the networks.
- If a Deco has no path upstream for a VLAN, the radios of that network stay out of the LAN. The
  devices on them have no network until the path returns.
- The guest network's bandwidth limit and its 6 GHz radio have not been tried.

## Safety

- Nothing is flashed. What persists is a directory of three small files on the Deco's data
  partition and one section in its saved firewall configuration. A factory reset removes both.
- The LAN bridge of the stock firmware is not modified, apart from the radios leaving it.
- Your TP-Link ID password is sent to the Deco over SSH only after you accept the fingerprint
  of its ECDSA host key. A key that differs from the recorded one stops the command, unless you
  passed `-k` and then accept the new fingerprint.
- Running commands needs a small runner on the Deco. It lives in RAM, takes its commands from
  files that are mode 600 and owned by root, and stops by itself after ten minutes.

## How it works

The mesh already carries the LAN between Decos as VLAN 1 on the backhaul radios. `tplink-deco-vlan`
adds a bridge per network on every Deco and puts that network's radios into it. It connects the
bridges with one more VLAN on the same backhaul radios. On the main Deco the VLANs are let
through the built-in Ethernet switch to the uplink port. A watcher keeps all of this in place.

[docs/architecture.md](docs/architecture.md) has the details and lists what the tool relies on.
[docs/research.md](docs/research.md) tells how it was worked out, with the commands to repeat
each step on another model.

## Development

```sh
shellcheck deco_vlan/payload/*.sh
```

## Credits

This code comes from [deco-vlan](https://github.com/Mewski/deco-vlan).

CPlusPlus17 found and published the way in.
[deco-filepush-disclosure](https://github.com/CPlusPlus17/deco-filepush-disclosure) describes
the SSH service, the protocol behind it and the file read and write calls. The same author's
[deco-iot-vlan](https://github.com/CPlusPlus17/deco-iot-vlan) explores the same goal on the
Deco XE75 Pro, and it pointed to the firewall include as a place to start from at boot.
`tplink-deco-vlan` shares no code with either project.

This project is not affiliated with TP-Link.

## License

`tplink-deco-vlan` is released under the [MIT license](LICENSE).

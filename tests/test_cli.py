"""Short options, long options, and the environment variables that match them."""

import pytest

from deco_vlan import cli

VARIABLES = (
    "DECO_VLAN_HOST",
    "DECO_VLAN_EMAIL",
    "DECO_VLAN_PASSWORD_FILE",
    "DECO_VLAN_NEW_HOST_KEY",
    "DECO_VLAN_ONLY",
    "DECO_VLAN_IOT",
    "DECO_VLAN_GUEST",
    "DECO_VLAN_AUTO_UPDATE",
    "DECO_VLAN_TIMEOUT",
)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch) -> None:
    for name in VARIABLES:
        monkeypatch.delenv(name, raising=False)


def test_short_and_long_forms_are_the_same() -> None:
    short = cli.parse(
        ["install", "-H", "192.168.20.41", "-i", "70", "-g", "80", "-o", "192.168.20.42"]
    )
    long = cli.parse(
        [
            "install",
            "--host",
            "192.168.20.41",
            "--iot",
            "70",
            "--guest",
            "80",
            "--only",
            "192.168.20.42",
        ]
    )
    assert (short.host, short.iot, short.guest, short.only) == (
        long.host,
        long.iot,
        long.guest,
        long.only,
    )


def test_an_option_wins_over_its_environment_variable(monkeypatch) -> None:
    monkeypatch.setenv("DECO_VLAN_HOST", "10.0.0.1")
    monkeypatch.setenv("DECO_VLAN_EMAIL", "env@b.c")
    monkeypatch.setenv("DECO_VLAN_IOT", "70")
    args = cli.parse(["install", "-H", "192.168.20.41", "-e", "cli@b.c", "-i", "80", "-g", "90"])
    assert (args.host, args.email, args.iot) == ("192.168.20.41", "cli@b.c", 80)


def test_the_environment_fills_what_the_command_line_omits(monkeypatch) -> None:
    monkeypatch.setenv("DECO_VLAN_HOST", "192.168.20.41")
    monkeypatch.setenv("DECO_VLAN_EMAIL", "a@b.c")
    monkeypatch.setenv("DECO_VLAN_NEW_HOST_KEY", "yes")
    monkeypatch.setenv("DECO_VLAN_IOT", "70")
    monkeypatch.setenv("DECO_VLAN_GUEST", "80")
    monkeypatch.setenv("DECO_VLAN_AUTO_UPDATE", "off")
    monkeypatch.setenv("DECO_VLAN_TIMEOUT", "15")
    installed = cli.parse(["install"])
    assert (installed.host, installed.email, installed.new_host_key) == (
        "192.168.20.41",
        "a@b.c",
        True,
    )
    assert (installed.iot, installed.guest) == (70, 80)
    assert cli.parse(["auto-update"]).set == "off"
    assert cli.parse(["run", "true"]).timeout == 15


def test_only_can_be_repeated_and_the_option_wins_over_the_variable(monkeypatch) -> None:
    monkeypatch.setenv("DECO_VLAN_ONLY", "192.168.20.41,192.168.20.42")
    assert cli.selected(cli.parse(["status"])) == ["192.168.20.41", "192.168.20.42"]
    chosen = cli.parse(["status", "-o", "10.0.0.8", "--only", "10.0.0.9"])
    assert cli.selected(chosen) == ["10.0.0.8", "10.0.0.9"]


def test_a_vlan_below_5_is_refused() -> None:
    with pytest.raises(SystemExit) as raised:
        cli.parse(["install", "-i", "4", "-g", "80"])
    assert raised.value.code == 2


def test_run_keeps_the_command_that_follows_the_options() -> None:
    args = cli.parse(["run", "-H", "192.168.20.41", "-t", "9", "uname", "-a"])
    assert args.host == "192.168.20.41"
    assert args.timeout == 9
    assert args.command == ["uname", "-a"]


def test_run_without_an_address_stops() -> None:
    with pytest.raises(SystemExit) as raised:
        cli.command_run(cli.parse(["run", "uname"]))
    assert raised.value.code == 1


def test_version_exits_before_a_command_is_required() -> None:
    with pytest.raises(SystemExit) as raised:
        cli.parse(["-V"])
    assert raised.value.code == 0


def test_a_bad_environment_value_stops(monkeypatch) -> None:
    monkeypatch.setenv("DECO_VLAN_TIMEOUT", "soon")
    with pytest.raises(SystemExit) as raised:
        cli.parse(["run", "true"])
    assert raised.value.code == 1

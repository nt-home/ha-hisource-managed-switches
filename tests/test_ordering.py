"""Device page order: names group the entities and set their priority.

Home Assistant sorts the entities of each device page card by name, so the
group word at the start of a name (Device, Feature, Network, Port) decides the
order. The same rule is used by the ha-linksys-velop integration.
"""

from __future__ import annotations

import re
from unittest.mock import MagicMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

# Controls: ports first, then device actions. Entities with the config category
# form the Configuration card instead.
CONTROLS = ("switch", "button")
# Cards the device page builds from the entity category.
GROUP_ORDER = ("Device", "Feature", "Network", "Port")


def _natural(name: str) -> list[object]:
    return [
        int(part) if part.isdigit() else part.lower()
        for part in re.split(r"(\d+)", name)
    ]


@pytest.fixture
async def names(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> dict[str, list[tuple[str, str | None]]]:
    """Return ``card -> [(sorted name, group)]`` the way the device page lists."""
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_entry.state is ConfigEntryState.LOADED
    registry = er.async_get(hass)
    cards: dict[str, list[tuple[str, str | None]]] = {}
    for entry in er.async_entries_for_config_entry(registry, mock_entry.entry_id):
        state_name = entry.name or entry.original_name or ""
        if entry.entity_category is EntityCategory.CONFIG:
            card = "configuration"
        elif entry.domain in CONTROLS:
            card = "controls"
        elif entry.entity_category is EntityCategory.DIAGNOSTIC:
            card = "diagnostic"
        else:
            card = "sensors"
        cards.setdefault(card, []).append((state_name, entry.domain))
    return {
        card: sorted(items, key=lambda i: _natural(i[0]))
        for card, items in cards.items()
    }


async def test_configuration_card_lists_the_switchable_features(
    names: dict[str, list[tuple[str, str | None]]],
) -> None:
    """Features come first, then the per-port EEE switches; buttons stay in Controls."""
    assert set(names) == {"controls", "configuration", "sensors", "diagnostic"}
    assert [n for n, _ in names["configuration"]] == [
        "Feature jumbo frame",
        "Feature jumbo frame MTU",
        "Feature loop prevention",
        *(f"Port {n} EEE" for n in range(1, 6)),
    ]
    controls = [n for n, _ in names["controls"]]
    assert "Reboot" in controls
    assert "Purge counters" in controls


async def test_controls_list_ports_before_device_actions(
    names: dict[str, list[tuple[str, str | None]]],
) -> None:
    """Port switches first, then Purge counters; the critical Reboot is last."""
    controls = [n for n, _ in names["controls"]]
    assert controls == [
        *(f"Port {n} enabled" for n in range(1, 6)),
        "Purge counters",
        "Reboot",
    ]


async def test_diagnostics_group_by_type_in_priority_order(
    names: dict[str, list[tuple[str, str | None]]],
) -> None:
    """Hardware, features, network, then ports; groups stay together."""
    groups: list[str] = []
    for name, _ in names["diagnostic"]:
        group = name.split(" ")[0]
        if not groups or groups[-1] != group:
            groups.append(group)
    assert groups == list(GROUP_ORDER)


async def test_sensors_group_by_port_then_by_topic(
    names: dict[str, list[tuple[str, str | None]]],
) -> None:
    """Availability, Connection and Device events first, then per port."""
    listed = [n for n, _ in names["sensors"]]
    assert listed[:3] == ["Availability", "Connection", "Device events"]
    port_one = [n for n in listed if n.startswith("Port 1 ")]
    assert port_one == sorted(port_one, key=_natural)
    assert listed.index("Port 1 link") < listed.index("Port 1 link speed")
    assert listed.index("Port 1 traffic received") < listed.index("Port 2 events")


async def test_online_since_is_a_device_diagnostic(
    names: dict[str, list[tuple[str, str | None]]],
) -> None:
    """Online since sits in the Device group of the Diagnostic card."""
    diagnostic = [n for n, _ in names["diagnostic"]]
    assert "Device online since" in diagnostic
    assert "Connection" not in diagnostic
    assert "Availability" not in diagnostic
    assert "Network MAC address" in diagnostic
    assert "Feature jumbo frame MTU" not in diagnostic  # a control now

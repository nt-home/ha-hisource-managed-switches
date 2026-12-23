"""Translation, exception and service consistency."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
import yaml
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.const import (
    CLIENT_EVENT_TYPES,
    DEVICE_EVENT_TYPES,
    DOMAIN,
    ISSUE_CERT_VERIFICATION_DISABLED,
    PORT_EVENT_TYPES,
)
from custom_components.ha_hisource_managed_switches.logbook import describe
from custom_components.ha_hisource_managed_switches.sensor import (
    DEVICE_SENSORS,
    PORT_SENSORS,
)

ROOT = Path(__file__).parent.parent / "custom_components" / DOMAIN
STRINGS: dict[str, Any] = json.loads((ROOT / "strings.json").read_text("utf-8"))


def test_strings_equal_english_translation() -> None:
    """translations/en.json is a copy of strings.json."""
    english = json.loads((ROOT / "translations" / "en.json").read_text("utf-8"))
    assert english == STRINGS


def _literal_keys(pattern: str) -> set[str]:
    found: set[str] = set()
    for path in ROOT.rglob("[!._]*.py"):
        found.update(re.findall(pattern, path.read_text("utf-8")))
    return found


def test_exception_keys_exist() -> None:
    """Every translation key raised in source exists under exceptions."""
    keys = _literal_keys(r'translation_domain=DOMAIN,\s*translation_key="(\w+)"')
    keys |= {
        "invalid_auth",
        "cannot_connect",
        "certificate_error",
        "max_sessions",
        "secret_unavailable",
    }
    assert keys
    assert keys <= set(STRINGS["exceptions"])


def test_error_keys_exist() -> None:
    """Config flow error keys and aborts are translated."""
    from custom_components.ha_hisource_managed_switches.config_flow import _error_key
    from custom_components.ha_hisource_managed_switches.domain import errors

    for name in dir(errors):
        cls = getattr(errors, name)
        if isinstance(cls, type) and issubclass(cls, errors.DeviceError):
            assert _error_key(cls()) in STRINGS["config"]["error"]
    reasons = set(re.findall(r'reason="(\w+)"', (ROOT / "config_flow.py").read_text()))
    assert reasons <= set(STRINGS["config"]["abort"]) | {
        "already_configured",
        "reauth_successful",
        "reconfigure_successful",
    }


def test_issue_keys_exist() -> None:
    """The repair issue is translated with title and description."""
    issue = STRINGS["issues"][ISSUE_CERT_VERIFICATION_DISABLED]
    assert issue["title"]
    assert issue["description"]


def test_sensor_descriptions_translated() -> None:
    """Every sensor description and enum option has a translation."""
    sensors = STRINGS["entity"]["sensor"]
    for description in (*PORT_SENSORS, *DEVICE_SENSORS):
        assert description.translation_key in sensors
        for option in description.options or []:
            assert option in sensors[description.translation_key]["state"]


async def test_registered_entities_translated(
    hass: HomeAssistant, mock_adapter: MagicMock, mock_entry: MockConfigEntry
) -> None:
    """Every registered entity has a translation key present in strings.json."""
    mock_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    entries = er.async_entries_for_config_entry(registry, mock_entry.entry_id)
    assert entries
    for entry in entries:
        assert entry.translation_key, entry.entity_id
        assert entry.translation_key in STRINGS["entity"][entry.domain], entry.entity_id
    assert {e.domain for e in entries} == {
        "binary_sensor",
        "button",
        "event",
        "select",
        "sensor",
        "switch",
    }
    state = hass.states.get("sensor.lab_switch_availability")
    assert state is not None
    for option in state.attributes["options"]:
        assert option in STRINGS["entity"]["sensor"]["availability"]["state"]


async def test_services_match_registered_actions(hass: HomeAssistant) -> None:
    """services.yaml, strings.json and registered actions agree."""
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, DOMAIN, {})
    registered = set(hass.services.async_services_for_domain(DOMAIN))
    described = set(yaml.safe_load((ROOT / "services.yaml").read_text("utf-8")))
    assert registered == described == set(STRINGS["services"])
    for service in STRINGS["services"].values():
        assert service["name"]
        assert service["description"]


@pytest.mark.parametrize("section", ["config", "options", "exceptions", "entity"])
def test_sections_present(section: str) -> None:
    """The expected top-level sections exist."""
    assert section in STRINGS


def test_icons_are_the_documented_ones() -> None:
    """Entities use the icons that the product requirements list."""
    icons: dict[str, Any] = json.loads((ROOT / "icons.json").read_text("utf-8"))
    entity = icons["entity"]
    availability = entity["sensor"]["availability"]
    assert availability["default"] == "mdi:power-plug-off"
    assert availability["state"] == {"online": "mdi:power-plug"}
    connectivity = entity["binary_sensor"]["node_connectivity"]
    assert connectivity["default"] == "mdi:router-wireless"
    assert entity["sensor"]["ip_address"]["default"] == "mdi:ip-network"
    assert entity["sensor"]["firmware"]["default"] == "mdi:tag-text-outline"
    assert entity["sensor"]["online_since"]["default"] == "mdi:clock-start"
    assert entity["binary_sensor"]["cloud_connection"]["default"] == "mdi:web"
    assert entity["event"]["device_event"]["default"] == "mdi:bell-ring"
    assert icons["services"]["refresh_now"]["service"] == "mdi:refresh"


# Units, proper names, and the labels of fields and pages that other texts refer to.
_CAPITALISED_WORDS = {
    "HiSource",
    "Home",
    "Assistant",
    "System",
    "Config",
    "Mbit",
    "Gbit",
    "Use",
    "Verify",
    "Wait",
}


def _texts(node: Any) -> list[str]:
    """Return every text of a nested translation mapping."""
    if isinstance(node, str):
        return [node]
    return [text for child in node.values() for text in _texts(child)]


def _case_errors(text: str) -> list[str]:
    """Return the words of ``text`` that break sentence case."""
    errors: list[str] = []
    for sentence in re.split(r"(?<=[.!?:])\s+", text):
        first, *rest = sentence.split()
        if first[0].islower():
            errors.append(first)
        errors.extend(
            word
            for word in re.findall(r"[A-Za-z]+", " ".join(rest))
            if word.istitle() and len(word) > 1 and word not in _CAPITALISED_WORDS
        )
    return errors


@pytest.mark.parametrize(
    ("text", "errors"),
    [
        ("Answers again", []),
        ("answers again", ["answers"]),
        ("Turn Jumbo Frame on", ["Jumbo", "Frame"]),
        ("Port {port} EEE", []),
        ("First done. second not", ["second"]),
    ],
)
def test_case_check_finds_errors(text: str, errors: list[str]) -> None:
    """The check itself tells sentence case from other casing."""
    assert _case_errors(text) == errors


def test_translations_use_sentence_case() -> None:
    """Every text in strings.json is written in sentence case."""
    assert {t: e for t in _texts(STRINGS) if (e := _case_errors(t))} == {}


@pytest.mark.parametrize(
    "event_type", [*PORT_EVENT_TYPES, *CLIENT_EVENT_TYPES, *DEVICE_EVENT_TYPES]
)
def test_activity_messages_use_sentence_case(event_type: str) -> None:
    """Every event type reads as sentence case on the Activity card."""
    data = {"type": event_type, "client_mac": "02:00:00:00:00:01"}
    message = describe({**data, "port": 3, "previous": "1", "new": "2"})["message"]
    assert _case_errors(message) == []

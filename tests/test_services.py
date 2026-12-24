"""Integration action tests."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from typing import Any
from unittest.mock import MagicMock

import probatio
import pytest
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.application.credentials import (
    STORAGE_KEY,
    async_decrypt_settings,
    async_remove_key,
)
from custom_components.ha_hisource_managed_switches.const import DOMAIN
from custom_components.ha_hisource_managed_switches.domain.errors import (
    CannotConnectError,
)
from tests.conftest import PASSWORD, SETTINGS, make_snapshot


async def _loaded(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.usefixtures("mock_adapter")
@pytest.mark.parametrize(
    ("service", "data"),
    [
        ("refresh_now", {}),
        ("rotate_secret_key", {}),
        ("reboot_node", {"device_id": ["x"]}),
    ],
)
async def test_admin_only(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    hass_read_only_user: Any,
    service: str,
    data: dict[str, Any],
) -> None:
    await _loaded(hass, mock_entry)
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            service,
            data,
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )


@pytest.mark.usefixtures("mock_adapter")
async def test_refresh_now(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    await _loaded(hass, mock_entry)
    before = fake_port.async_fetch.await_count
    await hass.services.async_call(DOMAIN, "refresh_now", blocking=True)
    await hass.async_block_till_done()
    assert fake_port.async_fetch.await_count > before


@pytest.mark.usefixtures("mock_adapter")
async def test_refresh_now_no_device(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    await _loaded(hass, mock_entry)
    await hass.config_entries.async_unload(mock_entry.entry_id)
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(DOMAIN, "refresh_now", blocking=True)
    assert err.value.translation_key == "no_device"


@pytest.mark.usefixtures("mock_adapter")
async def test_rotate_success_no_secret_in_log(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    hass_storage: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _loaded(hass, mock_entry)
    old_key = hass_storage[STORAGE_KEY]["data"]["keys"][0]
    with caplog.at_level(logging.DEBUG):
        await hass.services.async_call(DOMAIN, "rotate_secret_key", blocking=True)
    new_key = hass_storage[STORAGE_KEY]["data"]["keys"][0]
    assert new_key != old_key
    assert "audit event=key_rotation outcome=success" in caplog.text
    for secret in (PASSWORD, old_key, new_key, SETTINGS.host):
        assert secret not in caplog.text
    settings = await async_decrypt_settings(hass, mock_entry.data)
    assert settings.password == PASSWORD


@pytest.mark.usefixtures("mock_adapter")
async def test_rotate_failure(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _loaded(hass, mock_entry)
    await async_remove_key(hass)
    with caplog.at_level(logging.DEBUG), pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(DOMAIN, "rotate_secret_key", blocking=True)
    assert err.value.translation_key == "secret_unavailable"
    assert "audit event=key_rotation outcome=failure" in caplog.text
    assert PASSWORD not in caplog.text


async def _until_waiting(coordinator: Any) -> None:
    """Let the reboot call reach its wait."""
    for _ in range(100):
        if coordinator._reboot_waiters:  # noqa: SLF001
            return
        await asyncio.sleep(0)
    raise AssertionError("the reboot call never started waiting")


def _device_id(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    registry = dr.async_get(hass)
    (device,) = dr.async_entries_for_config_entry(registry, entry.entry_id)
    return device.id


@pytest.mark.usefixtures("mock_adapter")
async def test_reboot_node_reboots_the_selected_switch(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    await _loaded(hass, mock_entry)
    device_id = _device_id(hass, mock_entry)
    await hass.services.async_call(
        DOMAIN, "reboot_node", {"device_id": device_id}, blocking=True
    )
    fake_port.async_reboot.assert_awaited_once()


@pytest.mark.usefixtures("mock_adapter")
async def test_reboot_node_accepts_a_list_and_ignores_repeats(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    await _loaded(hass, mock_entry)
    device_id = _device_id(hass, mock_entry)
    await hass.services.async_call(
        DOMAIN, "reboot_node", {"device_id": [device_id, device_id]}, blocking=True
    )
    fake_port.async_reboot.assert_awaited_once()


@pytest.mark.usefixtures("mock_adapter")
async def test_reboot_node_rejects_an_unknown_device(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    await _loaded(hass, mock_entry)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN, "reboot_node", {"device_id": "nope"}, blocking=True
        )
    assert err.value.translation_key == "unknown_node"
    fake_port.async_reboot.assert_not_awaited()


@pytest.mark.usefixtures("mock_adapter")
@pytest.mark.parametrize("seconds", [1, 29, 1801])
async def test_reboot_node_rejects_a_timeout_outside_the_range(
    hass: HomeAssistant, mock_entry: MockConfigEntry, seconds: int
) -> None:
    await _loaded(hass, mock_entry)
    with pytest.raises(probatio.Invalid):
        await hass.services.async_call(
            DOMAIN,
            "reboot_node",
            {"device_id": _device_id(hass, mock_entry), "timeout": seconds},
            blocking=True,
        )


@pytest.mark.usefixtures("mock_adapter")
async def test_reboot_node_second_call_is_refused_while_pending(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    await _loaded(hass, mock_entry)
    data = {"device_id": _device_id(hass, mock_entry)}
    await hass.services.async_call(DOMAIN, "reboot_node", data, blocking=True)
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(DOMAIN, "reboot_node", data, blocking=True)
    assert err.value.translation_key == "reboot_pending"
    fake_port.async_reboot.assert_awaited_once()


@pytest.mark.usefixtures("mock_adapter")
async def test_reboot_node_command_failure_is_translated(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    await _loaded(hass, mock_entry)
    fake_port.async_reboot.side_effect = CannotConnectError
    _device_id(hass, mock_entry)
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            DOMAIN,
            "reboot_node",
            {"device_id": _device_id(hass, mock_entry)},
            blocking=True,
        )
    assert err.value.translation_key == "command_failed"


@pytest.mark.usefixtures("mock_adapter")
async def test_reboot_node_waits_until_the_switch_is_back(
    hass: HomeAssistant, mock_entry: MockConfigEntry, fake_port: MagicMock
) -> None:
    await _loaded(hass, mock_entry)
    coordinator = mock_entry.runtime_data
    _device_id(hass, mock_entry)
    task = hass.async_create_task(
        hass.services.async_call(
            DOMAIN,
            "reboot_node",
            {
                "device_id": _device_id(hass, mock_entry),
                "wait_for_online": True,
                "timeout": 60,
            },
            blocking=True,
        )
    )
    await _until_waiting(coordinator)
    assert not task.done()
    base = make_snapshot()
    ports = tuple(
        replace(p, counters=replace(p.counters, tx_bytes=0, rx_bytes=0))
        for p in base.ports
    )
    fake_port.async_fetch.return_value = replace(base, ports=ports)
    await coordinator.async_refresh()
    await task


@pytest.mark.usefixtures("mock_adapter")
async def test_reboot_node_wait_reports_an_unconfirmed_reboot(
    hass: HomeAssistant, mock_entry: MockConfigEntry
) -> None:
    await _loaded(hass, mock_entry)
    coordinator = mock_entry.runtime_data
    device_id = _device_id(hass, mock_entry)
    task = hass.async_create_task(
        hass.services.async_call(
            DOMAIN,
            "reboot_node",
            {"device_id": device_id, "wait_for_online": True, "timeout": 60},
            blocking=True,
        )
    )
    await _until_waiting(coordinator)
    coordinator._reboot_deadline = 0.0  # noqa: SLF001
    await coordinator.async_refresh()
    with pytest.raises(HomeAssistantError) as err:
        await task
    assert err.value.translation_key == "reboot_not_confirmed"


@pytest.mark.security
@pytest.mark.usefixtures("mock_adapter")
async def test_refused_actions_are_audited_at_the_default_log_level(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    hass_read_only_user: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Home Assistant refuses before the action runs; the record is still written."""
    await _loaded(hass, mock_entry)
    caplog.set_level(logging.WARNING)
    caplog.handler.setLevel(logging.NOTSET)
    user = hass_read_only_user.id
    calls: dict[str, dict[str, Any]] = {
        "refresh_now": {},
        "rotate_secret_key": {},
        "reboot_node": {"device_id": ["x"]},
    }
    for service, data in calls.items():
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                DOMAIN, service, data, blocking=True, context=Context(user_id=user)
            )
    await hass.async_block_till_done()
    denied = f"audit event=access outcome=denied entry=- user={user}"
    assert caplog.text.count(denied) == 3


@pytest.mark.usefixtures("mock_adapter")
async def test_action_audit_names_the_user(
    hass: HomeAssistant,
    mock_entry: MockConfigEntry,
    hass_admin_user: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An allowed action is recorded with its user and is not called refused."""
    await _loaded(hass, mock_entry)
    user = hass_admin_user.id
    for service in ("refresh_now", "rotate_secret_key"):
        await hass.services.async_call(
            DOMAIN, service, {}, blocking=True, context=Context(user_id=user)
        )
    await hass.async_block_till_done()
    entry = mock_entry.entry_id
    assert f"event=refresh outcome=requested entry={entry} user={user}" in caplog.text
    assert f"event=key_rotation outcome=success entry=- user={user}" in caplog.text
    assert "outcome=denied" not in caplog.text

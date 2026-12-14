"""Shared fixtures; tests never touch a real switch or the network."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Generator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ha_hisource_managed_switches.application.credentials import (
    async_encrypt_settings,
)
from custom_components.ha_hisource_managed_switches.const import (
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
)
from custom_components.ha_hisource_managed_switches.domain.models import (
    ClientEntry,
    ConnectionSettings,
    DeviceIdentity,
    JumboFrame,
    LoopPrevention,
    PortCounters,
    PortData,
    Snapshot,
    SystemSettings,
)

MAC = "aa:bb:cc:dd:ee:ff"
PASSWORD = "example-pass"  # noqa: S105
HOST = "switch.example.invalid"
PKG = "custom_components.ha_hisource_managed_switches"

SETTINGS = ConnectionSettings(
    host=HOST,
    port=80,
    username="admin",
    password=PASSWORD,
    ssl=False,
    verify_ssl=True,
)
IDENTITY = DeviceIdentity(
    mac=MAC,
    name="Lab switch",
    serial="SN0001",
    firmware="V2.0.1_20250416",
    hardware="AN8855",
    ip_address="192.0.2.21",
)


def make_snapshot(
    *,
    link: tuple[int, ...] = (1, 1, 1, 0, 1),
    admin: tuple[int, ...] = (1, 1, 1, 0, 1),
    clients: tuple[ClientEntry, ...] | None = None,
    system: SystemSettings | None = None,
    eee: tuple[bool | None, ...] = (None,) * 5,
) -> Snapshot:
    """Return a five port snapshot like the reference unit."""
    speeds = (3, 3, 2, 1, 3)
    ports = tuple(
        PortData(
            number=i + 1,
            admin_enabled=admin[i] == 1,
            link_up=link[i] == 1,
            speed_code=speeds[i],
            duplex_code=1,
            flow_control_on=False,
            counters=PortCounters(1000 * (i + 1), 2000 * (i + 1), i + 1, i + 2),
            eee_enabled=eee[i],
        )
        for i in range(5)
    )
    return Snapshot(
        identity=IDENTITY,
        ports=ports,
        clients=clients,
        system=system or SystemSettings(),
    )


@pytest.fixture
def fake_port() -> MagicMock:
    """A SwitchPort double that returns the reference snapshot."""
    port = MagicMock()
    port.async_get_identity = AsyncMock(return_value=IDENTITY)
    port.async_fetch = AsyncMock(return_value=make_snapshot())
    port.async_set_ports_enabled = AsyncMock(
        return_value=(True, True, True, True, True)
    )
    port.async_set_loop_prevention = AsyncMock(
        return_value=LoopPrevention(False, "00:00", (0,) * 5)
    )
    port.async_set_jumbo_frame = AsyncMock(return_value=JumboFrame(True, 12))
    port.async_set_eee = AsyncMock(return_value=(False, True, True, True, True))
    port.async_clear_counters = AsyncMock()
    port.async_reboot = AsyncMock()
    port.async_close = AsyncMock()
    return port


@pytest.fixture
async def mock_adapter(
    hass: HomeAssistant, fake_port: MagicMock
) -> AsyncGenerator[MagicMock]:
    """Make every place that builds an adapter return the fake port.

    Reloads started by a flow load platforms in the background; waiting for them
    before the test ends keeps their timers from outliving the test.
    """
    with (
        patch(f"{PKG}.application.onboarding.create_adapter", return_value=fake_port),
        patch(f"{PKG}.create_adapter", return_value=fake_port),
    ):
        yield fake_port
        await hass.async_block_till_done()


@pytest.fixture
def mock_setup_entry() -> Generator[AsyncMock]:
    """Skip the real setup while testing config flows."""
    with patch(f"{PKG}.async_setup_entry", return_value=None, create=True) as mocked:
        yield mocked


@pytest.fixture
async def mock_entry(hass: object) -> MockConfigEntry:
    """A config entry holding encrypted connection settings."""
    data = await async_encrypt_settings(hass, SETTINGS)  # type: ignore[arg-type]
    data["area_id"] = None
    return MockConfigEntry(
        domain=DOMAIN,
        minor_version=CONFIG_ENTRY_MINOR_VERSION,
        unique_id=MAC,
        title="Lab switch",
        data=data,
    )

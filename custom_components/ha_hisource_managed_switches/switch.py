"""Port enable switches."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .const import DOMAIN
from .domain.errors import DeviceError, ProtectedPortError
from .entity import HiSourceEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import HiSourceConfigEntry, HiSourceCoordinator

# Changes are coalesced and serialised by the coordinator.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HiSourceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add one switch per detected port."""
    coordinator = entry.runtime_data
    async_add_entities(
        PortEnabledSwitch(coordinator, port.number) for port in coordinator.data.ports
    )


class PortEnabledSwitch(HiSourceEntity, SwitchEntity):
    """Administrative state of one port (never its link state)."""

    def __init__(self, coordinator: HiSourceCoordinator, port: int) -> None:
        """Create the switch."""
        super().__init__(coordinator, "port_enabled", port)

    @property
    def is_on(self) -> bool | None:
        """Return True when the port is administratively enabled."""
        data = self.port_data
        return None if data is None else data.admin_enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable the port."""
        await self._async_set(enabled=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable the port unless it is protected."""
        await self._async_set(enabled=False)

    async def _async_set(self, *, enabled: bool) -> None:
        await self.async_require_admin()
        assert self._port is not None  # noqa: S101
        try:
            await self.coordinator.async_set_port_enabled(
                self._port, enabled=enabled, user_id=self._user_id
            )
        except ProtectedPortError as exc:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="protected_port",
                translation_placeholders={"port": str(self._port)},
            ) from exc
        except DeviceError as exc:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_failed"
            ) from exc

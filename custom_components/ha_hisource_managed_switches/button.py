"""Maintenance buttons (administrator only, never retried)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .domain.errors import DeviceError, RebootPendingError
from .entity import HiSourceEntity

if TYPE_CHECKING:
    from homeassistant.core import Context, HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import HiSourceConfigEntry, HiSourceCoordinator

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HiSourceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the reboot and purge-counters buttons."""
    coordinator = entry.runtime_data
    # Purge counters is listed before Reboot: critical actions stay at the bottom.
    async_add_entities([ClearCountersButton(coordinator), RebootButton(coordinator)])


class _MaintenanceButton(HiSourceEntity, ButtonEntity):
    """Base for maintenance actions: administrator only, never retried.

    Both buttons are enabled by default; the administrator check and the audit
    log guard them.

    They have no entity category, so they share the Controls card of the device
    page with the port switches instead of getting a Configuration card.
    """

    @property
    def available(self) -> bool:
        """Stay available while the switch reboots.

        An unavailable button comes back with its last-press time, which the
        Activity card shows as one more, unexplained press.
        """
        return True

    async def _async_run(self, context: Context | None) -> None:
        raise NotImplementedError

    async def async_press(self) -> None:
        """Run the action once after the administrator check."""
        await self.async_require_admin()
        try:
            await self._async_run(self._context)
        except DeviceError as exc:
            pending = isinstance(exc, RebootPendingError)
            key = "reboot_pending" if pending else "command_failed"
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key=key
            ) from exc


class RebootButton(_MaintenanceButton):
    """Reboot the switch."""

    _attr_device_class = ButtonDeviceClass.RESTART

    def __init__(self, coordinator: HiSourceCoordinator) -> None:
        """Create the button."""
        super().__init__(coordinator, "reboot")

    async def _async_run(self, context: Context | None) -> None:
        await self.coordinator.async_reboot(context)


class ClearCountersButton(_MaintenanceButton):
    """Ask the switch to clear its traffic counters."""

    def __init__(self, coordinator: HiSourceCoordinator) -> None:
        """Create the button."""
        super().__init__(coordinator, "clear_counters")

    async def _async_run(self, context: Context | None) -> None:
        await self.coordinator.async_clear_counters(context)

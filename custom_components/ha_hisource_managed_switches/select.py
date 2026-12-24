"""Select entities for the settings that offer a list of values."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.select import SelectEntity
from homeassistant.const import EntityCategory
from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN
from .domain.models import JUMBO_CODE_BY_KB
from .entity import HiSourceEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import HiSourceConfigEntry, HiSourceCoordinator

PARALLEL_UPDATES = 0

# Sizes of the switch's Jumbo Frame list, in kilobytes (as option keys).
JUMBO_MTU_OPTIONS = [str(kb) for kb in sorted(JUMBO_CODE_BY_KB)]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HiSourceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the Jumbo Frame MTU select."""
    async_add_entities([JumboMtuSelect(entry.runtime_data)])


class JumboMtuSelect(HiSourceEntity, SelectEntity):
    """Size of Jumbo Frames; it has no value while the feature is off."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = JUMBO_MTU_OPTIONS

    def __init__(self, coordinator: HiSourceCoordinator) -> None:
        """Create the select."""
        super().__init__(coordinator, "jumbo_mtu")

    @property
    def current_option(self) -> str | None:
        """Return the size in kilobytes, or None while Jumbo Frame is off."""
        size = self.coordinator.data.system.jumbo_mtu_kb
        return None if size is None else str(size)

    async def async_select_option(self, option: str) -> None:
        """Change the size; Jumbo Frame must be on, the switch ignores it otherwise."""
        await self.async_require_admin()
        if not self.coordinator.data.system.jumbo_enabled:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="jumbo_frame_off"
            )
        await self.async_run_command(
            lambda: self.coordinator.async_set_jumbo_frame(
                enabled=True, mtu_kb=int(option), context=self._context
            )
        )

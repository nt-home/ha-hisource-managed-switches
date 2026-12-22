"""Port enable switches and the switchable switch features (Configuration card)."""

# pylint: disable=unexpected-keyword-arg  # false positive on kw_only dataclasses

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import Context

from .domain.models import Snapshot
from .entity import HiSourceEntity

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .coordinator import HiSourceConfigEntry, HiSourceCoordinator

# Changes are coalesced and serialised by the coordinator.
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class FeatureSwitchDescription(SwitchEntityDescription):
    """Description of a device level feature that can be switched on and off."""

    value_fn: Callable[[Snapshot], bool | None]
    set_fn: Callable[[HiSourceCoordinator, bool, Context | None], Awaitable[None]]


FEATURE_SWITCHES: tuple[FeatureSwitchDescription, ...] = (
    FeatureSwitchDescription(
        key="loop_prevention",
        translation_key="loop_prevention",
        entity_category=EntityCategory.CONFIG,
        value_fn=lambda s: s.system.loop_prevention,
        set_fn=lambda c, on, context: c.async_set_loop_prevention(
            enabled=on, context=context
        ),
    ),
    FeatureSwitchDescription(
        key="jumbo_frame",
        translation_key="jumbo_frame",
        entity_category=EntityCategory.CONFIG,
        value_fn=lambda s: s.system.jumbo_enabled,
        set_fn=lambda c, on, context: c.async_set_jumbo_frame(
            enabled=on, context=context
        ),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HiSourceConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add one enable switch and one EEE switch per port, and the feature switches."""
    coordinator = entry.runtime_data
    entities: list[SwitchEntity] = []
    for port in coordinator.data.ports:
        entities.append(PortEnabledSwitch(coordinator, port.number))
        entities.append(PortEeeSwitch(coordinator, port.number))
    entities.extend(FeatureSwitch(coordinator, d) for d in FEATURE_SWITCHES)
    async_add_entities(entities)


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
        port = self._port
        assert port is not None  # noqa: S101
        await self.async_run_command(
            lambda: self.coordinator.async_set_port_enabled(
                port, enabled=enabled, context=self._context
            )
        )


class PortEeeSwitch(HiSourceEntity, SwitchEntity):
    """Energy Efficient Ethernet of one port (Configuration card)."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: HiSourceCoordinator, port: int) -> None:
        """Create the switch."""
        super().__init__(coordinator, "port_eee", port)

    @property
    def is_on(self) -> bool | None:
        """Return True when EEE is on (None until the page was read)."""
        data = self.port_data
        return None if data is None else data.eee_enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable EEE on the port."""
        await self._async_set(enabled=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Disable EEE on the port."""
        await self._async_set(enabled=False)

    async def _async_set(self, *, enabled: bool) -> None:
        port = self._port
        assert port is not None  # noqa: S101
        await self.async_run_command(
            lambda: self.coordinator.async_set_port_eee(
                port, enabled=enabled, context=self._context
            )
        )


class FeatureSwitch(HiSourceEntity, SwitchEntity):
    """A device level feature of the switch that can be turned on and off."""

    entity_description: FeatureSwitchDescription

    def __init__(
        self, coordinator: HiSourceCoordinator, description: FeatureSwitchDescription
    ) -> None:
        """Create the switch."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        """Return the feature state (None until its page was read)."""
        return self.entity_description.value_fn(self.coordinator.data)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the feature on."""
        await self._async_set(enabled=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the feature off."""
        await self._async_set(enabled=False)

    async def _async_set(self, *, enabled: bool) -> None:
        await self.async_run_command(
            lambda: self.entity_description.set_fn(
                self.coordinator, enabled, self._context
            )
        )

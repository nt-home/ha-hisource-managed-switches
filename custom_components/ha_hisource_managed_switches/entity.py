"""Shared base class for all entities."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .application.audit import audit
from .const import DOMAIN, MANUFACTURER
from .coordinator import HiSourceCoordinator
from .domain.errors import DeviceError, FeatureConflictError, ProtectedPortError
from .domain.models import PortData


class HiSourceEntity(CoordinatorEntity[HiSourceCoordinator]):
    """Entity of one switch or one of its ports."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: HiSourceCoordinator, key: str, port: int | None = None
    ) -> None:
        """Create the entity; unique ids are ``<mac>_port<N>_<key>``."""
        super().__init__(coordinator)
        identity = coordinator.data.identity
        self._port = port
        prefix = f"{identity.mac}_port{port}" if port else identity.mac
        self._attr_unique_id = f"{prefix}_{key}"
        self._attr_translation_key = key
        if port:
            self._attr_translation_placeholders = {"port": str(port)}
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, identity.mac)},
            connections={(CONNECTION_NETWORK_MAC, identity.mac)},
            manufacturer=MANUFACTURER,
            model=identity.model,
            name=identity.display_name,
            sw_version=identity.firmware,
        )

    @property
    def port_data(self) -> PortData | None:
        """Return the shared snapshot's data for this entity's port."""
        if self._port is None:
            return None
        return self.coordinator.data.port(self._port)

    @property
    def available(self) -> bool:
        """Port entities need their port to exist in the last snapshot."""
        if self._port is not None and self.port_data is None:
            return False
        return super().available

    @property
    def _user_id(self) -> str | None:
        """Return the id of the user behind the current call, if any."""
        return self._context.user_id if self._context else None

    async def async_require_admin(self) -> None:
        """Allow only administrators (or internal callers) to change the switch."""
        user_id = self._user_id
        if user_id is None:
            return
        user = await self.hass.auth.async_get_user(user_id)
        if user is None or not user.is_admin:
            audit("access", "denied", self.coordinator.config_entry.entry_id, user_id)
            raise Unauthorized(context=self._context, entity_id=self.entity_id)

    async def async_run_command(self, command: Callable[[], Awaitable[None]]) -> None:
        """Run a configuration write after the administrator check.

        A device error becomes a translated Home Assistant error; a protected port
        or a setting the switch refuses because of another active feature is a
        validation error.
        """
        await self.async_require_admin()
        try:
            await command()
        except ProtectedPortError as exc:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="protected_port",
                translation_placeholders={"port": str(self._port)},
            ) from exc
        except FeatureConflictError as exc:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="feature_conflict"
            ) from exc
        except DeviceError as exc:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_failed"
            ) from exc

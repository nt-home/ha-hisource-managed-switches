"""Repair issues raised by the integration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers import issue_registry as ir

from ..const import (
    CONF_SSL,
    CONF_VERIFY_SSL,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    ISSUE_CERT_VERIFICATION_DISABLED,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant


def sync_certificate_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Raise the issue while TLS is on and certificate verification is off."""
    issue_id = f"{ISSUE_CERT_VERIFICATION_DISABLED}_{entry.entry_id}"
    if not entry.data.get(CONF_SSL) or entry.data.get(
        CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL
    ):
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_CERT_VERIFICATION_DISABLED,
        config_entry_id=entry.entry_id,
    )

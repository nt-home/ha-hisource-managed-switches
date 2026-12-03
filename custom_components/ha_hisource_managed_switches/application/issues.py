"""Repair issues raised by the integration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers import issue_registry as ir

from ..const import (
    CONF_PINNED_FINGERPRINT,
    CONF_SSL,
    CONF_VERIFY_SSL,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    ISSUE_CERT_VERIFICATION_DISABLED,
    ISSUE_CERTIFICATE_CHANGED,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant


def _sync(hass: HomeAssistant, entry: ConfigEntry, key: str, *, raised: bool) -> None:
    issue_id = f"{key}_{entry.entry_id}"
    if not raised:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=key,
        translation_placeholders={"title": entry.title},
        config_entry_id=entry.entry_id,
    )


def sync_certificate_issue(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Raise the issue while TLS is on, verification is off and no pin is set."""
    unprotected = (
        bool(entry.data.get(CONF_SSL))
        and not entry.data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)
        and not entry.data.get(CONF_PINNED_FINGERPRINT)
    )
    _sync(hass, entry, ISSUE_CERT_VERIFICATION_DISABLED, raised=unprotected)


def sync_certificate_changed_issue(
    hass: HomeAssistant, entry: ConfigEntry, *, raised: bool
) -> None:
    """Raise or clear the issue for a certificate that no longer matches its pin."""
    _sync(hass, entry, ISSUE_CERTIFICATE_CHANGED, raised=raised)

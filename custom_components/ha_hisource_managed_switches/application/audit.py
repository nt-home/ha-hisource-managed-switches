"""Audit records for security relevant events (no secrets, no addresses)."""

from __future__ import annotations

import logging

AUDIT_LOGGER = logging.getLogger("custom_components.ha_hisource_managed_switches.audit")


def audit(event: str, outcome: str, entry_id: str | None = None) -> None:
    """Write one audit record carrying only event, outcome and entry id."""
    AUDIT_LOGGER.info(
        "audit event=%s outcome=%s entry=%s", event, outcome, entry_id or "-"
    )

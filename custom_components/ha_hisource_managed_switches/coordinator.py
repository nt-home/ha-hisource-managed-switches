"""Data update coordinator: one per switch, one shared snapshot."""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.core import callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .application.audit import audit
from .application.issues import sync_certificate_changed_issue
from .const import (
    BACKOFF_BASE_SECONDS,
    COALESCE_DELAY_SECONDS,
    DEFAULT_SCAN_INTERVAL,
    DEGRADED_AFTER_FAILURES,
    DOMAIN,
    EVENT_BUS_NAME,
    MAX_BACKOFF_SECONDS,
    OPT_CLIENT_EVENTS,
    OPT_PROTECTED_PORTS,
    OPT_SCAN_INTERVAL,
    REBOOT_CONFIRM_SECONDS,
)
from .domain.errors import (
    CannotConnectError,
    CertificateError,
    CertificateMismatchError,
    DeviceError,
    InvalidAuthError,
    MaxSessionsError,
    NotAppliedError,
    ParseError,
    ProtectedPortError,
    RebootPendingError,
    UnsupportedDeviceError,
)
from .domain.events import ClientTracker, UplinkTracker, diff_snapshots
from .domain.models import Snapshot

if TYPE_CHECKING:
    from collections.abc import Mapping

    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import Context, HomeAssistant
    from homeassistant.helpers.device_registry import DeviceEntry

    from .domain.models import ClientEvent
    from .domain.ports import SwitchPort

_LOGGER = logging.getLogger(__name__)

type HiSourceConfigEntry = ConfigEntry[HiSourceCoordinator]
type EventListener = Callable[[int, str, dict[str, Any], Context | None], None]


@dataclass
class _Batch:
    """Port changes collected within the coalescing window."""

    requests: dict[int, bool] = field(default_factory=dict)
    # Who asked for each port, so the event of a port names its own caller.
    contexts: dict[int, Context | None] = field(default_factory=dict)
    # Ports the switch still shows in the old state after the write.
    rejected: frozenset[int] = frozenset()
    done: asyncio.Event = field(default_factory=asyncio.Event)
    error: BaseException | None = None


class HiSourceCoordinator(DataUpdateCoordinator[Snapshot]):
    """Refresh and control one switch."""

    config_entry: HiSourceConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: HiSourceConfigEntry, client: SwitchPort
    ) -> None:
        """Create the coordinator with the options driven interval."""
        self._base = int(entry.options.get(OPT_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(seconds=self._base),
            always_update=False,
        )
        self.client = client
        self.consecutive_failures = 0
        self.last_refresh_seconds: float | None = None
        self.last_error_class: str | None = None
        self._listeners_events: list[EventListener] = []
        # Events held back until the entities show the change they report; None
        # while events are fired at once.
        self._deferred: list[tuple[int, str, dict[str, Any], Context | None]] | None
        self._deferred = None
        # Client join and leave events are opt-in; the tracker only runs when on.
        self._clients = ClientTracker()
        self._uplink = UplinkTracker()
        self._op_lock = asyncio.Lock()
        self._batch: _Batch | None = None
        self._rebooting = False
        # A reboot is confirmed by an outage or by counters that start over; it
        # fails when neither shows within REBOOT_CONFIRM_SECONDS.
        self._reboot_deadline = 0.0
        self._reboot_outage = False
        self._reboot_baseline = 0
        # Callers of the reboot action that wait for the verdict.
        self._reboot_waiters: list[asyncio.Future[str]] = []
        # Physical state of the switch: it counts as offline only after repeated
        # connection failures; any answer (even a refusal) proves it is online.
        self._unreachable = False
        self._offline_announced = False
        self.online_since: datetime | None = None
        # Set while the last refresh found another switch at the address; every
        # write is refused until the configured switch answers again.
        self._wrong_device = False

    @property
    def protected_ports(self) -> frozenset[int]:
        """Return the ports that must never be disabled."""
        raw = self.config_entry.options.get(OPT_PROTECTED_PORTS, [])
        return frozenset(int(port) for port in raw)

    @property
    def client_events_enabled(self) -> bool:
        """Return True when client join and leave events are switched on."""
        return bool(self.config_entry.options.get(OPT_CLIENT_EVENTS, False))

    @property
    def node_reachable(self) -> bool:
        """Return True when the switch is reachable: the last refresh succeeded."""
        return self.last_update_success

    @property
    def availability_state(self) -> str:
        """Return the physical state: ``online`` unless the switch stays silent."""
        return "offline" if self._unreachable else "online"

    def async_add_event_listener(self, listener: EventListener) -> Callable[[], None]:
        """Register an event callback and return its remover."""
        self._listeners_events.append(listener)

        def _remove() -> None:
            if listener in self._listeners_events:
                self._listeners_events.remove(listener)

        return _remove

    def _emit(
        self,
        port: int,
        event_type: str,
        previous: str,
        new: str,
        context: Context | None = None,
    ) -> None:
        data = {
            "port": port,
            "previous": previous,
            "new": new,
            "timestamp": dt_util.utcnow().isoformat(),
        }
        self._dispatch(port, event_type, data, context)

    def _dispatch(
        self,
        port: int,
        event_type: str,
        data: dict[str, Any],
        context: Context | None = None,
    ) -> None:
        """Send one event to the event entities and the bus, or hold it back."""
        if self._deferred is not None:
            self._deferred.append((port, event_type, data, context))
            return
        for listener in list(self._listeners_events):
            listener(port, event_type, data, context)
        self._fire_bus_event(event_type, data, context)

    def _defer_events(self) -> None:
        """Hold events back until ``_flush_events``; nothing may await in between.

        An automation runs the moment its event fires. If that were before the
        entities are updated, its conditions would read the state from before the
        change. The first refresh has no entities, so it never defers.
        """
        if self.data is not None:
            self._deferred = []

    def _flush_events(self) -> None:
        """Fire the events that were held back."""
        events, self._deferred = self._deferred or [], None
        for event in events:
            self._dispatch(*event)

    @callback
    def _async_refresh_finished(self) -> None:
        """Update the entities, then fire the events of the refresh."""
        if self._deferred:
            self.async_update_listeners()
        self._flush_events()

    def _device(self) -> DeviceEntry | None:
        """Return the registry entry of the switch, once it exists."""
        mac = self.config_entry.unique_id
        if not mac:
            return None
        return dr.async_get(self.hass).async_get_device_by_identifier(
            (DOMAIN, mac), self.config_entry.entry_id
        )

    def _sync_firmware(self, new: Snapshot) -> None:
        """Show a new firmware version on the device page without a reload."""
        if self.data is None or self.data.identity.firmware == new.identity.firmware:
            return
        device = self._device()
        if device is not None:
            dr.async_get(self.hass).async_update_device(
                device.id, sw_version=new.identity.firmware
            )

    def _fire_bus_event(
        self, event_type: str, data: dict[str, Any], context: Context | None = None
    ) -> None:
        """Fire the bus event the logbook shows on the device's Activity card."""
        payload: dict[str, Any] = {"type": event_type, **data}
        device = self._device()
        if device is not None:
            payload["device_id"] = device.id
            payload["device_name"] = device.name_by_user or device.name
        self.hass.bus.async_fire(EVENT_BUS_NAME, payload, context=context)

    def _emit_client(self, event: ClientEvent) -> None:
        """Report a client; the MAC address is the only name the switch knows."""
        data = {
            "port": event.port,
            "client_mac": event.mac,
            "client_name": event.mac,
            "previous": "",
            "new": event.event_type,
            "timestamp": dt_util.utcnow().isoformat(),
        }
        self._dispatch(event.port, event.event_type, data)

    def _emit_device(self, event_type: str, context: Context | None = None) -> None:
        self._emit(0, event_type, "", event_type, context)

    def _publish_events(
        self, new: Snapshot, contexts: Mapping[int, Context | None] | None = None
    ) -> None:
        """Fire the events of a change; ``contexts`` names the caller per port."""
        if self.data is None:
            return
        callers = contexts or {}
        for event in diff_snapshots(self.data, new):
            self._emit(
                event.port,
                event.event_type,
                event.previous,
                event.new,
                callers.get(event.port),
            )

    async def _async_update_data(self) -> Snapshot:
        started = time.monotonic()
        async with self._op_lock:
            try:
                snapshot = await self.client.async_fetch()
                self._check_device(snapshot)
            except DeviceError as exc:
                if isinstance(exc, UnsupportedDeviceError):
                    self._wrong_device = True
                self._defer_events()
                # A switch that is still booting can show its login page; only a
                # rejection outside the reboot is about the credentials.
                if isinstance(exc, InvalidAuthError) and not (
                    self._reboot_window_open or self._return_awaited
                ):
                    self._register_auth_failure()
                    raise ConfigEntryAuthFailed(
                        translation_domain=DOMAIN, translation_key="invalid_auth"
                    ) from exc
                if isinstance(exc, CertificateMismatchError):
                    audit("certificate", "mismatch", self.config_entry.entry_id)
                    sync_certificate_changed_issue(
                        self.hass, self.config_entry, raised=True
                    )
                self._register_failure(exc)
                raise UpdateFailed(
                    translation_domain=DOMAIN, translation_key=_error_key(exc)
                ) from exc
        self.last_refresh_seconds = time.monotonic() - started
        self._defer_events()
        self._after_success(snapshot)
        self._sync_firmware(snapshot)
        self._publish_events(snapshot)
        changed = self._uplink.observe(snapshot.uplink_port)
        snapshot = replace(snapshot, uplink_port=self._uplink.port)
        if changed is not None:
            self._emit(0, "uplink_changed", str(changed[0]), str(changed[1]))
        if self.client_events_enabled:
            for event in self._clients.observe(snapshot.learned_clients):
                self._emit_client(event)
        return snapshot

    def _check_device(self, snapshot: Snapshot) -> None:
        """Remember whether the configured switch answered; refuse another one.

        Raises:
            UnsupportedDeviceError: Another switch answers at the address.
        """
        self._wrong_device = snapshot.identity.mac != self.config_entry.unique_id
        self._require_device()

    def _require_device(self) -> None:
        """Refuse an operation while another switch answers at the address.

        Raises:
            UnsupportedDeviceError: The last refresh found another switch.
        """
        if self._wrong_device:
            raise UnsupportedDeviceError("wrong device")

    def _mark_answered(self) -> None:
        """Record that the switch answered, even if only with a refusal."""
        was_unreachable = self._unreachable
        self._unreachable = False
        if was_unreachable and self._offline_announced and not self._rebooting:
            self._emit_device("node_online")
        if was_unreachable:
            self.online_since = dt_util.utcnow()
        self._offline_announced = False

    @property
    def _reboot_window_open(self) -> bool:
        """Return True while a pending reboot may still be confirmed."""
        return self._rebooting and time.monotonic() < self._reboot_deadline

    @property
    def _return_awaited(self) -> bool:
        """Return True while a caller waits for a switch that was seen going down."""
        return self._reboot_outage and bool(self._reboot_waiters)

    def _settle_waiters(self, verdict: str) -> None:
        """Tell every caller that waits for the reboot how it ended."""
        for waiter in self._reboot_waiters:
            if not waiter.done():
                waiter.set_result(verdict)

    async def async_shutdown(self) -> None:
        """Stop refreshing; nothing can confirm a reboot any more."""
        await super().async_shutdown()
        self._settle_waiters("failed")

    def _reboot_verdict(self, snapshot: Snapshot) -> str | None:
        """Return ``confirmed``, ``failed`` or ``None`` while a reboot is pending.

        Proof of a reboot is an outage seen after the command, or traffic counters
        that are lower than before it (they start over when the switch boots).
        """
        if not self._rebooting:
            return None
        if self._reboot_outage or _counter_total(snapshot) < self._reboot_baseline:
            return "confirmed"
        return None if self._reboot_window_open else "failed"

    def _after_success(self, snapshot: Snapshot) -> None:
        verdict = self._reboot_verdict(snapshot)
        if verdict is not None:
            self._settle_waiters(verdict)
        elif self._return_awaited:
            # Back after the confirmation window, within the timeout of the caller.
            self._settle_waiters("confirmed")
        if verdict == "confirmed":
            self._emit_device("node_rebooted")
            self._unreachable = False
            self._offline_announced = False
            self.online_since = dt_util.utcnow()
        else:
            if verdict == "failed":
                self._emit_device("node_reboot_failed")
            elif self.consecutive_failures > 0:
                self._emit_device("device_recovered")
            self._mark_answered()
        if self.online_since is None:
            self.online_since = dt_util.utcnow()
        pending = self._rebooting and verdict is None
        self._rebooting = pending
        self.consecutive_failures = 0
        self.last_error_class = None
        self.update_interval = timedelta(
            seconds=BACKOFF_BASE_SECONDS if pending else self._base
        )

    def _expire_reboot(self) -> None:
        """End a pending reboot whose confirmation window has passed.

        A switch that stays silent past ``REBOOT_CONFIRM_SECONDS`` is reported like
        any other unreachable switch, and a new reboot is accepted again. Callers
        waiting for a switch that went down keep waiting until their own timeout;
        without an outage they learn at once that the reboot was not confirmed.
        """
        if not self._rebooting or self._reboot_window_open:
            return
        self._rebooting = False
        if not self._reboot_outage:
            # The switch only refused; it was never seen going down.
            self._settle_waiters("failed")
            self._emit_device("node_reboot_failed")
        if self.consecutive_failures > DEGRADED_AFTER_FAILURES:
            # The usual announcement at the threshold was held back by the reboot.
            self._emit_device("device_unreachable")
        if self._unreachable and not self._offline_announced:
            self._offline_announced = True
            self._emit_device("node_offline")

    def _register_auth_failure(self) -> None:
        """Record a rejected login: the switch is online but gives no data."""
        audit("authentication", "failure", self.config_entry.entry_id)
        was_unreachable = self._unreachable
        self._mark_answered()
        self._expire_reboot()
        self._emit_device("authentication_failed")
        if was_unreachable:
            self.async_update_listeners()

    def _register_failure(self, exc: DeviceError) -> None:
        # Any other error (certificate, session limit, unusable page) is an answer.
        silent = isinstance(exc, CannotConnectError) and not isinstance(exc, ParseError)
        was_unreachable = self._unreachable
        self.consecutive_failures += 1
        self._reboot_outage = self._reboot_outage or (self._rebooting and silent)
        self._expire_reboot()
        self.last_error_class = type(exc).__name__
        if self.consecutive_failures == DEGRADED_AFTER_FAILURES:
            _LOGGER.warning(
                "The switch has not answered for %d consecutive refreshes",
                DEGRADED_AFTER_FAILURES,
            )
            if not self._rebooting:
                self._emit_device("device_unreachable")
        if not silent:
            self._mark_answered()
        elif (
            self.consecutive_failures >= DEGRADED_AFTER_FAILURES
            and not self._unreachable
        ):
            self._unreachable = True
            if not self._rebooting:
                self._offline_announced = True
                self._emit_device("node_offline")
        if (
            self.consecutive_failures == DEGRADED_AFTER_FAILURES
            or self._unreachable != was_unreachable
        ):
            # The base class skips listener updates on repeated failures, so
            # publish the connectivity and availability sensor changes.
            self.async_update_listeners()
        if self._return_awaited:
            # No back-off, or the return is noticed only after the caller gave up.
            self.update_interval = timedelta(seconds=BACKOFF_BASE_SECONDS)
            return
        backoff = min(
            BACKOFF_BASE_SECONDS * 2 ** (self.consecutive_failures - 1),
            MAX_BACKOFF_SECONDS,
        )
        jitter = random.uniform(0, backoff * 0.1)  # noqa: S311
        # A rebooting switch is back within seconds, whatever the refresh interval.
        floor = 0 if self._rebooting else self._base
        self.update_interval = timedelta(seconds=max(floor, backoff + jitter))

    async def async_set_port_enabled(
        self, port: int, *, enabled: bool, context: Context | None = None
    ) -> None:
        """Queue a change; changes within the window become one write per value."""
        entry_id = self.config_entry.entry_id
        user_id = _user_id(context)
        if not enabled and port in self.protected_ports:
            audit("port_change", "denied", entry_id, user_id)
            raise ProtectedPortError
        audit("port_change", "requested", entry_id, user_id)
        try:
            await self._async_queue_port(port, enabled, context)
        except BaseException:
            audit("port_change", "failure", entry_id, user_id)
            raise
        audit("port_change", "success", entry_id, user_id)

    async def _async_queue_port(
        self, port: int, enabled: bool, context: Context | None
    ) -> None:
        batch = self._batch
        if batch is not None:
            batch.requests[port] = enabled
            batch.contexts[port] = context
            await batch.done.wait()
            if batch.error is not None:
                raise batch.error
            if port in batch.rejected:
                raise NotAppliedError
            return
        batch = self._batch = _Batch()
        batch.requests[port] = enabled
        batch.contexts[port] = context
        try:
            await asyncio.sleep(COALESCE_DELAY_SECONDS)
            self._batch = None
            batch.rejected = await self._async_apply(batch.requests, batch.contexts)
        except asyncio.CancelledError:
            # The leader was cancelled, not the callers that joined its batch:
            # they get a command error instead of a foreign cancellation.
            batch.error = CannotConnectError("cancelled")
            raise
        except BaseException as exc:
            batch.error = exc
            raise
        finally:
            if self._batch is batch:
                self._batch = None
            batch.done.set()
        if port in batch.rejected:
            raise NotAppliedError

    async def _async_apply(
        self,
        requests: Mapping[int, bool],
        contexts: Mapping[int, Context | None] | None = None,
    ) -> frozenset[int]:
        """Write the requested states; return the ports the switch did not change."""
        async with self._op_lock:
            self._require_device()
            confirmed: tuple[bool, ...] | None = None
            for value in (True, False):
                ports = sorted(p for p, enabled in requests.items() if enabled is value)
                if value is False:
                    ports = [p for p in ports if p not in self.protected_ports]
                if ports:
                    confirmed = await self.client.async_set_ports_enabled(
                        ports, enabled=value
                    )
                    # At once: the second write may fail after the first applied.
                    self._publish_ports(confirmed, contexts)
            if confirmed is None:
                return frozenset(requests)
            return frozenset(
                port
                for port, enabled in requests.items()
                if port > len(confirmed) or confirmed[port - 1] != enabled
            )

    def _publish_ports(
        self,
        confirmed: tuple[bool, ...],
        contexts: Mapping[int, Context | None] | None,
    ) -> None:
        """Publish the port states the switch confirmed after a write."""
        ports = tuple(
            replace(p, admin_enabled=confirmed[p.number - 1])
            if p.number <= len(confirmed)
            else p
            for p in self.data.ports
        )
        self._publish_snapshot(replace(self.data, ports=ports), contexts)

    def _publish_snapshot(
        self, snapshot: Snapshot, contexts: Mapping[int, Context | None] | None = None
    ) -> None:
        """Publish a snapshot patched with a confirmed write and fire its events."""
        self._defer_events()
        self._publish_events(snapshot, contexts)
        self.async_set_updated_data(snapshot)
        self._flush_events()

    async def _async_configure[T](
        self,
        action: str,
        context: Context | None,
        call: Callable[[], Awaitable[T]],
        *,
        patch: Callable[[T], Snapshot],
        applied: Callable[[T], bool],
        port: int = 0,
    ) -> None:
        """Run one configuration write under the operation lock, with audit records.

        ``call`` returns what the switch shows after the write. ``patch`` puts that
        into the snapshot, which is published whether or not it is the wanted value.

        Raises:
            NotAppliedError: The switch still shows another value (``applied``).
        """
        entry_id = self.config_entry.entry_id
        user_id = _user_id(context)
        audit(action, "requested", entry_id, user_id)
        try:
            async with self._op_lock:
                self._require_device()
                result = await call()
                self._publish_snapshot(patch(result), {port: context})
            if not applied(result):
                raise NotAppliedError
        except DeviceError:
            audit(action, "failure", entry_id, user_id)
            raise
        audit(action, "success", entry_id, user_id)

    async def async_set_loop_prevention(
        self, *, enabled: bool, context: Context | None = None
    ) -> None:
        """Turn Loop Prevention on or off and publish the confirmed setting."""
        await self._async_configure(
            "loop_prevention_change",
            context,
            lambda: self.client.async_set_loop_prevention(enabled=enabled),
            patch=lambda result: replace(
                self.data,
                system=replace(
                    self.data.system,
                    loop_prevention=result.enabled,
                    loop_recovery_time=result.recovery_time,
                ),
            ),
            applied=lambda result: result.enabled == enabled,
        )

    async def async_set_jumbo_frame(
        self,
        *,
        enabled: bool,
        mtu_kb: int | None = None,
        context: Context | None = None,
    ) -> None:
        """Turn Jumbo Frame on or off, or change its size, and publish the result."""
        await self._async_configure(
            "jumbo_frame_change",
            context,
            lambda: self.client.async_set_jumbo_frame(enabled=enabled, mtu_kb=mtu_kb),
            patch=lambda result: replace(
                self.data,
                system=replace(
                    self.data.system,
                    jumbo_enabled=result.enabled,
                    jumbo_mtu_kb=result.mtu_kb,
                ),
            ),
            applied=lambda result: (
                result.enabled == enabled and mtu_kb in (None, result.mtu_kb)
            ),
        )

    async def async_set_port_eee(
        self, port: int, *, enabled: bool, context: Context | None = None
    ) -> None:
        """Enable or disable EEE on one port and publish the confirmed states."""
        await self._async_configure(
            "port_eee_change",
            context,
            lambda: self.client.async_set_eee([port], enabled=enabled),
            patch=lambda confirmed: replace(
                self.data,
                ports=tuple(
                    replace(p, eee_enabled=confirmed[p.number - 1])
                    if p.number <= len(confirmed)
                    else p
                    for p in self.data.ports
                ),
            ),
            applied=lambda confirmed: confirmed[port - 1 : port] == (enabled,),
            port=port,
        )

    async def async_clear_counters(self, context: Context | None = None) -> None:
        """Ask the switch to clear all counters; never retried."""
        entry_id = self.config_entry.entry_id
        user_id = _user_id(context)
        audit("clear_counters", "requested", entry_id, user_id)
        try:
            async with self._op_lock:
                self._require_device()
                await self.client.async_clear_counters(
                    [p.number for p in self.data.ports]
                )
                # Low counters are no longer proof of a reboot that is pending.
                self._reboot_baseline = 0
        except DeviceError:
            audit("clear_counters", "failure", entry_id, user_id)
            raise
        audit("clear_counters", "success", entry_id, user_id)
        self._emit_device("counters_reset", context)
        await self.async_request_refresh()

    async def async_reboot(
        self, context: Context | None = None, *, wait_timeout: float | None = None
    ) -> None:
        """Reboot the switch once and mark the entities unavailable.

        With ``wait_timeout`` the call returns only once the reboot is confirmed
        (the switch answers again) and raises when it is not within that time, or
        when no sign of the reboot is seen within ``REBOOT_CONFIRM_SECONDS``.
        """
        entry_id = self.config_entry.entry_id
        user_id = _user_id(context)
        # The pending check and the command share the operation lock, so two
        # presses at the same moment can never send the command twice.
        async with self._op_lock:
            if self._rebooting:
                audit("reboot", "denied", entry_id, user_id)
                raise RebootPendingError
            audit("reboot", "requested", entry_id, user_id)
            try:
                self._require_device()
                await self.client.async_reboot()
            except DeviceError:
                audit("reboot", "failure", entry_id, user_id)
                raise
            self._rebooting = True
            self._reboot_outage = False
            self._reboot_baseline = _counter_total(self.data)
            self._reboot_deadline = time.monotonic() + REBOOT_CONFIRM_SECONDS
        audit("reboot", "success", entry_id, user_id)
        waiter: asyncio.Future[str] | None = None
        if wait_timeout is not None:
            waiter = self.hass.loop.create_future()
            self._reboot_waiters.append(waiter)
        self._emit_device("node_reboot_requested", context)
        self.last_update_success = False
        self.async_update_listeners()
        # A new interval only counts from the next schedule, so schedule it now: the
        # refresh already planned can be ten minutes away.
        self.update_interval = timedelta(seconds=BACKOFF_BASE_SECONDS)
        self._schedule_refresh()
        if waiter is not None and wait_timeout is not None:
            await self._async_wait_reboot(waiter, wait_timeout)

    async def _async_wait_reboot(
        self, waiter: asyncio.Future[str], limit: float
    ) -> None:
        """Wait for the reboot verdict; raise when it fails or takes too long."""
        try:
            verdict = await asyncio.wait_for(waiter, limit)
        except TimeoutError as exc:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="reboot_wait_timeout",
                translation_placeholders={"seconds": str(int(limit))},
            ) from exc
        finally:
            self._reboot_waiters.remove(waiter)
        if verdict != "confirmed":
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="reboot_not_confirmed"
            )


def _user_id(context: Context | None) -> str | None:
    """Return the id of the user behind a call, for the audit record."""
    return context.user_id if context else None


def _counter_total(snapshot: Snapshot) -> int:
    """Return the sum of all traffic counters, which only a reboot makes drop."""
    return sum(
        c.tx_bytes + c.rx_bytes + c.tx_packets + c.rx_packets
        for c in (port.counters for port in snapshot.ports)
    )


def _error_key(exc: DeviceError) -> str:
    if isinstance(exc, CertificateMismatchError):
        return "certificate_changed"
    if isinstance(exc, CertificateError):
        return "certificate_error"
    if isinstance(exc, MaxSessionsError):
        return "max_sessions"
    if isinstance(exc, UnsupportedDeviceError):
        return "wrong_device"
    return "cannot_connect"

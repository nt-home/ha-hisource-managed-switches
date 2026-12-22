"""Shared constants for the HiSource Managed Switches integration."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "ha_hisource_managed_switches"
PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.DEVICE_TRACKER,
    Platform.EVENT,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

MANUFACTURER = "HiSource"

# Config entry data keys. Host, port, username and password are stored encrypted.
CONF_SSL = "ssl"
CONF_VERIFY_SSL = "verify_ssl"
# SHA-256 of the DER certificate, stored plain (a public value). CONF_PIN_CERTIFICATE
# is a form-only switch and is never stored.
CONF_PINNED_FINGERPRINT = "pinned_fingerprint"
CONF_PIN_CERTIFICATE = "pin_certificate"
CONF_AREA_ID = "area_id"
SECTION_REFRESH = "refresh"
SECTION_PORTS = "ports"
SECTION_DEVICE = "device"
SECTION_CLIENTS = "clients"
SENSITIVE_KEYS = ("host", "port", "username", "password")

# Options keys.
OPT_SCAN_INTERVAL = "scan_interval"
OPT_SLOW_INTERVAL = "slow_interval"
OPT_PROTECTED_PORTS = "protected_ports"
OPT_CLIENT_EVENTS = "client_events"
OPT_TRACK_ALL = "track_all_clients"
OPT_CONSIDER_HOME = "consider_home"

DEFAULT_USERNAME = "admin"
DEFAULT_PORT_HTTP = 80
DEFAULT_PORT_HTTPS = 443
DEFAULT_SSL = True
DEFAULT_VERIFY_SSL = True
DEFAULT_PIN_CERTIFICATE = True
MAX_CREDENTIAL_LENGTH = 16

DEFAULT_CONSIDER_HOME = 180
MIN_CONSIDER_HOME = 0
MAX_CONSIDER_HOME = 3600
DEFAULT_SCAN_INTERVAL = 30
MIN_SCAN_INTERVAL = 10
MAX_SCAN_INTERVAL = 600
# Refresh of the identity and System Config pages, in minutes.
DEFAULT_SLOW_INTERVAL = 10
MIN_SLOW_INTERVAL = 5
MAX_SLOW_INTERVAL = 1440
BACKOFF_BASE_SECONDS = 10
MAX_BACKOFF_SECONDS = 300
DEGRADED_AFTER_FAILURES = 3
# A reboot counts as failed when the switch showed no sign of it in this time.
REBOOT_CONFIRM_SECONDS = 180
# Wait for online of the reboot_node action, as in ha-linksys-routers.
REBOOT_WAIT_DEFAULT_SECONDS = 300
REBOOT_WAIT_MIN_SECONDS = 30
REBOOT_WAIT_MAX_SECONDS = 1800
IDENTITY_REFRESH_SECONDS = 600
COALESCE_DELAY_SECONDS = 0.05
# The whole setup probe, including its sign-in, must finish within this.
PROBE_TIMEOUT_SECONDS = 30
# 1.2 scopes the unique ids of client trackers to their switch.
CONFIG_ENTRY_MINOR_VERSION = 2

ISSUE_CERT_VERIFICATION_DISABLED = "certificate_verification_disabled"
ISSUE_CERTIFICATE_CHANGED = "certificate_changed"

# Bus event that the logbook turns into Activity card entries.
EVENT_BUS_NAME = f"{DOMAIN}_event"

# Event entity types.
PORT_EVENT_TYPES = [
    "link_up",
    "link_down",
    "port_enabled",
    "port_disabled",
    "port_speed_changed",
    "port_loop_detected",
    "port_loop_cleared",
    "port_eee_enabled",
    "port_eee_disabled",
]
# Client activity, with the names ha-linksys-velop uses for the same events.
CLIENT_EVENT_TYPES = ["client_joined", "client_left"]
# Names shared with ha-linksys-velop (node_*, authentication_failed) keep the same
# spelling there so automations read alike across both integrations.
DEVICE_EVENT_TYPES = [
    "device_unreachable",
    "device_recovered",
    "node_online",
    "node_offline",
    "node_rebooted",
    "node_reboot_requested",
    "node_firmware_updated",
    "counters_reset",
    "authentication_failed",
    "uplink_changed",
    "node_reboot_failed",
    "loop_prevention_enabled",
    "loop_prevention_disabled",
    "jumbo_frame_enabled",
    "jumbo_frame_disabled",
    "jumbo_mtu_changed",
]

CONNECTION_STATES = ["connected", "disconnected"]
AVAILABILITY_STATES = ["online", "offline"]

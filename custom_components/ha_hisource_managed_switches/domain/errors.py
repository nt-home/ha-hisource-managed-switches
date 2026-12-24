"""Domain errors raised across layer boundaries."""

from __future__ import annotations


class DeviceError(Exception):
    """Base class for every error raised by this integration."""


class CannotConnectError(DeviceError):
    """The switch could not be reached or answered with unusable data."""


class NotSentError(CannotConnectError):
    """The request never left Home Assistant, so the switch did not act on it."""


class ParseError(CannotConnectError):
    """A switch response was malformed, oversized or too short."""


class InvalidAuthError(DeviceError):
    """The switch rejected the credentials."""


class CertificateError(DeviceError):
    """The TLS certificate of the switch could not be verified."""


class CertificateMismatchError(DeviceError):
    """The switch presented another certificate than the pinned one."""


class MaxSessionsError(DeviceError):
    """The switch refused the login because all session slots are in use."""


class UnsupportedDeviceError(DeviceError):
    """The device does not look like a supported HiSource switch."""


class InvalidHostError(DeviceError):
    """The supplied host is not an acceptable switch address."""


class InvalidInputError(DeviceError):
    """A user supplied value (port, user name, password) is not acceptable."""


class SecretUnavailableError(DeviceError):
    """The stored secret cannot be decrypted (missing or wrong key)."""


class ProtectedPortError(DeviceError):
    """The operation would disable a protected port."""


class NotAppliedError(DeviceError):
    """The switch took a setting but still shows the old value."""


class FeatureConflictError(DeviceError):
    """The switch cannot apply the setting while another feature is active."""


class RebootPendingError(DeviceError):
    """A reboot is already under way, so another one is refused."""

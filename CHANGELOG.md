# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [2.0.3] - 2026-12-24

Minimum Home Assistant version: 2026.11.0. Security fixes are provided for the latest release only. Removing the last switch deletes the stored encryption keys.

### Added

- Added audit records for manual refreshes, automatic key rotation, key retirement and removal, failed reauthentication and failed reconfiguration
- Added an "Enter whole numbers only" error to the options form
- Added regression tests for every fix below
- Added requirements PRQ-SEC-07 to PRQ-SEC-10 and decision A12 to the product requirements

### Changed

- Changed Reconfigure to ask for the password when certificate verification is turned off, or when a pin is removed or replaced
- Changed key rotation to keep all earlier keys for at least one day
- Changed quotes, backticks, square and angle brackets in text from the switch to look-alike characters
- Changed the documents to example addresses and to the new rules for connection errors, rotation and audit records
- Changed the version to 2.0.3 in `manifest.json` and `pyproject.toml`

### Fixed

- Fixed reboot, counter reset and port commands being sent twice when the switch dropped the connection
- Fixed a reboot being reported as sent when no connection to the switch could be made
- Fixed a key rotation being recorded as done although a stored login could not be read, and being blocked by an ignored entry
- Fixed the first change of a port batch staying hidden when the second one failed
- Fixed a crash on a port or option value that is not a whole number
- Fixed a crash on a malformed session cookie, which also left the connection open
- Fixed a crash on very long numbers in the MAC address table
- Fixed the wrong claim in `tools/capture_readonly.py` that the password is redacted

### Security

- Fixed commands reaching another switch that took over the address after a lost session; every new login now checks the MAC address first
- Fixed the stored password being sent to a certificate that was not the pinned one during Reconfigure
- Fixed a crafted page blocking Home Assistant for several seconds
- Fixed control characters and markup from the switch reaching names, states and events
- Fixed audit records being dropped at the default log level, and refused actions and user ids missing from them
- Fixed the switch address appearing in debug tracebacks
- Fixed the release build installing its bill of materials tool without checking hashes

## [2.0.2] - 2026-12-23

Minimum Home Assistant version: 2026.11.0.

### Added

- Added a test that the installed `pytest-homeassistant` and `habluetooth` are the versions the installed Home Assistant uses

### Changed

- Changed the test requirements to `pytest-homeassistant[bluetooth]==2026.12.3`, so the official plugin supplies `habluetooth` and the separate pin is gone
- Changed the test tools to Ruff 0.17.8, mypy 2.5.0 and Pylint 4.2.1
- Changed the README and the coding and implementation instructions to the current test stack
- Changed the version to 2.0.2 in `manifest.json` and `pyproject.toml`

### Removed

- Removed the unused `enable_custom_integrations` wrapper from the Activity card tests; the `hass` fixture of the official plugin enables custom integrations by default

### Fixed

- Fixed the missing integration category in `manifest.json`
- Fixed the tests running against `habluetooth` 9.0.0 while Home Assistant 2026.12 uses 7.2.1

## [2.0.1] - 2026-12-23

Minimum Home Assistant version: 2026.11.0.

### Added

- Added tests that check every text in `strings.json` and the Activity card sentence of every event type for sentence case

### Changed

- Changed the Activity card sentences for clients to start with the word Client instead of the bare MAC address (for example `Client <MAC> connected on port 3`)
- Changed the README and the product requirements to describe the sentence case rule and the new sentences
- Changed the version to 2.0.1 in `manifest.json` and `pyproject.toml`

### Fixed

- Fixed the Activity card sentences starting with a lowercase letter: for example `Answers again` instead of `answers again`; event types and event data are unchanged
- Fixed the Activity card showing a raw code for an event without a sentence of its own (`Something new` instead of `something_new`)
- Fixed the `online_for` attribute of Device online since to read `Less than a minute`; update templates that compare it with the old text
- Fixed the capitalisation of jumbo frame in the error shown when its size is chosen while the feature is off

## [2.0.0] - 2026-12-23

Minimum Home Assistant version: 2026.11.0.

### Added

- Added the Connectivity binary sensor (`binary_sensor.<switch>_connectivity`, device class `connectivity`): `on` while Home Assistant reads data from the switch, `off` after any failed refresh
- Added tests for the Connectivity states, the removal of the old entity and an automation that triggers on Connectivity

### Changed

- **Breaking:** Replaced the Connection sensor (`sensor.<switch>_connection`) with Connectivity; the states `connected` and `disconnected` are now `on` and `off`, so update automations, scripts and dashboards that use the old entity
- Changed the README, the product requirements and the switch interaction instructions to describe Connectivity and to describe this integration on its own
- Changed the version to 2.0.0 in `manifest.json` and `pyproject.toml`

### Removed

- Removed the registry entry of the old Connection sensor when the switch loads

## [1.5.3] - 2026-12-22

Minimum Home Assistant version: 2026.11.0.

### Changed

- Changed the README examples for `reboot_node`: they notify only when the switch is back, and the nightly reboot uses the action instead of the button
- Changed the switch interaction instructions to describe the wait and its fixed check interval
- Changed the version to 1.5.3 in `manifest.json` and `pyproject.toml`

### Fixed

- Fixed `reboot_node` with `wait_for_online` failing after 180 seconds although a longer `timeout` was set; it now waits for a switch that went down until its own timeout
- Fixed the return of the switch being noticed too late during such a wait: it is checked every 10 seconds instead of at growing intervals
- Fixed a login rejected late in a slow boot starting a reauthentication while `reboot_node` still waits

## [1.5.2] - 2026-12-22

Minimum Home Assistant version: 2026.11.0.

### Changed

- Changed client trackers so that clients registered by an earlier load are away after a restart instead of unavailable
- Changed the devices of clients: they are removed when Track all clients is off and can be deleted by hand
- Changed the README, the product requirements and the quality scale to describe the new behaviour
- Changed the version to 1.5.2 in `manifest.json` and `pyproject.toml`

### Fixed

- Fixed events not naming the user or automation that caused them: the bus event, the event entities and the Activity card now carry the context of the call
- Fixed events firing before the entities were updated, so automations read the states from before the change
- Fixed the Availability sensor running out of step with `node_online` and `node_offline` on repeated failures and after a rejected login
- Fixed a port, EEE, loop prevention or jumbo frame change that the switch did not apply being reported as done; it now fails and the real value is shown
- Fixed the wait after a reboot with a long status refresh interval, which could miss the return of the switch
- Fixed a login rejected while the switch boots starting a reauthentication and stopping the refreshes
- Fixed a refused request or cleared counters being taken as proof of a reboot, and `node_reboot_failed` missing when the switch only refused
- Fixed `reboot_node` calls that kept waiting after the entry was unloaded or the login was rejected
- Fixed a new firmware version not showing on the device page until a reload
- Fixed the paging of the MAC address table when rows without a front panel port are dropped
- Fixed the last jumbo frame size seen by a refresh being forgotten when jumbo frame is turned on again
- Fixed the port of a URL being overridden by the Port field in setup, and protected ports above 8 being lost from the options while the switch is not loaded
- Fixed setup failing with an unknown error when the key store is damaged; it now stops with the message about the stored login
- Fixed the session slot on the switch staying in use after a half-finished login and after Home Assistant stops
- Fixed the CI test environment by pinning `habluetooth` to the version Home Assistant 2026.12.0 uses; version 10 breaks the test plugin

### Security

- Added the exception EXC-04 to `SECURITY.md` and the CI scan for CVE-2026-137940 in pillow, which Home Assistant pins without a fixed release; only the test environment uses it

## [1.5.1] - 2026-12-17

### Changed

- Changed the README for the version 1.5.1 badge and the performance and soak suite command
- Changed the version to 1.5.1 in `manifest.json` and `pyproject.toml`

### Fixed

- Fixed the bus event lookup of the switch device to use `async_get_device_by_identifier`, replacing the `async_get_device` call that Home Assistant deprecated
- Fixed refreshes that accepted another switch at the configured address: the refresh now fails with `wrong_device` and every write is refused until the configured switch answers again
- Fixed presence trackers that counted static MAC bindings as present; only learned addresses make a client home
- Fixed tracker unique ids colliding between two switches that see the same client; ids are now `<switch mac>_<client mac>` and existing entries are migrated in place (config entry 1.2), keeping their entity ids
- Fixed port events fired by the refresh that ends an outage being written as unavailable; port event entities now stay available while their port exists
- Fixed a request sent after the client closed raising an untranslated `RuntimeError`; it is now a connection error
- Fixed a reboot that never comes back suppressing the unreachable and offline events forever and refusing every later reboot; past the 180 second window the switch is reported offline and waiting callers get `reboot_not_confirmed`
- Fixed the certificate read creating its SSL context on the event loop
- Fixed port data raising `IndexError` when the port count changes; cached System Config pages are read again for the new count
- Fixed the per-tracker linear port lookup with one index per snapshot and excluded the minute-by-minute `online_for` attribute from the recorder
- Fixed the `SwitchPort.async_fetch` contract text, which promised at most three requests per refresh

### Security

- Fixed two presses of Reboot at the same moment sending the reboot command twice
- Fixed parsers to fail closed on non-integer flags, JSON recursion errors and System Config pages of another port count, and extended the hostile payload corpus to every parser
- Fixed a quadratic scan of the MAC configuration page on repeated `staticinfo_ds={` assignments
- Fixed the body size limit to count bytes and fail closed, so a truncated multi-byte body is never parsed
- Fixed the setup probe to finish within 30 seconds in total (`PROBE_TIMEOUT_SECONDS`)
- Fixed "Track all clients" registering an unlimited number of trackers; at most 512 are registered per switch
- Fixed the capture tools to redact bare 12-digit MAC addresses and to redact the MAC page capture

## [1.5.0] - 2026-12-14

### Added

- Added a Configuration card with `switch` entities for Feature loop prevention and Feature jumbo frame, a `select` entity for Feature jumbo frame MTU (2 to 9, 12 and 15 kB) and a `switch` per port for EEE, all administrator only and audit logged (`switch.py`, new `select.py`, `PLATFORMS`)
- Added the adapter writes `loop_prevention_set.cgi`, `jumboframeSet.cgi` and `eeeSet.cgi`, each reading the page first, skipping a write that changes nothing and confirming the result by reading the page again (`infrastructure/adapter.py`)
- Added the events `loop_prevention_enabled`, `loop_prevention_disabled`, `jumbo_frame_enabled`, `jumbo_frame_disabled` and `jumbo_mtu_changed` on the device event entity and `port_eee_enabled` and `port_eee_disabled` on the port event entities, also fired on the bus and shown in the logbook, including changes made on the switch's own web page
- Added the `feature_conflict` and `jumbo_frame_off` translated errors and the `FeatureConflictError` domain error
- Added tests for the new writes against the emulator, the coordinator, the entities, the events, the logbook and the registry clean-up, and documented the verified endpoints in `docs/instructions/switch.interaction.instructions.md` (section 4.2a)

### Changed

- **Breaking:** Replaced the read-only diagnostics Feature loop prevention, Feature jumbo frame, Port N EEE (`binary_sensor`) and Feature jumbo frame MTU (`sensor`) with the new controls; the old registry entries are removed when the switch loads, so automations must use the new `switch` and `select` entities
- Changed Loop Prevention so that it is refused while spanning tree is on, as the switch's own page refuses it
- Changed the port switches to share the error handling of the new controls through `HiSourceEntity.async_run_command`
- Changed `docs/requirements/product.requirements.instructions.md` (PRQ-ENT-05, 09, 11 and 12) and the README for the Configuration card
- Changed the version to 1.5.0 in `manifest.json` and `pyproject.toml`

## [1.4.2] - 2026-12-14

### Added

- Added `async_entity_id_changed` to the event entities, which opts in to in-place entity_id changes in Home Assistant 2026.12, with a test that renames a port event entity and checks the subscription survives

### Changed

- Changed the test stack to Home Assistant 2026.12.0 (`pytest-homeassistant==2026.12.0`, which also moves pytest to 9.2.0), Pylint 4.1.5 and cyclonedx-bom 9.0.2, in `requirements_test.txt` and the release workflow
- Changed the documented tool versions in `docs/` to match and closed the open items for the test plugin lag and the pytest pin
- Changed the version to 1.4.2 in `manifest.json` and `pyproject.toml`

### Security

- Recorded exception EXC-03 in `SECURITY.md` for the orjson 3.13.0 advisories PYSEC-2026-4403 to 4406, which Home Assistant pins and which have no fixed release, and ignored those four identifiers in the CI `pip-audit` step only

## [1.4.1] - 2026-12-14

### Added

- Added [CLAUDE.md](CLAUDE.md), the shared working rules for AI coding agents on this integration
- Added the topic rules in `.claude/rules/` (coding style, layers, async and event loop, security, testing, quality gates, release and versioning, and documentation), and `docs/rules/claude-rules-source-map.md`, which maps each rule to its source document
- Added `docs/instructions/git-and-pull-request-management.instructions.md`
- Added an Agent instructions section to `README.md` under Contributing

### Changed

- Changed the product requirements and the switch interaction instructions in `docs/`
- Changed the version to 1.4.1 in `manifest.json` and `pyproject.toml`; no runtime code changed

## [1.4.0] - 2026-12-04

### Added

- Added the administrator-only `reboot_node` action (`ha_hisource_managed_switches.reboot_node`) with the fields `device_id` (one or more switches), `wait_for_online` (default off) and `timeout` (30 to 1800 seconds, default 300)
- Added a wait for the reboot verdict to the coordinator, so the action finishes only once the switch is confirmed back and fails with `reboot_wait_timeout` or `reboot_not_confirmed` otherwise
- Added the `unknown_node` error, which rejects the whole `reboot_node` call before any switch reboots when a selected device is not a loaded HiSource switch
- Added the `mdi:restart` icon for the action and the action texts in `strings.json`, `translations/en.json` and `services.yaml`
- Added tests for the action (administrator only, device resolution, several devices, range checks, error mapping and the wait) and for the coordinator wait

### Changed

- Changed every user-visible Restart to Reboot: the button name, the event labels (`Switch rebooted`, `Switch reboot requested`, `Switch reboot not confirmed`), the Activity card sentences and the error message
- Changed the Reset counters button to Purge counters, so that it still sorts before Reboot and the critical action stays last in Controls; entity IDs of existing installations do not change
- Changed `README.md`, the product requirements and the switch interaction instructions for the Reboot name, the `reboot_node` action (PRQ-MNT-05) and the Purge counters name, and corrected the Reboot default to enabled
- Changed the version to 1.4.0 in `manifest.json` and `pyproject.toml`

## [1.3.0] - 2026-12-04

### Added

- Added the static MAC bindings of the MAC configuration page (`security_Maccfg.html`) to the clients: **Network clients** now counts the unique MAC addresses of the MAC configuration and the Dynamic MAC Address Table, so a client in both tables counts once
- Added the **Uplink port** sensor, which shows the port with a link that carries the most learned MAC addresses that are not static bindings
- Added the `uplink_changed` device event (with `previous` and `new` port, and an Activity card sentence) that fires when the uplink port has moved for two refreshes in a row
- Added the `node_reboot_failed` device event, which fires when no sign of a restart is seen within 180 seconds of the Restart command
- Added `domain/clients.py` (client merge and uplink detection), `parse_static_clients`, `UplinkTracker` and `RebootPendingError`
- Added the `once` option of the client request, for actions that must never be repeated
- Added `tools/capture_mac_pages.py` and `tools/live_reboot_check.py`, and the `uplink port` line of `tools/live_readonly_check.py`
- Added `tests/test_static_clients.py`, `tests/test_uplink.py`, the MAC configuration page of the emulator and a redacted `security_Maccfg.html` fixture

### Changed

- Changed Restart to send `reboot.cgi` exactly once, after a read that proves the session; a login page or a dropped connection after the command now counts as the switch taking it
- Changed `node_rebooted` to fire only when the restart is proven by an outage or by traffic counters that start over
- Changed the Restart and Reset counters buttons to stay available during a restart, so the Activity card no longer shows an extra press when they return
- Changed Restart to refuse a second press while a restart is pending
- Changed client join and leave events and presence trackers to use only learned addresses, because a static binding does not show that a device is present
- Changed `docs/instructions/switch.interaction.instructions.md` and `README.md` for the MAC configuration, the uplink and the restart rules
- Bumped version to `1.3.0` in `manifest.json` and `pyproject.toml`

### Fixed

- Fixed the Network clients count, which showed only the learned MAC addresses and missed the static bindings (1 instead of 4 on the production switch)
- Fixed Restart answering `The switch did not accept the command` when the switch had taken it, and sending the restart twice on a login page answer

## [1.2.1] - 2026-12-04

### Changed

- Bumped version to `1.2.1` in `manifest.json`, `pyproject.toml` and the `README.md` badge
- Updated `README.md` documentation
- Updated `s21-5g-discovery.md`, `switch.interaction.instructions.md`, `technical.implementation.instructions.md`, `product.requirements.instructions.md` and `technical.requirements.instructions.md.md` documentation under `docs/`

## [1.2.0] - 2026-12-03

### Added

- Added certificate pinning: with Use SSL on and Verify SSL certificate off, setup and Reconfigure read the SHA-256 fingerprint of the certificate the switch presents (before any password is sent) and the client refuses any other certificate afterwards
- Added the **Pin the switch certificate** option (on by default) to the setup and Reconfigure forms; in Reconfigure it re-pins the current certificate after a switch reset or certificate renewal, and turning it off removes the pin
- Added the `certificate_changed` repair issue, the `certificate_changed` error and exception message, and the `certificate` audit record with outcomes `mismatch` and `pinned`, none of which log fingerprints or addresses
- Added `infrastructure/tls.py` (fingerprint reading), `CertificateMismatchError`, the plain `pinned_fingerprint` entry value and `async_pin_certificate`
- Added `tests/test_pinning.py` (real TLS server, enforcement, flows, issues, diagnostics) and the `HISOURCE_PIN` option of `tools/live_readonly_check.py`

### Changed

- Changed the `certificate_verification_disabled` repair issue so that it is not raised while the certificate is pinned, and named the switch in its title
- Changed the diagnostics download to redact `pinned_fingerprint`
- Bumped the version to `1.2.0` in `manifest.json`, `pyproject.toml` and the `README.md` badge, and documented pinning in `README.md` and `SECURITY.md`

## [1.1.1] - 2026-12-03

### Changed

- Moved the Device section (area) to the top of the options page
- Bumped the version to `1.1.1` in `manifest.json`, `pyproject.toml` and the `README.md` badge

## [1.1.0] - 2026-12-03

### Added

- Added the **Network clients** sensor, which counts the MAC addresses the switch has learned on its ports; it works whether the Clients options are on or off
- Added the collapsible **Clients** section to the options flow (all off by default): Client join and leave events, Track all clients and Consider home (seconds, default 180), stored as `client_events`, `track_all_clients` and `consider_home`
- Added the `client_joined` and `client_left` events on the new Network client activity event entity and on the `ha_hisource_managed_switches_event` bus event, with `client_mac`, `client_name` and `port`, debounced over two refreshes and silent on the first table
- Added the `device_tracker` platform with one presence tracker per client, disabled by default and merged by MAC address with trackers of other integrations
- Added `parse_clients`, the MAC address table scan (`freshdynamicmac.cgi`, `dynamicmacentry.xml`) in the adapter with paging, polling limits and a kept last table on failure, and `ClientTracker` in the domain layer
- Added Activity card sentences for client events and section 4.1b of `docs/instructions/switch.interaction.instructions.md`
- Added tests for the MAC table parser, the adapter scan, client events, the count sensor, trackers, option clean-up, naming and the Restart default, and MAC table support in the switch emulator

### Changed

- Titled the hub as `HiSource <model> <last 4 characters of the serial>` instead of the raw switch name; entries that still carry the old automatic title are renamed once, and a title the user chose is kept
- Named the device after the name set on the switch, else `<model> <suffix>`
- Enabled the Restart button by default, including entities that an earlier version registered as disabled by the integration
- Widened the documented request budget of a refresh to 6 requests to include the MAC table scan
- Extended `tools/live_readonly_check.py` to report the client count
- Updated `README.md` and bumped the version to `1.1.0` in `manifest.json`, `pyproject.toml` and the `README.md` badge

### Fixed

- Waited for background reloads at the end of flow tests so their timers no longer outlive the test

## [1.0.0] - 2026-12-03

### Added

- Added `async_maintain_keys` in `application/credentials.py`: it rotates a key older than 365 days and retires the previous key one day after a rotation once every entry decrypts with the newest key, all under the vault lock so entries that set up together rotate once
- Added the acting Home Assistant user id (`user=`) and failure outcomes to the audit log for port changes, Restart, Reset counters and key rotation, and audit records for refused protected-port changes and for non-administrator attempts
- Added the `HISOURCE_CYCLES` option to `tools/live_readonly_check.py` to repeat login, two reads and logout and prove that no session slot leaks
- Added tests for cancelled port changes, key retention and retirement, concurrent rotation, audit user ids and failures, foreign redirects, a half-finished login, the request budget, reauthentication without a key store and the TLS 1.2 floor of the per-switch session

### Changed

- **Breaking:** Turned Verify SSL certificate on by default for new setups (`DEFAULT_VERIFY_SSL`); switches set up earlier keep the value they stored, and a self-signed certificate now needs the option turned off
- Kept the previous encryption key in the key store for one day after a rotation, so a crash before Home Assistant saves the re-encrypted entries cannot leave stored secrets without their key
- Treated a redirect as a missing login only when it points to the login page; any other redirect is now a connection error instead of a rejected password
- Treated a switch that answers with an unreadable page as online, so it no longer raises `node_offline`
- Skipped the System Config page read in the refresh that renews the identity page, so no refresh exceeds the documented request budget
- Ended reauthentication with the `secret_unavailable` reason when the key store is missing, instead of showing an unknown error again and again
- Updated `README.md` with installation, removal, supported devices, data updates, security, known limitations and troubleshooting, and bumped the version to `1.0.0` in `manifest.json`, `pyproject.toml` and the `README.md` badge
- Updated `PRQ-TLS-02` and `PRQ-ONB-01` in `docs/requirements/product.requirements.instructions.md`, the setup text in `strings.json` and `translations/en.json`, and `quality_scale.yaml` to match the new default and the actual behaviour
- Replaced the default switch address in `tools/live_readonly_check.py` and `tools/capture_readonly.py` with a required environment variable
- Renamed the release workflow step to Publish the release, because the workflow publishes the latest release

### Fixed

- Fixed port switches that hung for every later change after the first caller of a batch was cancelled; the batch is now released and joined callers get a command error instead of a cancellation
- Fixed a session slot that stayed in use on the switch when a login succeeded but the follow-up check failed; the client now logs out whenever it holds a session cookie
- Fixed unhandled setup errors on every switch when one stored secret could not be decrypted during key rotation

## [0.8.0] - 2026-12-03

### Added

- Added an icon test and tests for the enabled Reset counters button and its migration
- Added requirement PRQ-ENT-10 (entity icons) to `docs/requirements/product.requirements.instructions.md`

### Changed

- **Breaking:** Renamed the project from HiSource Smart Switches to HiSource Managed Switches: the domain is now `ha_hisource_managed_switches`, the package folder, bus event (`ha_hisource_managed_switches_event`), repository links and documentation use the new name, so existing installations must remove the old integration and add the switch again
- Enabled the Reset counters button by default; an entity that earlier versions registered as disabled is enabled on setup, one disabled by the user stays disabled; Restart stays disabled by default
- Changed the icons: Availability (`mdi:power-plug-off`, `mdi:power-plug` while online), Connection (`mdi:router-wireless`), Cloud connection (`mdi:web`), IP address (`mdi:ip-network`), Firmware (`mdi:tag-text-outline`) and Device events (`mdi:bell-ring`)
- Updated `README.md`, the requirements and the interaction instructions to the new name and defaults, and bumped the version to `0.8.0` in `manifest.json`, `pyproject.toml` and the `README.md` badge

## [0.7.0] - 2026-12-03

### Added

- Added the `availability` sensor (`online` or `offline`, the physical state of the switch, offline only after three refreshes without any answer) next to the `connection_state` sensor, both on the Sensors card
- Added the `online_since` timestamp sensor (Device online since) to the Diagnostic card with the `online_for` attribute that spells out the elapsed time in years, months, weeks, days, hours and minutes (`domain/uptime.py`)
- Added the device events `node_online`, `node_offline`, `node_reboot_requested`, `node_firmware_updated` and `counters_reset`, and the port events `port_speed_changed`, `port_loop_detected` and `port_loop_cleared`, with Activity card sentences
- Added `tests/test_uptime.py` and tests for the new sensors, events, logbook sentences and the default-enabled entities
- Added requirements PRQ-ENT-07, PRQ-ENT-08 and PRQ-ENT-09 to `docs/requirements/product.requirements.instructions.md`

### Changed

- **Breaking:** Split Connection from Availability: the Connection sensor now reports `connected` or `disconnected` (formerly `online`, `degraded` or `offline`) and has no entity category, so it moved from Diagnostic to Sensors
- **Breaking:** Renamed the device event `device_rebooted` to `node_rebooted`
- Renamed the Reboot button to Restart and listed Reset counters before it, so the critical action is last in Controls
- Enabled the Network MAC address and Feature jumbo frame MTU diagnostics by default; entities that earlier versions registered as disabled are enabled on setup, entities disabled by the user stay disabled
- Moved the `SPEEDS` map to `domain/models.py` so the speed sensors and the speed event share it
- Rewrote the `README.md` API Reference with sensor and event tables, a bus event sample and automation examples, and bumped the version to `0.7.0` in `manifest.json`, `pyproject.toml` and the `README.md` badge

## [0.6.0] - 2026-12-03

### Added

- Added `logbook.py` and the `ha_hisource_smart_switches_event` bus event (`EVENT_BUS_NAME` in `const.py`), fired by `coordinator.py` for every port and device event with the `device_id` and `device_name`, so the Activity card of the device lists link changes, outages, reboots and failed sign-ins as short sentences
- Added `tests/test_logbook.py` (Activity card read through the logbook websocket API) and `tests/test_ordering.py` (card grouping and priority order)
- Added requirements PRQ-ENT-05 and PRQ-ENT-06 to `docs/requirements/product.requirements.instructions.md`

### Changed

- **Breaking:** Renamed entities so the device page, which sorts each card by name, groups them by type in priority order: Connection, Device (firmware, hardware, serial number), Feature (switch wide settings), Network (addresses, DHCP client), then Port N (link, link speed, traffic); the port link, traffic, firmware, address and System Config entities have new names and new entity IDs on a fresh setup, existing entity IDs are kept
- Merged the Configuration card into the Controls card: the Reboot and Reset counters buttons (formerly Clear counters) have no entity category, so they follow the port switches in Controls
- Updated `README.md` for the entity naming rule, the Controls card and the Activity card
- Bumped version to `0.6.0` in `manifest.json`, `pyproject.toml` and the `README.md` badge

## [0.5.1] - 2026-12-02

### Changed

- Updated `const.py` so the setup form starts with Use SSL on and Verify SSL certificate off
- Updated the `user` step texts in `strings.json` and `translations/en.json` for the new defaults and to mention the Name and assign dialog
- Updated the setup flow in `config_flow.py` to create the entry right after validation, so Home Assistant's Name and assign dialog sets the device name and area in one step
- Updated `docs/requirements/product.requirements.instructions.md` (PRQ-ONB-01, PRQ-ONB-04, PRQ-TLS-02) and `README.md`
- Bumped version to `0.5.1` in `manifest.json`, `pyproject.toml` and the `README.md` badge

### Removed

- Removed the area page (`async_step_area`) and its `area` texts from the setup flow; the area stays editable in the Device section of the options

## [0.5.0] - 2026-12-02

### Added

- Added the `slow_interval` option (`OPT_SLOW_INTERVAL` in `const.py`) for the System data refresh of the identity and System Config pages, 5 to 1440 minutes with a default of 10, passed through `__init__.py` and `application/factory.py` to `infrastructure/adapter.py`
- Added a collapsible Refresh section (status refresh in seconds, system data refresh in minutes), a Ports section and a Device section with an area selector to the options page in `config_flow.py`
- Added an optional password to the reconfigure page; an empty password keeps the stored one, and a changed host, port or SSL setting returns the `password_required` error
- Added the `certificate_verification` audit record when a switch is set up or reconfigured with SSL on and verification off
- Added the `password_required` error and the `already_configured`, `unique_id_mismatch`, `reauth_successful` and `reconfigure_successful` abort texts, and the Refresh, Ports and Device section texts, to `strings.json` and `translations/en.json`
- Added `HISOURCE_VERIFY_SSL` support to `tools/live_readonly_check.py`
- Added tests for the one-page setup form, reconfigure password handling, the sectioned options form, area assignment and the slow interval in `tests/test_config_flow.py`, `tests/test_system_config.py` and `tests/test_factory.py`

### Changed

- Updated the setup flow in `config_flow.py` to one connection page with host, port, user name, password, Use SSL and Verify SSL certificate, followed by the area page; the port is an optional number box and the password uses a password field
- Updated the reconfigure page to the same fields as setup and to keep typed values after an error
- Updated `infrastructure/adapter.py` so the identity and System Config pages age by the configured slow interval instead of a fixed 10 minutes
- Updated `docs/requirements/product.requirements.instructions.md` (PRQ-ONB-01, PRQ-LCM-01, PRQ-LCM-03, PRQ-MON-01, PRQ-MON-03) and `quality_scale.yaml` for the new flows and intervals
- Updated `README.md` features and configuration
- Bumped version to `0.5.0` in `manifest.json`, `pyproject.toml` and the `README.md` badge

### Removed

- Removed the separate certificate check step (`tls`) and its texts; Verify SSL certificate is now on the connection page

### Security

- Updated `config_flow.py` so the stored password is never sent to a changed host, port or SSL setting without typing it again

## [0.4.1] - 2026-12-02

### Added

- Added `parse_endpoint` in `domain/validation.py` so the host field accepts `http(s)://host[:port][/path]` URLs; a URL sets SSL and the port in the setup and reconfigure flows in `config_flow.py`
- Added `HISOURCE_URL` support and error details to `tools/live_readonly_check.py`
- Added tests for URL entry, and an HTTPS client test against a self-signed TLS emulator in `tests/test_client.py`

### Fixed

- Fixed `infrastructure/client.py` reporting a wrong password when a reverse proxy answered with an HTTP error such as `502 Bad Gateway`; statuses of 400 and above now raise `CannotConnectError`

## [0.4.0] - 2026-12-01

### Added

- Added netmask, gateway and DNS server to the device identity and the `netmask`, `gateway`, `dns_server` and `mac_address` diagnostic sensors in `sensor.py`
- Added configured port settings (speed, duplex, flow control, trunk group) and the `port_speed_setting`, `port_duplex_setting`, `port_flow_control_setting` and `port_trunk_group` diagnostic sensors
- Added System Config readers in `infrastructure/parser.py` and `infrastructure/adapter.py` for IP settings, Port Isolate (VLAN mode), Loop Prevention, EEE, Jumbo Frame, port speed limit, storm control, port mirror and Cloud Connection
- Added `port_loop_state`, `port_ingress_limit`, `port_egress_limit`, `vlan_mode`, `loop_recovery_time`, `jumbo_mtu` and `mirror_sessions` diagnostic sensors
- Added `port_isolate`, `loop_prevention`, `jumbo_frame`, `port_mirror`, `cloud_connection`, `dhcp_client`, `port_eee` and `port_storm_*` diagnostic binary sensors in `binary_sensor.py`
- Added `SystemSettings`, `LoopPrevention`, `JumboFrame` and `StormRule` models and hexadecimal literal support in the parser
- Added `tools/capture_readonly.py` and `tools/live_readonly_check.py` for read-only captures and live checks of a real switch
- Added redacted real-switch fixtures in `tests/fixtures/real/` and `tests/test_system_config.py`

### Changed

- Updated `infrastructure/adapter.py` to read all System Config pages at setup and then at most one page per refresh, each at most every 10 minutes, without failing a refresh when a page cannot be read
- Updated `sensor.py` device sensors to read from the whole snapshot and `binary_sensor.py` to use entity descriptions
- Updated `diagnostics.py` to include the System Config feature flags without network identifiers
- Updated `strings.json`, `translations/en.json` and `icons.json` with the new entities
- Updated `tests/emulator/switch.py` with the System Config pages
- Updated `docs/requirements/product.requirements.instructions.md` (PRQ-MON-03, PRQ-PERF-07) and `docs/instructions/switch.interaction.instructions.md` with the System Config pages and the `vlan_MTU.html` finding
- Updated `README.md` features and configuration
- Bumped version to `0.4.0` in `manifest.json`, `pyproject.toml` and the `README.md` badge

## [0.3.1] - 2026-12-01

### Changed

- Updated `infrastructure/client.py` to replay the raw session cookie instead of using a cookie jar, to verify logins with a gated `.html` page, to skip a second login after a fresh login, and to read response bodies to the end of the stream
- Updated `infrastructure/parser.py` to accept values wrapped in one-element arrays, nested per-port lists and JavaScript trailing commas
- Updated `application/factory.py` to use a session without a cookie jar
- Updated `tests/emulator/switch.py` so the data pages answer without a session, cookies are sent raw and answers can arrive in chunks
- Updated `tests/test_client.py`, `tests/test_parser.py`, `tests/test_adapter.py` and `tests/test_factory.py` to cover the real-switch behaviour
- Bumped version to `0.3.1` in `manifest.json`, `pyproject.toml` and the `README.md` badge

### Security

- Updated `SECURITY.md` security handling to record that `/portCur.xml` and `/mibState.xml` answer without a login

## [0.3.0] - 2026-12-01

### Added

- Added `domain`, `infrastructure` and `application` layers with the async switch client, fail-closed parsers and encrypted credential vault
- Added `config_flow.py` with setup, SSL, area, reauthentication, reconfiguration and options flows
- Added `coordinator.py` with exponential backoff, port write coalescing and event dispatch
- Added switch, binary sensor, sensor, button and event platforms in `switch.py`, `binary_sensor.py`, `sensor.py`, `button.py` and `event.py`
- Added `services.py` actions `refresh_now` and `rotate_secret_key`
- Added `diagnostics.py` with redacted output and a repair issue for disabled certificate verification
- Added `strings.json`, `translations/en.json`, `icons.json`, `quality_scale.yaml` and `brand/icon.png`
- Added test suite in `tests/` with a switch emulator and hostile payload corpus
- Added `release.yml` workflow for attested release builds

### Changed

- Bumped version to `0.3.0` in `manifest.json` and `pyproject.toml`
- Updated `ci.yml` and `validate.yml` workflows with lint, type, test, coverage, advisory, hassfest and HACS gates
- Updated `hacs.json`, `requirements_test.txt`, `dependabot.yml` and `.gitignore` configuration
- Updated `README.md` documentation

### Security

- Updated `SECURITY.md` security handling with reporting policy, fix timelines and exception register

[Unreleased]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v2.0.3...HEAD
[2.0.3]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v2.0.2...v2.0.3
[2.0.2]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v2.0.1...v2.0.2
[2.0.1]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v2.0.0...v2.0.1
[2.0.0]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v1.5.3...v2.0.0
[1.5.3]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v1.5.2...v1.5.3
[1.5.2]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v1.5.1...v1.5.2
[1.5.1]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v1.5.0...v1.5.1
[1.5.0]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v1.4.2...v1.5.0
[1.4.2]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v1.4.1...v1.4.2
[1.4.1]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v1.4.0...v1.4.1
[1.4.0]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v1.2.1...v1.3.0
[1.2.1]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v1.1.1...v1.2.0
[1.1.1]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v0.8.0...v1.0.0
[0.8.0]: https://github.com/nt-home/ha-hisource-managed-switches/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/nt-home/ha-hisource-smart-switches/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/nt-home/ha-hisource-smart-switches/compare/v0.5.1...v0.6.0
[0.5.1]: https://github.com/nt-home/ha-hisource-smart-switches/compare/v0.5.0...v0.5.1
[0.5.0]: https://github.com/nt-home/ha-hisource-smart-switches/compare/v0.4.1...v0.5.0
[0.4.1]: https://github.com/nt-home/ha-hisource-smart-switches/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/nt-home/ha-hisource-smart-switches/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/nt-home/ha-hisource-smart-switches/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/nt-home/ha-hisource-smart-switches/releases/tag/v0.3.0

# HiSource Managed Switches
![Language](https://img.shields.io/badge/language-Python-blue) ![Version](https://img.shields.io/badge/version-2.0.3-informational) ![License](https://img.shields.io/badge/license-MIT-green) ![Build](https://img.shields.io/github/actions/workflow/status/nt-home/ha-hisource-managed-switches/ci.yml)

Home Assistant custom integration that monitors and controls HiSource S21 managed switches through their local web interface, providing per-port enable switches, link, speed and traffic sensors, Connectivity and Availability sensors, System Information and System Config diagnostics, reboot and counter-reset buttons, a Network clients count with optional client join and leave events and presence trackers, and automation events.

## Table of Contents

- [Features](#features)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Configuration](#configuration)
- [API Reference](#api-reference)
- [Contributing](#contributing)
- [Tests](#tests)
- [License](#license)

## Features

- Switches each port on or off and reports link state, negotiated speed, duplex, flow control and traffic counters.
- Separates the **Connectivity** binary sensor (network state: Connected or Disconnected) from the **Availability** sensor (physical state: Online or Offline); both are on the Sensors card.
- Reports **Device online since** (a timestamp plus the elapsed time in years, months, weeks, days, hours and minutes) in the Diagnostic card.
- Reports System Information: MAC address, serial number, firmware, hardware version, IP address, subnet mask, gateway and DNS server.
- Reports port configuration: configured speed, duplex and flow control, trunk group, loop state, ingress and egress speed limit and storm suppression.
- Reports System Config as read-only diagnostics: Port Isolate (VLAN mode), port mirroring, Cloud Connection, DHCP client and storm suppression. Port Isolate, Cloud Connection and DHCP stay read-only on purpose, because changing them can cut the connection to the switch.
- Controls switch features from the **Configuration** card of the device page (administrator only, audit logged): **Feature loop prevention**, **Feature jumbo frame**, **Feature jumbo frame MTU** (a list of 2 to 9, 12 and 15 kB, changed while jumbo frame is on) and **Port N EEE** for each port. Each change is read back from the switch, and changes made on the switch's own web page fire the same events.
- Provides Purge counters and Reboot buttons (in that order, so the critical action is last in Controls), both enabled by default, plus port and device events for automations.
- Counts the clients on the switch in **Network clients**: the unique MAC addresses of the MAC configuration (static bindings) and of the Dynamic MAC Address Table (learned addresses), so a client that is in both counts once. The count is always on.
- Reports the **Uplink port** (the port that leads to the rest of the network) and fires the `uplink_changed` event when it moves, so an automation can react.
- Offers an optional **Clients** section in the options (all off by default): client join and leave events, presence trackers for every client (disabled by default) and a consider-home time.
- Names the hub `HiSource <model> <last 4 characters of the serial>` (for example `HiSource AN8855 1234`); the device keeps the name set on the switch.
- Lists link changes, outages, reboots, firmware updates and failed sign-ins on the Activity card of the device page as short sentences in sentence case, beside the device name (for example `Port 3 link is down`).
- Names entities by group so the device page lists them in priority order: Availability, Connectivity, Device events (Sensors card); Device, Feature, Network, then Port N (Diagnostic card); ports, Purge counters, then Reboot (Controls card).
- Pins the switch certificate (on by default, used with Use SSL on and Verify SSL certificate off): setup reads the certificate the switch presents, keeps its SHA-256 fingerprint and refuses any other certificate afterwards, before the password is sent. After a switch reset or certificate renewal a repair issue appears; run Reconfigure with **Pin the switch certificate** on to pin the new certificate once you have confirmed the change.
- Stores the host, port, user name and password encrypted, decrypts them only when a connection is built, and ships a CycloneDX software bill of materials and a provenance attestation with every release.
- Sets up a switch on one connection page (host, port, user name, password, Use SSL, Verify SSL certificate, Pin the switch certificate); Home Assistant then asks for the device name and area in one step.
- Reconfigures the connection and sets the refresh intervals, protected ports and area on one options page with collapsible sections.

## Prerequisites

- Python >=3.14
- Home Assistant >=2026.11.0
- pip

## Installation

1. Add the repository to HACS as a custom integration repository and install HiSource Managed Switches, or copy `custom_components/ha_hisource_managed_switches` into the `custom_components` directory of the Home Assistant configuration.
2. Restart Home Assistant.
3. Add the integration under Settings, Devices & services.
4. To remove it, delete the switch under Devices & services and restart Home Assistant. The encryption key store is deleted together with the last switch, and the integration logs out of the switch when it unloads and when Home Assistant stops.

To run the checks, install the development dependencies:

```sh
pip install -r requirements_test.txt
```

## Configuration

The integration is configured through the Home Assistant user interface (config flow). No environment variables are used.

- **Setup** is one page with these fields: Host, Port, User name, Password, Use SSL, Verify SSL certificate and Pin the switch certificate. After the switch is validated, Home Assistant's own Name and assign dialog sets the device name and area.
  - Host accepts a host name, an IP address or a full URL such as `https://switch.example.org`; a URL sets SSL and the port (443 for `https`, 80 for `http`, unless it names one), and the Port and Use SSL fields are then ignored.
  - Port is optional; leave it empty to use 80 (443 with SSL).
  - User name defaults to `admin`. User name and password are at most 16 characters.
  - Use SSL is on by default; switch it off if the switch or proxy listens on plain HTTP. Verify SSL certificate is on by default and is used only with Use SSL; turn it off only for a self-signed certificate, and while it is off without a pin a repair issue stays raised.
  - Pin the switch certificate is on by default and is used only with Use SSL on and Verify SSL certificate off: the certificate the switch presents is read once, before the password is sent, and every later connection must present the same one. Verification replaces the pin.
- **Reconfigure** (Devices & services, the switch, Reconfigure) shows the same fields except the user name. Turn Pin the switch certificate on to pin the certificate the switch presents now, replacing the earlier pin (needed after a switch reset or certificate renewal); turn it off to remove the pin. Leave the password empty to keep the stored one; enter it again when you change the host, port or SSL settings, or when you remove the pin or pin another certificate. The switch must keep the same MAC address.
- **Options** (Configure) is one page with collapsible sections, Device first. Saving reloads the switch.
  - Device, Area: the area of the switch; clear it to remove the switch from its area.
  - Refresh, Status refresh: port configuration, link status and counters, 10 to 600 seconds, default 30 (`scan_interval`).
  - Refresh, System data refresh: identity, firmware and the System Config pages, 5 to 1440 minutes, default 10 (`slow_interval`). One page is read per status refresh, so a long cycle can be longer than this value.
  - Ports, Protected ports: ports that can never be disabled (`protected_ports`).
  - Clients (collapsed by default): *Client join and leave events* fires `client_joined` and `client_left` (`client_events`, off by default); *Track all clients* creates a presence tracker for every client, disabled by default (`track_all_clients`, off by default); *Consider home* is how long a client stays home after it leaves the MAC table, 0 to 3600 seconds, default 180 (`consider_home`). The Network clients sensor does not depend on these options.
- The switch web interface serves HTTP only. To use HTTPS, put a TLS-terminating reverse proxy in front of it. The switch drops a `POST` whose header names are lower case (`content-length`), so HAProxy needs `h1-case-adjust` mappings for the common headers (global) and `option h1-case-adjust-bogus-server` (backend); otherwise login fails with a connection error (`HTTP 502`).
- Most System Config values are read-only diagnostics. The exceptions are loop prevention, jumbo frame (on or off, and its MTU) and EEE per port, which are controls in the Configuration card. Loop prevention cannot be turned on while spanning tree is on (the switch refuses it, so Home Assistant reports an error instead of sending the change). Turning jumbo frame on again restores the last size the switch showed, or 9 kB if it never showed one; the MTU list only changes the size while jumbo frame is on. These controls replace the read-only entities of the same names (`binary_sensor` loop prevention, jumbo frame and port EEE, and the jumbo frame MTU `sensor`); the old entries are removed when the switch loads, so update automations that used them to the new `switch` and `select` entities.
- Entity names start with a group word, because the device page sorts each card by name: Availability and Connectivity (state), Device (firmware, hardware, serial number, online since), Feature (switch wide settings such as jumbo frame, loop prevention, port mirroring, VLAN mode), Network (addresses, DHCP client) and Port N. Existing entities keep their entity IDs; only the displayed names change.
- Controls list the port switches, then Purge counters, then Reboot (its entity ID is `button.<switch>_reboot` for new installations; an existing installation keeps the entity ID it already has). Both buttons have no entity category, so they stay in Controls; the Configuration card holds the switchable features. Both buttons are enabled by default (an entity that an earlier version registered as disabled by the integration is enabled when the switch loads; one you disabled yourself stays disabled).
- The Availability icon is a power plug, crossed out while the switch is offline.
- This integration was renamed from HiSource Smart Switches to HiSource Managed Switches: the domain is now `ha_hisource_managed_switches`, so remove the old integration and add the switch again after updating.
- Every port and device event is also fired on the bus as `ha_hisource_managed_switches_event`; the logbook lists it on the device's Activity card. Home Assistant also lists entity state changes there, so a reload or restart shows entities as Unavailable. An entry caused by a user or an automation names it; a change found by a refresh has no cause.
- The Network MAC address diagnostic is enabled by default; an entity that an earlier version registered as disabled is enabled when the switch loads, and one you disabled yourself stays disabled. Network addresses (subnet mask, gateway, DNS server), per-port configuration, speed limit and storm entities are disabled by default; enable them in the entity settings.
- Configuration files: `custom_components/ha_hisource_managed_switches/manifest.json`, `hacs.json`, `pyproject.toml`.
- **Supported devices.** Verified on the HiSource S21-5G (five copper ports, firmware `V2.0.1_20250416`, SoC AN8855) and on the same model behind a TLS-terminating reverse proxy. Other HiSource models with the same web interface may work but are not verified.
- **Data updates.** The integration polls the switch locally. Each status refresh reads three pages in sequence (port configuration, link status, counters) and then scans the MAC address table (one start and normally one read); a table that cannot be read keeps the last one; identity and one System Config page are added on the slower cycle. After failed refreshes the interval backs off from 10 seconds up to 5 minutes, with jitter.
- **Security.** Host, port, user name and password are stored encrypted (Fernet) with a key kept in a separate private store. The key rotates after 365 days or on demand with the administrator-only action `ha_hisource_managed_switches.rotate_secret_key`; earlier keys are kept for at least one day after a rotation, then removed. If one stored login cannot be read, the rotation changes nothing. Port switches and buttons need an administrator when a user triggers them. Port changes, Reboot, Purge counters, key rotation, manual refreshes, refused changes and actions, and failed sign-ins and reconfigurations are written to the log at the default log level as `audit` lines with the user id when there is one, and never with a password, address or MAC address. Diagnostics redact host, port, user name, password, MAC address and serial number.
- **Known limitations.**
  - The switch serves HTTP only, so the login and the session cookie cross the network unencrypted unless a TLS proxy is in front. Place the switch on an isolated management network.
  - The switch allows only a few open sessions. The integration holds one and logs out on unload and when Home Assistant stops; close other browser sessions if setup reports no free session.
  - Reboot sends one command and then checks that the switch really rebooted: an outage, or traffic counters that start over, counts as proof (verified on hardware, where the switch answers again within seconds). It checks again within seconds, whatever the status refresh interval. A refusal, such as the session limit, is no proof, and a login that is rejected while the switch boots is tried again. With no proof after 180 seconds the `node_reboot_failed` event fires; a switch that is still silent then is reported as unreachable and offline, and a new reboot is accepted. A `reboot_node` call with `wait_for_online` keeps waiting for a switch that went down until its own `timeout`. A second press while a reboot is pending is refused. The Reboot and Purge counters buttons stay available during a reboot.
  - The uplink port is inferred, because the switch has no uplink setting: it is the port with a link that carries the most learned MAC addresses that are not static bindings. A tie or an empty table keeps the last known port (unknown at first), and a change must hold for two refreshes.
  - The Cloud Connection page is read only and never changed.
  - Clients are the static bindings plus the MAC addresses the switch has learned, so they include other network devices (routers, access points, other switches) and carry no names or IP addresses; the events and trackers use the MAC address. Trackers follow only learned addresses (a static binding alone never makes a client home), and at most 512 trackers are registered per switch. A switch keeps an address for about five minutes after the device goes quiet, so a disconnect shows up with that delay, on top of the two refreshes a change must hold before an event fires. The first table after a start fires no events.
  - If another switch answers at the configured address, refreshes fail with "A different switch answers at the configured address" and every change is refused until the configured switch is back. Each new login checks the MAC address before anything else is sent.
  - A change that the switch accepts but does not apply is reported as a failed command, and the entity shows the value the switch still has.
  - The MAC address table is read in at most 12 answers of 16 rows, so with more than 192 rows the Network clients count, the client events, the trackers and the uplink port keep their last values.
  - Turning Client join and leave events or Track all clients off removes the client event entity, or the trackers and their devices, when the switch reloads (saving the options reloads it). A client device can also be deleted by hand on its device page. A tracked client that is away after a restart is shown as Away, not as Unavailable.
- **Troubleshooting.** The setup and repair messages name the cause:
  - Cannot connect: check host, port, SSL and that the switch answers in a browser. An `HTTP 502` from a proxy means the proxy cannot reach the switch or is missing the header mappings above.
  - Invalid authentication: re-enter the password when Home Assistant asks, or check the user name; both are at most 16 characters.
  - No free session: close other sessions on the switch and reload the integration.
  - Certificate changed (repair issue): the switch presented another certificate than the pinned one and Home Assistant sent no password. This is expected after a certificate renewal; if you changed nothing, someone may be impersonating the switch. Run Reconfigure with Pin the switch certificate on, and enter the password, once you have confirmed the change.
  - Certificate error: install a valid certificate, or turn off Verify SSL certificate for a self-signed one (a repair issue then stays raised).
  - Different switch at the address: the MAC address no longer matches; reconfigure the entry with the right address.
  - Stored login cannot be read: the key store is missing or damaged; remove the switch and add it again.

## API Reference

The integration publishes events for automations in three ways: event entities (`event.<switch>_device_events` and `event.<switch>_port_<N>_events`), the bus event `ha_hisource_managed_switches_event`, and the Activity card of the device. It also registers the administrator-only actions `ha_hisource_managed_switches.reboot_node`, `ha_hisource_managed_switches.refresh_now` and `ha_hisource_managed_switches.rotate_secret_key`.

**Reboot node action or Reboot button.** Both send the same single command, are administrator only, are audit logged, fire the same `node_reboot_requested` event and refuse a second reboot while one is pending. The action (shown as `HiSource Managed Switches: Reboot node`) takes several switches at once and can wait; the button returns as soon as the switch accepts the command.

| Field             | Required | Default | Description                                                                                                                          |
| ----------------- | -------- | ------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| `device_id`       | yes      |         | One or more HiSource switches, chosen with the device selector                                                                       |
| `wait_for_online` | no       | off     | Finish only once every selected switch is confirmed back (an outage or counters that start over); fails after 180 seconds if no sign of a reboot is seen |
| `timeout`         | no       | 300     | Seconds to wait, 30 to 1800; used only with `wait_for_online`; the call fails with `reboot_wait_timeout` when a switch is not back in time. A switch that went down is checked every 10 seconds for the whole time |

A device that is not a loaded HiSource switch rejects the whole call (`unknown_node`) before any switch reboots.

**Sensors.** Both sensors stay available so an outage remains visible.

| Sensor                    | States                                      | Meaning                                                                                                                                                                                                                                |
| ------------------------- | ------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `binary_sensor.<switch>_connectivity` | `on` (Connected), `off` (Disconnected) | Network state: `on` while Home Assistant reads data from the switch, `off` after any failed refresh. Device class `connectivity`. |
| `sensor.<switch>_availability` | `online`, `offline`                    | Physical state: `offline` only after three refreshes in a row in which the switch gave no answer. A switch that answers with a refusal (rejected login, session limit, certificate error) is disconnected but still online.            |
| `sensor.<switch>_network_clients` | number | Clients on the switch: the unique MAC addresses of the MAC configuration and the learned table (the switch's own address is left out). Unknown until both tables have been read. Works with the Clients options on or off. |
| `sensor.<switch>_uplink_port` | port number | The port that leads to the rest of the network, inferred from the learned MAC addresses. Unknown until it can be told apart; keeps the last known port. |
| `sensor.<switch>_device_online_since` | timestamp (Diagnostic)          | When Home Assistant first saw the switch online after setup, a reboot or an offline outage. The attribute `online_for` spells out the time, for example `1 year, 2 months, 1 week, 3 days, 4 hours, 5 minutes`. Zero parts are left out. |

The switch reports no uptime of its own, so Device online since counts from the moment Home Assistant first saw it online. A year counts as 365 days and a month as 30 days. Home Assistant also shows the timestamp as a relative time.

**Device events.** Fired on the device event entity with `port` 0.

| Event type              | When                                                                                  | Extra fields                              | Activity card                          |
| ----------------------- | ------------------------------------------------------------------------------------- | ----------------------------------------- | -------------------------------------- |
| `device_unreachable`    | Three failed refreshes in a row (Connectivity is `off`)                | none                                      | `Stopped answering`             |
| `device_recovered`      | A refresh succeeds after one or more failed refreshes                        | none                                      | `Answers again`                 |
| `node_offline`          | The Availability sensor becomes `offline` (not fired while a reboot is under way)    | none                                      | `Went offline`                  |
| `node_online`           | The Availability sensor returns to `online` after `node_offline`                      | none                                      | `Came back online`              |
| `node_reboot_requested` | The Reboot button or the `reboot_node` action is used                                | none                                      | `Reboot requested`             |
| `node_rebooted`         | The switch answers again after a reboot from Home Assistant and showed proof of it (an outage or counters that started over) | none                                      | `Rebooted`                     |
| `node_reboot_failed`    | No proof of a reboot within 180 seconds of the command                                | none                                      | `Did not reboot (no sign of a reboot was seen)` |
| `uplink_changed`        | The uplink port moved to another port and stayed there for two refreshes              | `previous` (old port), `new` (port)       | `Uplink port changed from port <previous> to port <new>` |
| `node_firmware_updated` | The firmware version changes between two refreshes                                    | `previous` (old version), `new` (version) | `Updated to firmware <version>` |
| `counters_reset`        | The Purge counters button succeeds                                                    | none                                      | `Counters were reset`           |
| `authentication_failed` | The switch rejects the stored login                                                   | none                                      | `Sign-in failed`                |
| `loop_prevention_enabled` | Loop prevention is turned on (from Home Assistant or on the switch)               | `previous` `disabled`, `new` `enabled`    | `Loop prevention was enabled`   |
| `loop_prevention_disabled` | Loop prevention is turned off                                                    | `previous` `enabled`, `new` `disabled`    | `Loop prevention was disabled`  |
| `jumbo_frame_enabled`   | Jumbo frame is turned on                                                              | `previous` `disabled`, `new` `enabled`    | `Jumbo frame was enabled`       |
| `jumbo_frame_disabled`  | Jumbo frame is turned off                                                             | `previous` `enabled`, `new` `disabled`    | `Jumbo frame was disabled`      |
| `jumbo_mtu_changed`     | The jumbo frame size changes while the feature stays on                               | `previous` and `new` size in kB           | `Jumbo frame MTU changed from 9 kB to 15 kB` |

**Port events.** Fired on the port event entity, with the port number in `port`. No event fires on the first refresh after setup.

| Event type           | When                                                  | Extra fields                                  | Activity card                                    |
| -------------------- | ----------------------------------------------------- | --------------------------------------------- | ------------------------------------------------ |
| `link_up`            | The link of a port comes up                           | `previous` `down`, `new` `up`                 | `Port 3 link is up`                       |
| `link_down`          | The link of a port goes down                          | `previous` `up`, `new` `down`                 | `Port 3 link is down`                     |
| `port_enabled`       | A port is enabled                                     | `previous` `disabled`, `new` `enabled`        | `Port 3 was enabled`                      |
| `port_disabled`      | A port is disabled                                    | `previous` `enabled`, `new` `disabled`        | `Port 3 was disabled`                     |
| `port_speed_changed` | The negotiated speed changes while the link stays up  | `previous` and `new` speed (for example `1000m`) | `Port 3 link speed changed to 100m`    |
| `port_loop_detected` | Loop Prevention reports a loop on a port              | `previous` `ok`, `new` `loop`                 | `Port 3 detected a network loop`          |
| `port_loop_cleared`  | The loop on a port is gone                            | `previous` `loop`, `new` `ok`                 | `Port 3 network loop cleared`             |
| `port_eee_enabled`   | EEE is turned on for a port (from Home Assistant or on the switch) | `previous` `disabled`, `new` `enabled` | `Port 3 EEE was enabled`              |
| `port_eee_disabled`  | EEE is turned off for a port                          | `previous` `enabled`, `new` `disabled`        | `Port 3 EEE was disabled`                 |

**Client events.** Fired on `event.<switch>_network_client_activity`, which exists only while *Client join and leave events* is on. The event data carries `client_mac`, `client_name` (the MAC address, because the switch knows no names) and `port` (the port the client sits on). A change must hold for two refreshes before it fires, and the first table after a start fires nothing. A client that moves to another port leaves the old port and joins the new one.

| Event type      | When                                           | Activity card                               |
| --------------- | ---------------------------------------------- | ------------------------------------------- |
| `client_joined` | A MAC address appears in the table of a port   | `Client <MAC> connected on port 3`          |
| `client_left`   | A MAC address leaves the table of its port     | `Client <MAC> disconnected from port 3`     |

Every event carries `port`, `previous`, `new` and `timestamp` (UTC ISO 8601). Events carry no host, password or switch MAC address (client events carry the MAC address of the client). An event is detected between two refreshes, so its delay is at most one status refresh interval, and a change shorter than the interval is not seen. Port loop events need the slower System Config read, so they can arrive a few minutes late.

Events fire after the entities show the change, so the conditions and templates of an automation read the new states. An event caused by a switch, button, select or action call carries the context of that call, so Activity and automation traces show who or what caused it.

**Bus event.** `ha_hisource_managed_switches_event` has the fields `type`, `port`, `previous`, `new`, `timestamp`, `device_id` and `device_name`, plus `client_mac` and `client_name` for client events:

```yaml
event_type: ha_hisource_managed_switches_event
data:
  type: node_offline
  port: 0
  previous: ""
  new: node_offline
  timestamp: "2026-12-03T08:15:42.123456+00:00"
  device_id: 3f1c9d7e5a2b4c8e9d0a1b2c3d4e5f60
  device_name: Dining switch
```

Example: notify when the switch goes offline or comes back, using the event entity:

```yaml
automation:
  - alias: HiSource switch offline
    triggers:
      - trigger: state
        entity_id: event.dining_switch_device_events
    conditions:
      - condition: template
        value_template: "{{ trigger.to_state.attributes.event_type == 'node_offline' }}"
    actions:
      - action: notify.notify
        data:
          message: "The dining switch went offline"
```

Example: trigger on the bus event for a port that comes up, and read the port number:

```yaml
automation:
  - alias: Port link up
    triggers:
      - trigger: event
        event_type: ha_hisource_managed_switches_event
        event_data:
          type: link_up
    actions:
      - action: persistent_notification.create
        data:
          message: "Port {{ trigger.event.data.port }} of {{ trigger.event.data.device_name }} is up"
```

Example: trigger on the state of the Availability sensor for 5 minutes, with the Connectivity sensor as a condition:

```yaml
automation:
  - alias: Switch silent for 5 minutes
    triggers:
      - trigger: state
        entity_id: sensor.dining_switch_availability
        to: offline
        for: "00:05:00"
    conditions:
      - condition: state
        entity_id: binary_sensor.dining_switch_connectivity
        state: "off"
    actions:
      - action: notify.notify
        data:
          message: "The dining switch has been offline for 5 minutes"
```

Example: reboot a switch with the action, wait for it to return and then notify:

```yaml
actions:
  - action: ha_hisource_managed_switches.reboot_node
    data:
      device_id:
        - 0123456789abcdef0123456789abcdef
      wait_for_online: true
      timeout: 600
  - action: notify.notify
    data:
      message: "The dining switch is back"
```

A failed wait stops the automation, so the notification is sent only when the switch is back. In the automation editor choose the action `HiSource Managed Switches: Reboot node`; the Reboot button of the device has no such settings.

Example: reboot a switch every night, notify when it is back, and notify when the uplink moves:

```yaml
automation:
  - alias: Nightly reboot
    triggers:
      - trigger: time
        at: "03:30:00"
    actions:
      - action: ha_hisource_managed_switches.reboot_node
        data:
          device_id:
            - 0123456789abcdef0123456789abcdef
          wait_for_online: true
          timeout: 600
      - action: notify.notify
        data:
          message: "The dining switch rebooted"
  - alias: Uplink moved
    triggers:
      - trigger: state
        entity_id: event.dining_switch_device_events
    conditions:
      - condition: template
        value_template: "{{ trigger.to_state.attributes.event_type == 'uplink_changed' }}"
    actions:
      - action: notify.notify
        data:
          message: >-
            The dining switch uplink moved from port
            {{ trigger.to_state.attributes.previous }} to port
            {{ trigger.to_state.attributes.new }}
```

**Upgrading to 2.0.3.** Nothing to migrate. Three things look different:

- Quotes, backticks, square and angle brackets in text that comes from the switch are shown as look-alike characters.
- Reconfigure asks for the password when you remove the pin or pin another certificate.
- `audit` lines now appear in the log at Home Assistant's default level. To hide them, set `custom_components.ha_hisource_managed_switches.audit` to `warning` under `logger`.

**Upgrading to 2.0.0.** The Connection sensor is now the Connectivity binary sensor. The old entity is removed when the switch loads, together with its name, area and icon settings; its recorded history stays under the old entity ID. Update automations, scripts and dashboards that use it:

| Before                         | After                                   |
| ------------------------------ | --------------------------------------- |
| `sensor.<switch>_connection`   | `binary_sensor.<switch>_connectivity`   |
| `connected`                    | `on`                                    |
| `disconnected`                 | `off`                                   |

**Upgrading to 1.5.3.** `reboot_node` with `wait_for_online` now waits up to the `timeout` you set for a switch that went down; it used to fail after 180 seconds. Nothing else changes.

**Upgrading to 1.5.2.** No entity, event or option is renamed. A change that the switch does not apply now fails instead of being reported as done, so an automation that must go on after such a failure needs `continue_on_error`. Devices of clients that no tracker uses are removed while Track all clients is off.

**Upgrading to 1.3.0.** Network clients now also counts the static MAC bindings, so the number can rise. A new Uplink port sensor and the `uplink_changed` and `node_reboot_failed` device events are added. `node_rebooted` now fires only when a reboot is proven. Reboot now sends the command once, so a failed-command message after pressing it no longer hides a reboot that happened.

**Upgrading to 1.4.0.** The Restart button is named Reboot again, and the Reset counters button is named Purge counters so that Reboot stays last in Controls. Entity IDs of existing installations do not change; automations that use the old entity IDs keep working. The new action `ha_hisource_managed_switches.reboot_node` is added.

**Upgrading from 0.6.x.** The device event `device_rebooted` is now `node_rebooted`, the Connection sensor states `online`, `degraded` and `offline` are now `connected` and `disconnected`, and the Reboot button was briefly named Restart in 1.1.x to 1.3.0 (it is Reboot again); update automations that use the old names.

**Upgrading to 1.2.0.** Existing switches keep working; switches with Use SSL on and Verify SSL certificate off have no pin yet and keep the repair issue until you run Reconfigure with Pin the switch certificate on.

**Upgrading to 1.0.0.** Verify SSL certificate is now on by default for new setups; existing switches keep the value they were set up with. Audit lines now include the user id and failures, and a failed login no longer keeps a session slot on the switch.

## Contributing

Contributions are welcome. Fork the [repository](https://github.com/nt-home/ha-hisource-managed-switches), create a branch, make your changes, and open a pull request. Run `pytest` to verify your changes before submitting.

### Agent instructions

The repository carries instructions for AI coding agents. [CLAUDE.md](CLAUDE.md) holds the shared working rules, and `.claude/rules/` holds the topic rules (coding style, layers, security, testing, quality gates, release and versioning) that apply to every change. The product documents in `docs/` define the behaviour; read the relevant one before changing code. Contributors who use an agent should follow the same rules.

## Tests

```sh
pytest
```

The suite covers unit, integration and security tests with `pytest` and Home Assistant's official test plugin, `pytest-homeassistant` 2026.12.3, against a simulated switch, including the hostile switch pages in `tests/fixtures/payloads/`. The plugin is released with every Home Assistant version and installs that version; its `bluetooth` extra supplies the matching `habluetooth`. To test against another Home Assistant release, change only the `pytest-homeassistant` version in `requirements_test.txt`.

Run the performance and soak checks separately:

```sh
pytest -m "perf or soak" --no-cov
```

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for details.

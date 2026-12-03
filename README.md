# HiSource Smart Switches
![Language](https://img.shields.io/badge/language-Python-blue) ![Version](https://img.shields.io/badge/version-0.6.0-informational) ![License](https://img.shields.io/badge/license-MIT-green) ![Build](https://img.shields.io/github/actions/workflow/status/nt-home/ha-hisource-smart-switches/ci.yml)

Home Assistant custom integration that monitors and controls HiSource S21 managed switches through their local web interface, providing per-port enable switches, link, speed and traffic sensors, System Information and System Config diagnostics, reboot and counter-reset buttons, and automation events.

## Table of Contents

- [Features](#features)
- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Configuration](#configuration)
- [Contributing](#contributing)
- [Tests](#tests)
- [License](#license)

## Features

- Switches each port on or off and reports link state, negotiated speed, duplex, flow control and traffic counters.
- Reports System Information: MAC address, serial number, firmware, hardware version, IP address, subnet mask, gateway and DNS server.
- Reports port configuration: configured speed, duplex and flow control, trunk group, loop state, ingress and egress speed limit, storm suppression and EEE.
- Reports System Config: Port Isolate (VLAN mode), Loop Prevention, Jumbo Frame, port mirroring, Cloud Connection and DHCP client.
- Provides reboot and reset-counter buttons, which share the Controls card with the port switches, and port and device events for automations.
- Lists link changes, outages, reboots and failed sign-ins on the Activity card of the device page as short sentences (for example `Lab switch port 3 link is down`).
- Names entities by group so the device page lists them in priority order: Connection, Device, Feature, Network, then Port N (link, traffic, settings); controls list ports first, then Reboot and Reset counters.
- Sets up a switch on one connection page (host, port, user name, password, Use SSL, Verify SSL certificate); Home Assistant then asks for the device name and area in one step.
- Reconfigures the connection and sets the refresh intervals, protected ports and area on one options page with collapsible sections.

## Prerequisites

- Python >=3.14
- Home Assistant >=2026.11.0
- pip

## Installation

1. Copy `custom_components/ha_hisource_smart_switches` into the `custom_components` directory of the Home Assistant configuration, or add the repository to HACS as a custom integration repository.
2. Restart Home Assistant.
3. Install the development dependencies to run the checks:

```sh
pip install -r requirements_test.txt
```

## Configuration

The integration is configured through the Home Assistant user interface (config flow). No environment variables are used.

- **Setup** is one page with these fields: Host, Port, User name, Password, Use SSL and Verify SSL certificate. After the switch is validated, Home Assistant's own Name and assign dialog sets the device name and area.
  - Host accepts a host name, an IP address or a full URL such as `https://switch.example.org`; a URL sets SSL and the port (443 for `https`, 80 for `http`).
  - Port is optional; leave it empty to use 80 (443 with SSL).
  - User name defaults to `admin`. User name and password are at most 16 characters.
  - Use SSL is on by default; switch it off if the switch or proxy listens on plain HTTP. Verify SSL certificate is off by default so a self-signed certificate works and is used only with Use SSL; while it is off a repair issue stays raised.
- **Reconfigure** (Devices & services, the switch, Reconfigure) shows the same fields except the user name. Leave the password empty to keep the stored one; enter it again when you change the host, port or SSL setting. The switch must keep the same MAC address.
- **Options** (Configure) is one page with collapsible sections. Saving reloads the switch.
  - Refresh, Status refresh: port configuration, link status and counters, 10 to 600 seconds, default 30 (`scan_interval`).
  - Refresh, System data refresh: identity, firmware and the System Config pages, 5 to 1440 minutes, default 10 (`slow_interval`). One page is read per status refresh, so a long cycle can be longer than this value.
  - Ports, Protected ports: ports that can never be disabled (`protected_ports`).
  - Device, Area: the area of the switch; clear it to remove the switch from its area.
- The switch web interface serves HTTP only. To use HTTPS, put a TLS-terminating reverse proxy in front of it. The switch drops a `POST` whose header names are lower case (`content-length`), so HAProxy needs `h1-case-adjust` mappings for the common headers (global) and `option h1-case-adjust-bogus-server` (backend); otherwise login fails with a connection error (`HTTP 502`).
- All System Config reads are read-only.
- Entity names start with a group word, because the device page sorts each card by name: Device (firmware, hardware, serial number), Feature (switch wide settings such as jumbo frame, loop prevention, port mirroring, VLAN mode), Network (addresses, DHCP client) and Port N. The same rule is used by the ha-linksys-velop integration. Existing entities keep their entity IDs; only the displayed names change.
- The Reboot and Reset counters buttons have no entity category, so the device page shows them in Controls and has no Configuration card. They are disabled by default; enable them in the entity settings.
- Every port and device event is also fired on the bus as `ha_hisource_smart_switches_event` (fields `type`, `port`, `previous`, `new`, `timestamp`, `device_id`, `device_name`); the logbook lists it on the device's Activity card. Home Assistant also lists entity state changes there, so a reload or restart shows entities as Unavailable.
- Configuration entities are diagnostic. The MAC address, network addresses, per-port configuration, speed limit and storm entities are disabled by default; enable them in the entity settings.
- Configuration files: `custom_components/ha_hisource_smart_switches/manifest.json`, `hacs.json`, `pyproject.toml`.

## Contributing

Contributions are welcome. Fork the [repository](https://github.com/nt-home/ha-hisource-smart-switches), create a branch, make your changes, and open a pull request. Run `pytest` to verify your changes before submitting.

## Tests

```sh
pytest
```

The suite covers unit, integration and security tests with `pytest` and `pytest-homeassistant-custom-component` against a simulated switch.

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for details.

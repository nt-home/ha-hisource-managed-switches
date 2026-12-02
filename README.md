# HiSource Smart Switches
![Language](https://img.shields.io/badge/language-Python-blue) ![Version](https://img.shields.io/badge/version-0.4.1-informational) ![License](https://img.shields.io/badge/license-MIT-green) ![Build](https://img.shields.io/github/actions/workflow/status/nt-home/ha-hisource-smart-switches/ci.yml)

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
- Provides reboot and clear-counter buttons and port and device events for automations.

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

- Setup asks for the host, port, user name, password, and whether to use SSL. The host field accepts a host name, an IP address or a full URL such as `https://switch.example.org`; a URL sets SSL and the port (443 for `https`, 80 for `http`).
- The switch web interface serves HTTP only. To use HTTPS, put a TLS-terminating reverse proxy in front of it. The switch drops a `POST` whose header names are lower case (`content-length`), so HAProxy needs `h1-case-adjust` mappings for the common headers (global) and `option h1-case-adjust-bogus-server` (backend); otherwise login fails with a connection error (`HTTP 502`).
- Options: refresh interval (`scan_interval`, 10 to 600 seconds, default 30) and `protected_ports`.
- System Config pages are read once at setup, then one page per refresh, each at most every 10 minutes. All reads are read-only.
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

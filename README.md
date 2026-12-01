# HiSource Smart Switches
![Language](https://img.shields.io/badge/language-Python-blue) ![Version](https://img.shields.io/badge/version-0.3.1-informational) ![License](https://img.shields.io/badge/license-MIT-green) ![Build](https://img.shields.io/github/actions/workflow/status/nt-home/ha-hisource-smart-switches/ci.yml)

Home Assistant custom integration that monitors and controls HiSource S21 managed switches through their local web interface, providing per-port enable switches, link, speed and traffic sensors, reboot and counter-reset buttons, and automation events.

## Table of Contents

- [Prerequisites](#prerequisites)
- [Installation](#installation)
- [Configuration](#configuration)
- [Contributing](#contributing)
- [License](#license)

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

- Setup asks for the host, port, user name, password, and whether to use SSL.
- Options: refresh interval (`scan_interval`, 10 to 600 seconds, default 30) and `protected_ports`.
- Configuration files: `custom_components/ha_hisource_smart_switches/manifest.json`, `hacs.json`, `pyproject.toml`.

## Contributing

Contributions are welcome. Fork the [repository](https://github.com/nt-home/ha-hisource-smart-switches), create a branch, make your changes, and open a pull request.

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for details.

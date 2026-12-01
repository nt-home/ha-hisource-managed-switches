# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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

[Unreleased]: https://github.com/nt-home/ha-hisource-smart-switches/compare/v0.3.1...HEAD
[0.3.1]: https://github.com/nt-home/ha-hisource-smart-switches/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/nt-home/ha-hisource-smart-switches/releases/tag/v0.3.0

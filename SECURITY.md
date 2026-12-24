# Security policy

## Reporting a vulnerability

Report vulnerabilities privately through the repository's **Security > Report a
vulnerability** form (GitHub private vulnerability reporting). Do not open a public
issue. Reports are triaged within 2 working days.

## Fix timelines

| Severity | Fix target |
| -------- | ---------- |
| Critical | 7 days     |
| High     | 30 days    |
| Medium   | 90 days    |

Every fix ships with a regression test and is described in the release notes.

## Supported versions

Only the latest release receives security fixes.

## Known device limitations

The HiSource S21-5G serves its web interface over plain HTTP, sends the login in a
form body, changes state through unauthenticated `GET` requests and uses a
script-readable session cookie. The data pages `/portCur.xml` (link state) and
`/mibState.xml` (traffic counters) answer without any login on the reference unit
(checked 2026-12-01), so only the `.html` pages prove a session. Place the switch on an isolated management network.
The integration encrypts stored connection details, but the key store lives on the same
host, so the vault protects data at rest (backups, exports) and not against an attacker
who controls the Home Assistant host.

## How the integration protects the connection

- Every new session is checked against the MAC address of the configured switch. If
  another switch answers, no command is sent to it. The login itself comes first, so on
  plain HTTP a device that takes over the address can still read the password.
- Reconfigure asks for the password again when the address or SSL setting changes, when
  certificate verification is turned off, and when a pin is removed or replaced.
- Commands are sent once. A dropped connection never repeats a reboot or a change.
- Names and other text from the switch are cleaned of control characters and markup.
- Audit lines are written at Home Assistant's default log level and name the user,
  including calls that were refused. They never hold a password, address or MAC address.
- A key rotation changes nothing if any stored login is unreadable. Older keys stay for
  at least one day and are removed once every entry opens with the newest key.

## Exceptions

| Identifier | Control                 | Reason                                                                   | Compensating control                                                                                             | Owner    | Expiry date |
| ---------- | ----------------------- | ------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------- | -------- | ----------- |
| EXC-01     | SR-009 memory wiping    | Python cannot reliably wipe secrets from memory                          | Decrypt once at setup, delete the local reference                                                                | @nt-home | 2027-12-01  |
| EXC-02     | SR-002 TLS 1.3 baseline | The S21-5G serves HTTP only; HTTPS is untested on hardware (decision A5) | Optional HTTPS with certificate verification on by default, TLS 1.2 floor, repair issue when verification is off, optional pinning of the presented certificate (trust on first use, SHA-256, checked before any login) | @nt-home | 2027-12-01  |
| EXC-03     | CI-066 dependency advisories | PYSEC-2026-4403 to -4406 in orjson 3.13.0, pinned exactly by Home Assistant 2026.12.0 with no fixed release; test environment only, the integration never imports orjson | Ignored by identifier in the CI scan only; Home Assistant owns the pin; re-scan at each Home Assistant release and drop the ignores once a fix ships | @nt-home | 2027-03-01  |
| EXC-04     | CI-066 dependency advisories | CVE-2026-137940 in pillow 13.0.0 (crash in ImageMath integer division), pinned exactly by Home Assistant 2026.12.0 with no fixed release; test environment only, the integration never imports pillow | Ignored by identifier in the CI scan only; Home Assistant owns the pin; re-scan at each Home Assistant release and drop the ignore once a fix ships | @nt-home | 2027-03-01  |

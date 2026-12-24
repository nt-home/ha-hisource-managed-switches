# Product Requirements — HiSource Managed Switches for Home Assistant

| Item                | Value                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| ------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Product             | HiSource Managed Switches (repository `ha-hisource-managed-switches`, integration domain `ha_hisource_managed_switches`)                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| Version             | 0.1 draft                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| Date                | 2026-12-01                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Owner               | Repository code owner `@nt-home` (from `manifest.json`)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| Status              | Draft for review                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| Target platform     | Home Assistant Core 2026.11.x (2026.11.0 minimum), Python 3.14                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| Target device       | HiSource S21-5G, SoC AN8855, firmware V2.0.1_20250416                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| Companion documents | [Switch interaction instructions](../instructions/switch.interaction.instructions.md), [Technical implementation instructions](../instructions/technical.implementation.instructions.md), [Coding instructions](../instructions/coding.instructions.md), [Technical requirements](technical.requirements.instructions.md.md), [Security architecture requirements](security.architecture.requirements.instructions.md), [Layer architecture requirements](layer.architecture.requirements.instructions.md), [Discovery notes](../discovery/s21-5g-discovery.md) |

Evidence IDs such as E1 refer to Appendix B and Appendix C. Requirement IDs use the pattern PRQ-area-number. Items written as "Assumption" are listed together at the end of Appendix C. This document is not legal advice; the regulatory content needs review by qualified counsel.

## Executive Summary

HiSource Managed Switches is a lightweight Home Assistant custom integration, written in Python, that lets a home administrator manage HiSource S21-5G managed switches from Home Assistant. The switch has no API, command line or software development kit; its only interface is a plain-HTTP web interface on TCP port 80 (internal discovery notes). The integration therefore talks to the switch's own web endpoints through an asynchronous client library, as specified in the switch interaction instructions, and presents each switch as one Home Assistant device with port controls, link and traffic sensors, maintenance buttons and automation events.

The target market is people who run Home Assistant at home or in a small office and who own or plan to buy low-cost web-managed switches. Home Assistant reports more than 2 million active installations worldwide (E14) and, since release 2026.11, ships a built-in Marketplace for community integrations, which replaces the separate HACS installer (E1). No Home Assistant integration for HiSource switches exists today (a catalog search through the Home Assistant MCP server on 2026-12-01 returned no match).

The product aligns with three goals: safe local control without any cloud dependency, a setup that a non-developer finishes in a few minutes through a popup form, and credentials that are never stored or logged in readable form. This document defines the objectives, users, architecture, constraints, quality attributes and roadmap, and it supports one decision: whether to start implementation of release 0.1.0 against the companion implementation instructions.

### Product Vision

Home Assistant users manage every HiSource switch from one place, with the same secure, simple setup they expect from any Marketplace integration, and automate ports and reboots without touching the switch's web page. The administrator gains control and visibility without cloud accounts, and the open-source project gains a maintainable, tested reference for managing web-only switches.

### Product Strategy Alignment

The strategy is inferred from the repository files and the companion documents.

| Strategic objective                          | How the product contributes                                                                 | Measure                                                       | Evidence                                   |
| -------------------------------------------- | ------------------------------------------------------------------------------------------- | ------------------------------------------------------------- | ------------------------------------------ |
| Local-first control with no cloud dependency | Uses only the switch's local HTTP interface; the switch's Cloud Connection (MQTT) stays off | Zero outbound connections other than to the configured switch | E17 (interaction instructions, decision 4) |
| Secure handling of credentials               | Encrypts all entered connection data before storage and redacts diagnostics                 | Zero plaintext secrets in storage, logs, diagnostics          | E17, E7, E9                                |
| Meet platform quality expectations           | Follows config-flow, reauthentication, reconfiguration and coordinator rules                | All Bronze and Silver quality scale rules done or exempt      | E2, E3, E16                                |
| Reach users through the official channel     | Published through the built-in Marketplace                                                  | Listed and installable from Settings                          | E1, E5                                     |

> Assumption A10: The project targets all Bronze and Silver quality scale rules as a minimum and Gold as a stretch goal. Custom integrations are not graded by the Home Assistant project (E3), so this is a self-imposed bar.

### Product Value Proposition

For a Home Administrator who owns a HiSource S21-5G, this integration turns a web-only switch into a first-class Home Assistant device in under five minutes, with encrypted credentials, optional TLS with an explicit certificate-verification choice, and events that automations can use. Pains removed: logging in to a browser page, no history of link changes, no way to automate a port or reboot. Gains created: area-assigned device, per-port controls and sensors, and automation triggers.

| Alternative                            | Strength                           | Gap for this device                                                                |
| -------------------------------------- | ---------------------------------- | ---------------------------------------------------------------------------------- |
| Manual web interface                   | Full feature set                   | No automation, no history, sessions limited on the device                          |
| `rest_command` or scripts with cookies | No new code to install             | Fragile login handling, no entities, secrets in YAML, no serialisation of requests |
| UniFi Network integration (E15)        | Mature port and PoE control        | Needs a UniFi controller and UniFi hardware                                        |
| TP-Link Omada integration (E15)        | Controller-based switch management | Needs an Omada controller and Omada hardware                                       |
| SNMP-based monitoring                  | Standard protocol                  | SNMP did not answer on the S21-5G (E17)                                            |

### Market Opportunity & Problem Statement

**Problem.** A HiSource S21-5G can be managed only through a browser. The device serialises requests, rejects parallel fetches, limits concurrent sessions, sends credentials over plain HTTP, and changes state through unauthenticated GET requests (E17). A naive script can lock out the administrator, bring up a disabled port by omitting one parameter, or leak the password.

**Market size.** Home Assistant has more than 2 million active installations (Open Home Foundation annual report 2025, E14) and about 661,000 installations that opt in to analytics (E14); the opt-in count undercounts the user base. No public figure exists for HiSource switch owners who also run Home Assistant.

| Measure                                                     | Value               | Source     | Confidence |
| ----------------------------------------------------------- | ------------------- | ---------- | ---------- |
| TAM: Home Assistant active installations                    | More than 2 million | E14        | Medium     |
| SAM: installations with at least one web-managed switch     | Unknown             | None found | None       |
| SOM: installations with a HiSource S21-5G in the first year | Unknown             | None found | None       |

> Assumption A12: SAM and SOM cannot be sized from public data; the objectives below therefore use adoption signals that the project can observe (Marketplace installs, issues, forks) instead of market share.

**Competitive landscape.** Controller-based vendors have built-in integrations (E15); no integration covers HiSource. **Opportunity.** The Marketplace is now on every installation type (E1), which removes the installer hurdle, and an early, well-tested integration can serve owners of this low-cost model and, through feature detection, its siblings.

## Product Objectives

Every objective below is S.M.A.R.T.: specific, measurable against a stated metric, achievable with the companion implementation plan, relevant to the vision and time-bound to a date. Objectives are measured on the release candidate unless a different scope is named.

### Business Objectives

| ID   | Objective                                                | Metric                                                                                                  | Baseline       | Target                           | Deadline                 | Owner      |
| ---- | -------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- | -------------- | -------------------------------- | ------------------------ | ---------- |
| BO-1 | Publish the first installable release in the Marketplace | Release 1.0.0 installable from Settings on Home Assistant 2026.11.x                                     | None           | Yes                              | 2027-03-31               | Code owner |
| BO-2 | Ship secure by default                                   | Open high or critical dependency advisories at release; plaintext secrets found by the secret-scan test | Not applicable | 0 and 0                          | Every release from 0.1.0 | Code owner |
| BO-3 | Prove quality with automated tests                       | Line and branch coverage of the package; config flow and diagnostics line coverage                      | 0 percent      | At least 95 percent; 100 percent | 1.0.0                    | Code owner |
| BO-4 | Meet platform quality rules                              | Quality scale rules done or exempt, verified by the platform manifest validator                         | 0              | All Bronze and Silver rules      | 1.0.0                    | Code owner |
| BO-5 | Validate on real hardware before general availability    | Lab-unit smoke tests passed; early-adopter period without a blocking defect                             | 0 days         | 7 days                           | 2027-03-15               | Code owner |
| BO-6 | Build a support signal                                   | Open issues triaged within 7 days                                                                       | Not applicable | 90 percent                       | From 1.0.0               | Code owner |

> Assumption A14: The numeric targets in this table and in Product Quality Attributes are proposed by this document for the author to confirm; the companion implementation instructions supply the coverage, advisory and early-adopter figures.

### User Objectives

| ID   | User goal (user's view)                      | Measurable outcome                                                                                  | Time frame | Persona            |
| ---- | -------------------------------------------- | --------------------------------------------------------------------------------------------------- | ---------- | ------------------ |
| UO-1 | I add a switch without reading documentation | First-attempt setup success of at least 90 percent in moderated tests; setup time at most 5 minutes | 1.0.0      | Home Administrator |
| UO-2 | I place the switch in the right room         | Area chosen from a dropdown in the same flow; device appears in that area                           | 1.0.0      | Home Administrator |
| UO-3 | I trust my password is safe                  | Password, address and port never appear in readable form in stored files, logs or diagnostics       | 0.1.0      | Home Administrator |
| UO-4 | I turn a port off or on from Home Assistant  | Port state change confirmed in the entity within 5 seconds                                          | 1.0.0      | Home Administrator |
| UO-5 | I automate a reboot or a port action         | Event entities and button actions selectable in the automation editor                               | 1.0.0      | Automation Author  |
| UO-6 | I see when a cable or device goes up or down | Link state visible in the entity within one refresh interval                                        | 1.0.0      | Household Member   |
| UO-7 | I change the address or password later       | Reconfigure and reauthentication complete without removing the device                               | 1.0.0      | Home Administrator |

## Target Market & User Research

The target market is Home Assistant owners with at least one HiSource S21-5G. No primary user research exists yet; the findings below come from the internal discovery notes of 2026-12-01 (E17), the platform's documented user expectations (E2, E3) and the observed behaviour of comparable integrations (E15). Confidence is medium for device facts, because they were verified on one reference unit, and low for user segments, which are hypotheses until the 7-day early-adopter period supplies feedback.

Key insights that shaped the requirements: the device serialises requests and limits sessions, so polling must be sequential and sessions must be released (E17); the device cannot be hardened, so the integration must protect what it controls (E17); and Home Assistant users expect a popup-driven setup with reauthentication and reconfiguration (E2).

### Market Segmentation

| Segment                          | Definition                                                              | Size    | Needs                                        | Priority | Rationale                                                                                       |
| -------------------------------- | ----------------------------------------------------------------------- | ------- | -------------------------------------------- | -------- | ----------------------------------------------------------------------------------------------- |
| Home-lab enthusiasts (beachhead) | Home Assistant users who run their own network gear and automate it     | Unknown | Port control, link status, reboot automation | 1        | Highest need and tolerance for early releases                                                   |
| Smart-home households            | Home Assistant users with a switch behind the media or office equipment | Unknown | Visibility of link state, simple on and off  | 2        | Benefit from the area-assigned device                                                           |
| Small offices                    | Up to about ten users with a few switches                               | Unknown | Reliability, security, audit trail           | 3        | Higher security expectations; may fall outside the household exemption (see Regulatory section) |
| Integration contributors         | Developers who read or extend the code                                  | Unknown | Clear layers, tests, documentation           | 2        | Sustain the project                                                                             |

The beachhead is the home-lab enthusiast who already runs Home Assistant and owns an S21-5G.

### Personas

All personas are proto-personas: they are hypotheses from the discovery notes and platform conventions, not from interviews.

**Home Administrator (primary).** Age 30 to 55, technical, owns the Home Assistant instance and the network. Behaviour: installs from the Marketplace, edits dashboards, reads logs when something fails. Motivation: one place for every device; no cloud. Goals: add a switch, assign an area, disable an unused port. Pain points: the switch web page logs people out, only one or a few sessions are allowed, no history. Proficiency: high. Accessibility: may use keyboard-only navigation or high-contrast themes. Quote: "I want the switch in Home Assistant without a cloud account."

**Automation Author (secondary).** Same person or a power user who writes automations. Motivation: react to link changes, reboot equipment, protect against loops. Goals: trigger on an event entity, call a reboot or a counter reset, set conditions on availability. Pain points: events and actions missing, risk of cutting off the uplink. Proficiency: high. Quote: "When a port flaps three times, I want to reboot the switch automatically."

**Household Member (secondary).** Age 12 to 80, uses dashboards, never configures. Goals: see whether the office port is up, toggle a port when allowed. Pain points: confusing names, unclear unavailable states. Proficiency: low. Accessibility: needs readable labels and screen-reader support through the platform's interface. Quote: "Is the TV cabinet connected?"

**Integration Maintainer (secondary).** Developer who builds, tests and releases the integration. Goals: change the code safely with a simulated device, keep the quality scale rules green. Pain points: no real device in continuous integration, firmware differences. Proficiency: expert. Quote: "I need to prove it works without the lab switch."

### Use Cases

```mermaid
flowchart LR
    subgraph UC["Use Cases"]
        s1["Install from Marketplace"]
        s2["Add a switch"]
        s3["Assign area and view device"]
        s4["Control a port"]
        s5["Automate on events"]
        s6["Reconfigure or reauthenticate"]
        s7["Remove a switch"]
        s8["Test with simulated switch"]
    end
    pa(["Home Administrator"]) --> s1 & s2 & s3 & s4 & s6 & s7
    pb(["Automation Author"]) --> s5 & s4
    pc(["Household Member"]) --> s3 & s4
    pd(["Integration Maintainer"]) --> s8
```

The diagram links the four personas to eight scenarios. The Home Administrator performs setup and lifecycle scenarios, the Automation Author builds on events and actions, and the Integration Maintainer owns testing.

| Scenario                      | Goal                                          | Trigger                          | Main flow                                                          | Outcome                                       | Persona                                                 |
| ----------------------------- | --------------------------------------------- | -------------------------------- | ------------------------------------------------------------------ | --------------------------------------------- | ------------------------------------------------------- |
| Install from Marketplace      | Make the integration available                | Wants switch support             | Settings, Marketplace, search, install, restart if asked           | Integration appears in Add integration        | Home Administrator                                      |
| Add a switch                  | Connect a switch                              | Switch on the network            | Open form, enter address, port, TLS options, credentials, validate | Entry created only for a verified switch      | Home Administrator                                      |
| Assign area and view device   | Place the switch                              | Validation passed                | Choose area from dropdown, finish, open device page                | Device shows details and entities in the area | Home Administrator, Household Member                    |
| Control a port                | Enable or disable a port                      | Needs a port on or off           | Toggle the port switch entity                                      | Port state confirmed from the switch response | Home Administrator, Automation Author, Household Member |
| Automate on events            | React to link or availability changes         | Automation editor                | Choose an event entity or button as trigger or action              | Automation runs; log shows the event          | Automation Author                                       |
| Reconfigure or reauthenticate | Change address, port, TLS options or password | Switch moved or password changed | Choose Reconfigure or follow the repair prompt                     | Entry updated, same device kept               | Home Administrator                                      |
| Remove a switch               | Retire a switch                               | Switch no longer used            | Delete the entry                                                   | Session logged out, stored ciphertext removed | Home Administrator                                      |
| Test with simulated switch    | Verify changes                                | Code change                      | Run the test suite against the simulated device                    | All suites pass                               | Integration Maintainer                                  |

### User Journey Map

```mermaid
journey
    title User Journey Map
    section Discover and install
      Search the Marketplace: 4: Home Administrator
      Install the integration: 5: Home Administrator
    section Set up
      Enter address, port and TLS choice: 3: Home Administrator
      Enter credentials in the popup form: 4: Home Administrator
      Read the validation result: 3: Home Administrator
      Choose the area from the dropdown: 5: Home Administrator
    section Use
      Open the device page: 5: Home Administrator, Household Member
      Toggle a port: 4: Home Administrator, Household Member
      Build an automation on an event: 4: Automation Author
    section Maintain
      Reauthenticate after a password change: 3: Home Administrator
      Reconfigure after an address change: 4: Home Administrator
      Remove a retired switch: 4: Home Administrator
```

| Stage                | Pain point                                                                                          | Opportunity                                                                           |
| -------------------- | --------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| Discover and install | Marketplace is new in 2026.11 and custom items carry a risk notice (E1)                             | Clear description and brand assets in the repository (E5)                             |
| Set up               | TLS and certificate options are confusing; the device limits password length to 16 characters (E17) | Plain-language hints; local length check; certificate bypass explained with a warning |
| Use                  | Unclear difference between admin state and link state (E17)                                         | Separate switch and connectivity entities with clear names                            |
| Maintain             | Password change or address change breaks the entry                                                  | Reauthentication and reconfigure flows that keep history and the device (E2)          |

## Product Architecture

The integration follows the four-layer architecture and the secret-protection design in the companion documents: [layer architecture requirements](layer.architecture.requirements.instructions.md), [security architecture requirements](security.architecture.requirements.instructions.md) and [technical requirements](technical.requirements.instructions.md.md). A standalone asynchronous client library, working name `hisource_s21`, talks to the switch; the integration wraps it with a data update coordinator, config flow, entity platforms, encrypted secret storage, diagnostics and repair issues. Low-level procedures are in the [technical implementation instructions](../instructions/technical.implementation.instructions.md) and the [switch interaction instructions](../instructions/switch.interaction.instructions.md).

> Decision A4 (resolved 2026-12-01): The manifest integration type stays `device`, as in the repository and the implementation instructions, because each entry is one switch and its ports are entities. The brief's term "switch hub" means one switch entry; the interaction instructions were updated from `hub` to `device`.

### Architecture Stack

Area Paths group the strategic themes of the product; each is realised through one or more SAFe Epics, which are defined by key features and components. The five Area Paths below cover onboarding, secure connectivity, monitoring, control and automation, and quality and release.

#### Onboarding and Lifecycle Management

This theme covers everything the user does from installation to removal: the popup setup flow with validation and area assignment, and the later reconfiguration, reauthentication and removal of a switch.

##### Guided Switch Setup

###### Description

Delivers the Marketplace-installable integration and the config flow with these steps: connection form, validation, area selection, creation. Requirements:

- PRQ-ONB-01: The form collects host name or IP address, port (1 to 65535, defaults 80 without TLS and 443 with TLS), user name (default `admin`), password (at most 16 characters, checked locally), a "Use SSL" toggle (default on) and a "Verify SSL certificate" toggle (default on). All fields are on one page, in this order: host, port, user name, password, Use SSL, Verify SSL certificate. The port is optional and has no default value in the form. The verify toggle is always visible and is used only when SSL is on.
- PRQ-ONB-02: Validation logs in, fetches a protected resource, reads the MAC address and creates the entry only when all three succeed; the entry unique identifier is the MAC address, and a second entry for the same MAC aborts with a clear message.
- PRQ-ONB-03: Each failure maps to a specific, translated message: cannot connect, invalid authentication, certificate verification failed, maximum sessions reached, unsupported device.
- PRQ-ONB-04: After validation the entry is created and Home Assistant's own "Name and assign" dialog asks for the device name and area in one step, so the flow has no area page of its own; the area can be changed later in the Device section of the options. The integration never reads the removed `suggested_area` attribute of a device entry (E22).
- PRQ-ONB-05: The user can repeat the flow to add more switches; each switch is an independent entry and device.
- PRQ-ONB-06: The flow rejects loopback and link-local hosts and never concatenates user text into a request.

Out of scope: automatic discovery (the switch offers none, E17).

> Assumption A1: The original brief says the integration collects information "from the Velop"; this is treated as a copy error for the HiSource switch, since Velop is another vendor's product.

> Assumption A2: A user name field with default `admin` is shown, because the switch login has a user name field and the brief names only the admin password.

> Decision A9 (resolved 2026-12-01): The developer documentation states that custom integrations determine a device's area from `DeviceEntry.area_id` and must not read `suggested_area`; passing `suggested_area` when creating a device still works but may change (E22). The integration therefore applies the user's choice with an explicit `area_id` update on the device it creates, and treats `suggested_area` as unsupported. Release 2026.8 also limits a device to one config entry (E22), which matches the one-entry-per-switch design.

###### Business Outcome Hypothesis

For `Home Administrators who own a HiSource S21-5G` who `cannot add the switch to Home Assistant`, the `guided popup setup with validation and area dropdown` will `let them add a verified switch in at most 5 minutes` unlike `manual scripts and the switch web page`, our approach `validates credentials and identity before storing anything`. Leading indicator: first-attempt setup success; target at least 90 percent in moderated tests.

##### Switch Reconfiguration and Removal

###### Description

Delivers reconfigure, reauthentication, options and removal. Requirements:

- PRQ-LCM-01: A reconfigure step changes host, port and TLS options and re-validates; it aborts if the MAC address differs from the stored identity (E2). The page repeats the setup fields; an empty password keeps the stored one, but a changed host, port or SSL setting requires the password again, so the stored password is never sent to a new address unprompted.
- PRQ-LCM-02: When the coordinator receives an authentication error, it starts reauthentication; the user enters a new password and the entry reloads (E2).
- PRQ-LCM-03: One options page with collapsible sections changes the Refresh intervals (status refresh in seconds, system data refresh in minutes), the protected ports and the area of the switch. Saving reloads the entry.
- PRQ-LCM-04: Removing an entry calls the switch's logout, deletes the stored ciphertext and releases the session slot; unloading does the same without deleting data.
- PRQ-LCM-05: A user can remove one switch without affecting the others.

###### Business Outcome Hypothesis

For `Home Administrators` who `change a switch address or password`, the `reconfigure and reauthentication flows` will `keep the same device, history and automations` unlike `deleting and re-adding the switch`, our approach `treats credentials as replaceable data`. Leading indicator: reconfigure completion without entry removal; target 100 percent in tests.

#### Secure Device Connectivity

This theme protects credentials and traffic and keeps the device healthy: encrypted storage, transport options with a certificate policy, and a disciplined session and request client.

##### Encrypted Credential Vault

###### Description

Delivers encryption of everything the user enters before it is written to the storage registry. Requirements:

- PRQ-SEC-01: The password, host, port and user name are encrypted with authenticated symmetric encryption (Fernet, E7) before they are placed in the config entry; the entry holds ciphertext only.
- PRQ-SEC-02: Encryption keys live in a separate private key store file with a newest-first key list; they are never in the config entry, logs or diagnostics.
- PRQ-SEC-03: The password is decrypted only inside entry setup, and the plain reference is deleted once the client exists.
- PRQ-SEC-04: Key rotation (at least every 365 days or on suspected compromise) re-encrypts every entry through an administrator-only action.
- PRQ-SEC-05: Diagnostics redact host, MAC address, serial number, user name, password and cookie; the device registry carries no host or password, and no configuration link to the switch is set unless the user opts in.
- PRQ-SEC-06: If the key store is missing or damaged, setup fails with a translated error and starts reauthentication; nothing is logged in plain text.
- PRQ-SEC-07: The stored password is sent only to the address and the certificate it was entered for: Reconfigure asks for it again when the host, port or SSL setting changes, when certificate verification is dropped, and when a pin is removed or replaced.
- PRQ-SEC-08: Every new session proves that the configured switch answers, by its MAC address, before any further request; a change never reaches another switch, and a command is sent at most once.
- PRQ-SEC-09: Text from the switch is stripped of control characters and markup before it reaches names, states and events, and every page is parsed in time linear to its size.
- PRQ-SEC-10: Audit records are written at the default log level, name the user, and include refused actions, failed reauthentication and failed reconfiguration.

> Decision A12 (resolved 2026-12-24): A security audit of release 2.0.2 led to PRQ-SEC-07 to PRQ-SEC-10. It also records one deviation from the rule to chain every translated exception: connection errors are raised `from None`, because the library error names the address of the switch and a debug traceback would write it to the log. The error handling rule and the implementation instructions were updated to match.

The password limit and plain-text transport of the switch login are device facts (E17); the vault protects data at rest in Home Assistant, not the device's own login exchange.

> Assumption A6: The request that "any other information" be encrypted is read as host, port and user name in addition to the password. The MAC address is the entry unique identifier and device registry key and stays readable because Home Assistant needs it to detect duplicates.

> Assumption A17: "Encrypted in the same way as the switch's login credentials" is read as: protected with the same level of care as the platform protects its own login secrets. The switch itself sends the password unhashed in the form body over HTTP (E17), so there is no switch-side scheme to copy. The platform storage registry is not encrypted by default (community reports, E23; no official guidance was found), and the key store sits on the same host, so the vault defends against disclosure of backups, entry exports and screenshots, not against an attacker who controls the Home Assistant host.

###### Business Outcome Hypothesis

For `Home Administrators` who `fear credential leaks through backups, diagnostics and logs`, the `encrypted credential vault` will `leave no readable secret in storage, logs or support bundles` unlike `plain config entries`, our approach `encrypts every entered value and keeps keys apart`. Leading indicator: automated secret scan of storage, logs and diagnostics; target 0 findings.

##### Transport Security and Certificate Policy

###### Description

Delivers optional TLS with an explicit certificate-verification choice. Requirements:

- PRQ-TLS-01: With SSL on, the client connects over HTTPS to the configured port; with SSL off it uses HTTP and the form shows a cleartext warning.
- PRQ-TLS-02: "Verify SSL certificate" is a visible toggle that defaults to on, so a new setup never trusts an unverified certificate unless the user turns it off for a self-signed one, and the certificate-verification-disabled repair issue stays raised while it is off; with it on, an untrusted or mismatched certificate fails validation with a specific message.
- PRQ-TLS-03: With verification off, the integration connects to switches that present self-signed or mismatched certificates; the choice is stored per entry and raises a repair issue that the user can dismiss only by changing the option.
- PRQ-TLS-04: A dedicated client session with its own cookie jar is used per switch (an IP host needs a permissive jar, E17); the session is closed on unload.
- PRQ-TLS-05: The minimum protocol version is TLS 1.2, with TLS 1.3 preferred (E11); disabling certificate verification never lowers the minimum version.
- PRQ-TLS-06: Verification is disabled through an explicit security context object, never through a global setting (E8).

> Decision A5 (resolved 2026-12-01): The reference unit exposes only HTTP on port 80; ports 443, 8080 and 8443 were closed (E17). HTTPS therefore works only through a TLS-terminating reverse proxy or on firmware or models that offer it, and it stays untested on real HiSource hardware until such a unit exists; the simulated device covers it with a self-signed certificate. The minimum protocol is TLS 1.2 with TLS 1.3 preferred, recorded as the documented exception to the TLS 1.3 rule of the security architecture; the technical requirements and interaction instructions were updated to match. The generic implementation instructions stay unchanged; their security control SEC-02 already allows a documented exception register entry when a device cannot meet TLS 1.3, and this project records the TLS 1.2 floor there.

###### Business Outcome Hypothesis

For `Home Administrators with proxied or self-signed HTTPS switches`, the `SSL option with a certificate-verification toggle` will `connect to any reachable switch while making the risk explicit` unlike `all-or-nothing verification`, our approach `scopes the bypass to one entry and flags it`. Leading indicator: connection success against a simulated self-signed server; target 100 percent with verification off and a clear failure with it on.

##### Session and Request Management

###### Description

Delivers the standalone client library `hisource_s21` and the adapter, following the switch interaction instructions. Requirements:

- PRQ-CLI-01: One request at a time per switch (a lock), a 10 second timeout per request, and no overlapping polls.
- PRQ-CLI-02: Login is lazy; success is verified by fetching a protected resource, because the login response is HTTP 200 whether or not the credentials are right; the 322-byte redirect stub means not logged in.
- PRQ-CLI-03: On the stub, log in once and retry once, then raise an authentication error; a timeout never triggers a new login.
- PRQ-CLI-04: Device output is parsed by quote-and-load only, never evaluated; malformed or short bodies raise a parse error and never turn all ports off.
- PRQ-CLI-05: Every write includes the current `state` and `flowcontrol` values taken from a fresh read, because omitting `state` enabled a disabled port in testing (E17).
- PRQ-CLI-06: The port count comes from the device response; unknown codes are exposed as raw integers and never raise.
- PRQ-CLI-07: Logout is always called on unload, on removal and when Home Assistant stops, and a session left by a half-finished login is logged out before the next login.
- PRQ-CLI-08: The client uses the read endpoints for system information, port configuration, port status and traffic counters, and the write endpoints for port settings, counter clearing, reboot and logout; the Cloud Connection endpoint is deliberately not used.

> Assumption A7: The instruction to use "all of the available endpoints" is reconciled with the switch interaction instructions, which forbid the Cloud Connection (MQTT) endpoint and every dangerous page (firmware upgrade, factory reset, configuration restore, account change). Those stay unused because they risk lock-out or route control through a third party.

> Assumption A8: The client library is published to a public package index and pinned in the integration manifest before the first Marketplace release; the current manifest lists no requirements.

###### Business Outcome Hypothesis

For `Home Administrators` who `lose web access when a client misuses sessions`, the `serialised, session-aware client` will `avoid session exhaustion and unsafe writes` unlike `ad hoc scripts`, our approach `releases sessions and verifies every login`. Leading indicator: simulated-device scenarios for session limit and expiry; target 100 percent pass.

#### Monitoring and Data Refresh

This theme gives users fresh, trustworthy information: a fixed-interval refresh with back-off and the entities that publish port and device data.

##### Periodic Data Refresh

###### Description

Delivers the auto-refresh mechanism. Requirements:

- PRQ-MON-01: One coordinator per switch refreshes configuration, link status and counters sequentially at a fixed interval, the status refresh; the default is 30 seconds and the user can set 10 to 600 seconds in the Refresh section of the options.
- PRQ-MON-02: The 95th percentile refresh duration stays under 50 percent of the interval.
- PRQ-MON-03: System information is fetched at setup and refreshed at most every system data interval, 10 minutes by default; the user can set 5 to 1440 minutes in the Refresh section of the options. The read-only System Config pages (IP settings, VLAN mode for Port Isolate, Loop Prevention, EEE, Jumbo Frame, port speed limit, storm control, port mirror, Cloud Connection) follow the same rule: all are read once at setup, then at most one page is read per refresh, and each page is re-read at most every system data interval. A page that fails to read keeps its last value, is retried after 2 minutes and never fails the refresh (PRQ-MON-05).
- PRQ-MON-04: On failure the coordinator backs off exponentially from 10 seconds up to 5 minutes with jitter, marks entities unavailable (not off) and recovers on success.
- PRQ-MON-05: Authentication errors start reauthentication; connection and parse errors only mark the update as failed.
- PRQ-MON-06: A refresh can be requested manually and never overlaps a running refresh.

> Decision A3 (resolved 2026-12-01): The default refresh interval is 30 seconds with a user range of 10 to 600 seconds. This replaces the 10 second default (range 5 to 60) in the switch interaction instructions, which was updated to match. The technical implementation instructions are generic across integrations and stay unchanged (default 60 seconds, range 30 to 600); this project overrides those values through its own constants, and the override is recorded here and in the interaction instructions.

###### Business Outcome Hypothesis

For `Home Administrators`, who `need current link and counter data`, the `periodic refresh with back-off` will `keep entities within one interval of the device state` unlike `manual page reloads`, our approach `protects the slow device from overload`. Leading indicator: p95 refresh duration; target below 50 percent of the interval.

##### Port and Device Telemetry Entities

###### Description

Delivers the entities, all created from one shared snapshot. Per port: connectivity binary sensor (link up), speed sensor, duplex and flow-control sensors (disabled by default), traffic sensors for received and transmitted bytes and packets (cumulative, disabled by default). Device level: firmware, IP address, hardware, serial, MAC address diagnostics, the online-since time, and the Connectivity and Availability states. Requirements:

- PRQ-ENT-01: Admin state is read only from the port configuration and link state only from the port status; the two are never mixed.
- PRQ-ENT-02: Unique identifiers follow `<mac>_port<N>_<key>`; names follow the 2026.11 naming rule that a device or entity is named once and context is added by the platform (E1).
- PRQ-ENT-03: Traffic counters are 64-bit integers with a total-increasing state class.
- PRQ-ENT-04: Entities are generated from the detected port count and detected features, not from a model name.
- PRQ-ENT-05: The device page sorts the entities of each card by name, so names start with a group word that sets the group and priority order: Availability, Connectivity, Device (firmware, hardware, serial number), Feature (switch wide settings), Network (addresses), then Port N (link, traffic, settings). The reboot and purge-counters buttons have no entity category and share the Controls card with the port switches, which list the ports first, then Purge counters, then Reboot, so the critical action is always last. The switchable features form the Configuration card (PRQ-ENT-11). Connectivity and Availability have no entity category, so they appear on the Sensors card, not in Diagnostic.
- PRQ-ENT-06: Every port and device event is also fired on the bus as `ha_hisource_managed_switches_event` with the device id and described by a logbook platform, so the Activity card lists them as short sentences beside the device name. All user-facing text (names, states, messages and these sentences) uses sentence case: the first word and proper names or acronyms are capitalised, nothing else.
- PRQ-ENT-07: Connectivity is a `binary_sensor` with the `connectivity` device class and shows the network state: `on` (Connected) while Home Assistant reads data, `off` (Disconnected) after any failed refresh. It replaces the former `sensor` Connection, whose registry entry is removed on setup. The Availability sensor is the physical state (`online`, or `offline` only after three consecutive refreshes in which the switch gave no answer); a switch that answers with a refusal (certificate, session limit, rejected login) is disconnected but online. Both stay available so failures remain visible. Availability uses the states `online` and `offline`.
- PRQ-ENT-08: The Device online since diagnostic is a timestamp sensor (the frontend shows a relative time) with the attribute `online_for`, the elapsed time in years, months, weeks, days, hours and minutes (a year is 365 days and a month 30 days). The switch reports no uptime, so the time is the moment Home Assistant first saw it online after setup, an outage of the Availability sensor or a reboot.
- PRQ-ENT-09: The Network MAC address diagnostic is enabled by default; entries that were registered disabled by the integration are enabled on setup, entities the user disabled stay disabled.
- PRQ-ENT-11: The Configuration card (entity category `config`) lets an administrator change the settings of the switch that a read-back proves safe: `switch` Feature loop prevention, `switch` Feature jumbo frame, `select` Feature jumbo frame MTU (2 to 9, 12 and 15 kB, changed only while jumbo frame is on) and one `switch` Port N EEE per port. They replace the read-only diagnostics of the same names (the stale registry entries are removed on setup). Every write reads the page first, sends nothing when the state already matches, and is confirmed by reading the page again. Loop prevention is refused while spanning tree is on, as the switch's own page refuses it. Port isolation, cloud connection, DHCP, port mirroring and storm control stay read-only diagnostics because a wrong value can cut the management path or needs several coordinated fields (see `switch.interaction.instructions.md`, section 4.2a).
- PRQ-ENT-12: Every change of these settings, made from Home Assistant or on the switch's web page, fires a device event (`loop_prevention_enabled`, `loop_prevention_disabled`, `jumbo_frame_enabled`, `jumbo_frame_disabled`, `jumbo_mtu_changed`) or a port event (`port_eee_enabled`, `port_eee_disabled`), on the event entities, on the bus and in the logbook. A value that was not read yet never fires an event.
- PRQ-ENT-10: These entities use a fixed icon in `icons.json`: Availability (`mdi:power-plug-off`, `mdi:power-plug` while online), Connectivity (`mdi:router-wireless`), cloud connection (`mdi:web`), IP address (`mdi:ip-network`), firmware (`mdi:tag-text-outline`), Device online since (`mdi:clock-start`) and the device event entity (`mdi:bell-ring`).

###### Business Outcome Hypothesis

For `Household Members and Home Administrators` who `need to know what is connected`, the `port and device entities` will `show link, speed and traffic in one device page` unlike `the switch web page`, our approach `exposes only verified data with correct semantics`. Leading indicator: entity state tests after one refresh; target 100 percent pass.

#### Control and Automation

This theme lets users act: switch ports on and off, run maintenance actions safely, and use events in automations.

##### Port Enable Control

###### Description

Delivers a switch entity per port. Requirements:

- PRQ-CTL-01: Toggling sends one write with the combined port mask for coalesced requests and uses the response page as the confirmed state. A change that the read-back does not show (a port or a setting of PRQ-ENT-11) fails with the translated command error, and the value the switch shows is published.
- PRQ-CTL-02: A protected-port setting refuses to disable the listed ports (default: none; the setup flow warns and lets the user select the uplink).
- PRQ-CTL-03: Only administrators can change ports; the action is audit-logged without secrets.
- PRQ-CTL-04: Speed, duplex and flow-control selection is a later phase and, when delivered, always sends the current `state`.

###### Business Outcome Hypothesis

For `Automation Authors` who `need to cut or restore a port`, the `port switch entity` will `change a port within 5 seconds with confirmed state` unlike `browser clicks`, our approach `guards the uplink and never enables a disabled port by accident`. Leading indicator: toggle latency in tests; target at most 5 seconds on the simulated device.

##### Maintenance Actions

###### Description

Delivers Reboot and Clear counters buttons. Requirements:

- PRQ-MNT-01: The Reboot button is enabled by default, requires administrator rights and is never retried.
- PRQ-MNT-02: After a reboot the coordinator marks entities unavailable, waits and logs in again without treating the outage as an authentication failure. It polls again within seconds, whatever the refresh interval. A rejected login within the reboot window is retried and starts no reauthentication. Only silence of the switch or counters that start over prove the reboot; a refusal or a counter reset does not.
- PRQ-MNT-03: Clear counters (the Purge counters button, named so that it sorts before Reboot) is enabled by default because it only zeroes traffic counters; it is administrator-only, is not retried, and the integration does not assume counters are zero after the call. An entry that an earlier version registered as disabled is enabled on setup, one the user disabled stays disabled.
- PRQ-MNT-04: No action accepts a raw path or free text for the switch.
- PRQ-MNT-05: The administrator-only action `reboot_node` ("Reboot node") has the fields `device_id` (one or more switches chosen with the device selector), `wait_for_online` (default off) and `timeout` (30 to 1800 seconds, default 300, used only with `wait_for_online`). It reboots every selected switch at once and uses the same command, guards and events as the Reboot button. Without `wait_for_online` it returns when the switch accepts the command; with it, the action finishes only once the switch is confirmed back and fails with a translated error when the switch is not back in time (`reboot_wait_timeout`) or showed no sign of a reboot (`reboot_not_confirmed`). A device that is not a loaded switch rejects the whole call (`unknown_node`) before any switch reboots.

> Assumption A16: A reboot can be triggered from Home Assistant only while the switch is reachable. A scheduled or condition-based reboot (for example repeated link flaps) works; a reboot triggered by the switch being unreachable cannot, and would need a smart plug outside this product.

###### Business Outcome Hypothesis

For `Home Administrators` who `reboot a switch to clear a fault`, the `Reboot, Reboot node and Clear counters actions` will `replace a browser visit with a safe automation step` unlike `power-cycling by hand`, our approach `adds guards, rights and recovery handling`. Leading indicator: reboot recovery scenario in the simulated device; target entities available again within 2 refresh intervals after the device returns.

##### Automation Events

###### Description

Delivers events that automations use as triggers. Requirements:

- PRQ-EVT-01: One event entity per port with the declared event types `link_up`, `link_down`, `port_enabled`, `port_disabled`, `port_speed_changed`, `port_loop_detected` and `port_loop_cleared`, fired only when a refresh shows a change from the previous snapshot. The platform allows non-standard event types, and an event outside the declared list is an error (E4).
- PRQ-EVT-02: One device-level event entity with event types `device_unreachable`, `device_recovered` (Connectivity), `node_online`, `node_offline` (Availability), `node_rebooted`, `node_reboot_requested`, `node_firmware_updated`, `counters_reset` and `authentication_failed`.
- PRQ-EVT-03: Event data carries the port number, the previous and new state and a timestamp, and carries no secret or address. An event caused by a call from Home Assistant carries the context of that call on the event entity and on the bus, so Activity and automation traces name the user or automation behind it; an event found by a refresh carries a context of its own.
- PRQ-EVT-04: The events of a refresh or a write fire after the entities show the change, so an automation reads the new states. Callbacks are removed when entities are removed, and no event fires on the first refresh after setup.
- PRQ-EVT-05: Buttons, switches and the options flow are usable as automation actions and conditions through standard platform features.

> Assumption A15: Events reflect changes between consecutive refreshes; their latency is at most one refresh interval, and a link flap shorter than the interval is not seen because the switch offers no push channel (E17).

###### Business Outcome Hypothesis

For `Automation Authors`, who `need triggers such as repeated link flaps`, the `event entities` will `appear in the automation editor with typed event data` unlike `state polling templates`, our approach `uses the platform's event entity`. Leading indicator: an automation test that triggers on `link_down`; target passes in tests.

#### Quality, Testing and Release

This theme proves and delivers the product: a simulated device, layered tests and the release path through the Marketplace.

##### Simulated Device and Test Suite

###### Description

Delivers an emulated switch and the test types. Requirements:

- PRQ-TST-01: A test server implements login, the four read endpoints, port setting, counter clearing, reboot and logout, serialises requests and returns the redirect stub without a valid cookie.
- PRQ-TST-02: The server injects slow responses, session limit, session expiry, malformed bodies, TLS with self-signed certificates and reboot downtime.
- PRQ-TST-03: Test types: unit (parsers, mask builder, value maps, cipher), integration with platform fixtures (config flow, reauthentication, reconfigure, coordinator, entities, events, unload), security (secret scan, redaction, certificate handling), end-to-end through a real Home Assistant instance against the simulated server, performance and soak, and architecture checks of layer imports.
- PRQ-TST-04: Real-world scenarios include a switch that disappears, a password change, an address change, two switches at once, a reboot and a certificate swap.
- PRQ-TST-05: An opt-in hardware smoke test runs only on a lab unit with credentials from the environment, toggles a spare port and restores it.
- PRQ-TST-06: Fixtures from the real unit are stored with address, MAC, serial and user data redacted.

###### Business Outcome Hypothesis

For `Integration Maintainers` who `cannot test against a real switch in automation`, the `simulated device and layered test suite` will `catch regressions before release` unlike `manual lab testing alone`, our approach `reproduces device faults on demand`. Leading indicator: package coverage; target at least 95 percent line and branch.

##### Marketplace Release and Operations

###### Description

Delivers packaging, release and support. Requirements:

- PRQ-REL-01: The repository meets Marketplace requirements: exactly one integration folder under `custom_components`, the manifest keys `domain`, `documentation`, `issue_tracker`, `codeowners`, `name` and `version`, `hacs.json`, a `brand` directory with at least `icon.png`, and a README (E5, E6). The 2026.11 release notes state that a GitHub connection will be required in future for manually added repositories, so the README documents both the default-list and custom-repository paths (E1).
- PRQ-REL-02: Each release is tagged with a semantic version, built and scanned in continuous integration, and ships a software bill of materials.
- PRQ-REL-03: A 7-day early-adopter period precedes general availability.
- PRQ-REL-04: Rollback by reinstalling the previous release completes in under 1 hour.
- PRQ-REL-05: The README documents the session-slot limit, the isolated management network recommendation and the plain-HTTP risk.

> Assumption A13: "Install from the Marketplace" assumes the repository is accepted into the Marketplace's default list or added as a custom repository. Default-list acceptance needs a submission and review that this document does not control (E5).

###### Business Outcome Hypothesis

For `Home Administrators`, who `want one-click installation`, the `Marketplace release` will `make the integration installable from Settings` unlike `manual file copying`, our approach `ships signed, tested releases with documented rollback`. Leading indicator: successful install test on Home Assistant 2026.11.x; target 100 percent.

### Conceptual Architecture Diagrams

```mermaid
flowchart LR
    subgraph P["Personas"]
        p1["Home Administrator"]
        p2["Automation Author"]
        p3["Household Member"]
        p4["Integration Maintainer"]
    end
    subgraph A["Area Paths"]
        a1["Onboarding and Lifecycle Management"]
        a2["Secure Device Connectivity"]
        a3["Monitoring and Data Refresh"]
        a4["Control and Automation"]
        a5["Quality, Testing and Release"]
    end
    p1 --> a1 & a2 & a4
    p2 --> a4 & a3
    p3 --> a3 & a4
    p4 --> a5 & a2
```

The diagram maps each persona to the Area Paths it uses most. Technologies behind the areas are Home Assistant's config flow, data update coordinator, event and entity platforms, an asynchronous HTTP client, symmetric authenticated encryption and the platform storage registry.

### Logical Functional Areas

```mermaid
flowchart LR
    pr["Product"] -- Area Path --> l1["Onboarding and Lifecycle Management"] & l2["Secure Device Connectivity"] & l3["Monitoring and Data Refresh"] & l4["Control and Automation"] & l5["Quality, Testing and Release"]
    l1 -- Epic --> e1["Guided Switch Setup"]
    l1 -- Epic --> e2["Switch Reconfiguration and Removal"]
    l2 -- Epic --> e3["Encrypted Credential Vault"]
    l2 -- Epic --> e4["Transport Security and Certificate Policy"]
    l2 -- Epic --> e5["Session and Request Management"]
    l3 -- Epic --> e6["Periodic Data Refresh"]
    l3 -- Epic --> e7["Port and Device Telemetry Entities"]
    l4 -- Epic --> e8["Port Enable Control"]
    l4 -- Epic --> e9["Maintenance Actions"]
    l4 -- Epic --> e10["Automation Events"]
    l5 -- Epic --> e11["Simulated Device and Test Suite"]
    l5 -- Epic --> e12["Marketplace Release and Operations"]
```

Each Logical Functional Area is one Area Path of the Architecture Stack and each Epic node is an Epic of that stack. The areas follow the user workflow from setup through use to release.

### Domain Models

```mermaid
erDiagram
    "Switch Entry" ||--|| "Credential Set" : "stores encrypted"
    "Credential Set" }o--|| "Encryption Key" : "protected by"
    "Switch Entry" ||--|| "Switch Device" : "represents"
    "Switch Device" }o--o| "Area" : "placed in"
    "Switch Device" ||--|{ "Port" : "has"
    "Port" ||--|| "Port Configuration" : "has"
    "Port" ||--|| "Port Link Status" : "reports"
    "Port" ||--|| "Traffic Counters" : "counts"
    "Switch Entry" ||--o{ "Snapshot" : "refreshes into"
    "Snapshot" ||--o{ "Port Event" : "derives"
    "Switch Device" ||--o{ "Device Event" : "raises"
```

| Entity             | Definition                                                                                             |
| ------------------ | ------------------------------------------------------------------------------------------------------ |
| Switch Entry       | One configured connection to one switch, identified by the switch MAC address                          |
| Credential Set     | Host, port, user name, password and TLS options of an entry; the secret parts are stored as ciphertext |
| Encryption Key     | Key held in the private key store that protects credential sets                                        |
| Switch Device      | The Home Assistant device that represents the physical switch, with firmware, hardware and serial      |
| Area               | A Home Assistant room or zone chosen in the setup flow                                                 |
| Port               | One physical copper port of the switch, numbered from 1                                                |
| Port Configuration | Admin state, configured speed, duplex mode and flow control of a port                                  |
| Port Link Status   | Live link state, negotiated speed, duplex and flow control of a port                                   |
| Traffic Counters   | Cumulative transmitted and received bytes and packets of a port                                        |
| Snapshot           | The immutable result of one refresh shared by all entities                                             |
| Port Event         | A link or admin-state change between two snapshots                                                     |
| Device Event       | An unreachable, recovered, rebooted or authentication-failed condition of the switch                   |

### Information Architecture

```mermaid
flowchart TD
    h(["Settings"]) --> m1["Marketplace"]
    h --> m2["Devices and services"]
    h --> m3["Repairs"]
    m1 --> m1a["HiSource Managed Switches page"]
    m2 --> i1["HiSource Managed Switches"]
    i1 --> i2["Add switch"]
    i1 --> i3["Switch entry"]
    i3 --> d1["Configure options"]
    i3 --> d2["Reconfigure"]
    i3 --> d3["Delete"]
    i3 --> d4["Switch device page"]
    d4 --> e1["Port switches"]
    d4 --> e2["Sensors and diagnostics"]
    d4 --> e3["Buttons"]
    d4 --> e4["Events and logbook"]
    m3 --> r1["Certificate verification disabled"]
```

The structure follows Home Assistant's own navigation, so users find the integration where they find every other one. Depth is at most four steps from Settings to a device control.

### User Interface Flow Diagram

```mermaid
flowchart LR
    s(["Start"]) --> a["Marketplace install"]
    a --> b["Add switch form"]
    b --> c{"Validation passes?"}
    c -- No --> f["Show specific error"]
    f --> b
    c -- Yes --> d["Area dropdown"]
    d --> g["Create entry and device"]
    g --> h["Device page"]
    h --> j{"Add another switch?"}
    j -- Yes --> b
    j -- No --> z(["End"])
```

```mermaid
flowchart LR
    s2(["Start"]) --> r1{"Authentication error?"}
    r1 -- Yes --> r2["Repair prompt"]
    r2 --> r3["Reauthentication form"]
    r3 --> r4{"Login ok?"}
    r4 -- No --> r3
    r4 -- Yes --> r5["Entry reloads"]
    r1 -- No --> r6["Reconfigure form"]
    r6 --> r7{"Same MAC address?"}
    r7 -- No --> r8["Abort with message"]
    r7 -- Yes --> r5
    r5 --> z2(["End"])
    r8 --> z2
```

Usability risks the flows reveal: the user must understand the certificate-verification toggle before the first validation, and a failure loop needs error text that names the field to fix. Validation takes several seconds on a slow device, so the form must show progress.

## Product Constraints & Dependencies

The items below affect multiple Epics or the whole product; Epic-specific limits appear in the Epic descriptions.

### Business & Operational Constraints

| Constraint                                    | Type          | Impact                                   | Source                      |
| --------------------------------------------- | ------------- | ---------------------------------------- | --------------------------- |
| No budget or revenue; open-source MIT project | Budget        | Volunteer effort; scope must stay small  | `pyproject.toml`, `LICENSE` |
| General availability target 2027-03-31        | Timeline      | Phases the roadmap                       | Assumption A11              |
| One maintainer in the code owner file         | Resources     | Review capacity limits cadence           | `manifest.json`             |
| One reference device only                     | Resources     | Firmware and model differences untested  | E17                         |
| No real switch in continuous integration      | Operational   | Simulated device is the main test target | E17                         |
| Support through GitHub issues, best effort    | Support hours | No service level                         | Assumption A14              |
| Maintenance windows chosen by the user        | Operational   | Reboot never automatic by default        | E17                         |

> Assumption A11: Roadmap dates are proposed by this document from today's date (2026-12-01) and the author must confirm them.

### Ecosystem & System Dependencies

| Dependency                                                                        | Type         | Owner                      | Criticality | Risk                                                   | Mitigation                                                |
| --------------------------------------------------------------------------------- | ------------ | -------------------------- | ----------- | ------------------------------------------------------ | --------------------------------------------------------- |
| Home Assistant Core 2026.11.x (2026.11.3 and Python 3.14.10 on the test instance) | Platform     | Open Home Foundation       | High        | Breaking changes each monthly release                  | Pin minimum version in `hacs.json`; run tests per release |
| Built-in Marketplace                                                              | Distribution | Open Home Foundation       | High        | Custom items are unsupported by the platform team (E1) | Follow publishing rules (E5); document risks              |
| Python 3.14                                                                       | Runtime      | Python Software Foundation | High        | Host decides version                                   | Match the host                                            |
| HTTP client (aiohttp)                                                             | Library      | aio-libs                   | High        | Verification and cookie-jar behaviour (E8)             | Test TLS and cookie handling in the simulator             |
| Encryption library (cryptography)                                                 | Library      | PyCA                       | High        | Algorithm or API change                                | One decision point for algorithm policy; pin version (E7) |
| Client library `hisource_s21`                                                     | Library      | Project                    | High        | Must be on a package index                             | Assumption A8                                             |
| HiSource S21-5G firmware V2.0.1_20250416                                          | Device       | HiSource                   | High        | Plain HTTP, serialised requests, session limit (E17)   | Serialise, log out, isolate network                       |
| Management network                                                                | Network      | User                       | Medium      | Cleartext traffic                                      | Document an isolated management VLAN (E17)                |
| Home Assistant MCP server for development                                         | Tooling      | Project                    | Low         | Optional                                               | Used for catalog and version checks only                  |

### Design & User Experience Constraints

- The product ships no custom frontend; all screens are platform forms, device pages and the area selector, so platform design rules and accessibility apply.
- The accessibility target is WCAG 2.2 level AA for every text and label the product supplies (E10); conformance of the platform's own screens is inherited.
- All user-facing text comes from translation keys; names follow the 2026.11 naming rule (E1).
- Forms ask only for needed fields (the certificate toggle appears only when SSL is on), consistent with the 2026.11 form guidance (E1).
- Brand assets are supplied in the repository for the Marketplace (E5).
- The disruptive action (Reboot) is administrator only, audit logged and clearly labelled; Purge counters does not interrupt the switch.

### Regulatory and Compliance Requirements

This section is not legal advice; counsel must confirm applicability.

| Regulation or standard                                | Jurisdiction      | Applicability reason                                                                       | Obligation                                                                                     | Product implication                                                                                                                |
| ----------------------------------------------------- | ----------------- | ------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| GDPR, Regulation (EU) 2016/679, Article 2(2)(c) (E12) | EU                | The product processes network identifiers (IP, MAC, serial) on the user's own installation | Exemption for purely personal or household activity, construed narrowly                        | Typical home use is outside scope; a small office user may be a controller; keep data local, redact diagnostics, send no telemetry |
| Cyber Resilience Act, Regulation (EU) 2024/2847 (E13) | EU                | The product is free open-source software                                                   | Lighter regime for non-commercial stewards, with reporting duties from 2027-12-11 for stewards | Publish a security policy, accept vulnerability reports, watch whether the project becomes a steward                               |
| WCAG 2.2 (E10)                                        | International     | Product text inside the platform's screens                                                 | Level AA target                                                                                | Clear labels, error text and translation keys                                                                                      |
| OWASP ASVS (E9)                                       | International     | Credential storage and TLS                                                                 | Secrets stored outside source with access control                                              | Key store separate from data; no secrets in repository                                                                             |
| NIST CSF 2.0 (E19)                                    | US, international | Risk framing                                                                               | Govern, identify, protect, detect, respond, recover                                            | Maps to security requirements and operations                                                                                       |
| ISO/IEC 27001:2022 and 27002:2022                     | International     | Control baseline                                                                           | Cryptographic and access controls                                                              | Used as a reference baseline; no certification sought                                                                              |
| TLS 1.3, RFC 9846 (E11)                               | Internet          | Transport for the optional HTTPS                                                           | Current protocol version                                                                       | Minimum TLS 1.2 with 1.3 preferred (Decision A5)                                                                                   |

No certification is sought. Marketplace terms and the licence (MIT) apply to distribution.

## Product Quality Attributes

These attributes describe how well the product performs its functions and are structured on the characteristics of ISO/IEC 25010:2023 (E20): performance efficiency, reliability, security, usability, maintainability, compatibility, portability and functional suitability. The requirement qualities follow ISO/IEC/IEEE 29148:2018 (E21): each statement is necessary, unambiguous, verifiable and traceable. Numeric targets are proposals under Assumption A14.

### Performance & Responsiveness

| ID          | Requirement                                                                                                                  | Condition                                     |
| ----------- | ---------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------- |
| PRQ-PERF-01 | No blocking input or output on the event loop; every event-loop callback finishes in under 100 ms                            | Test run with development mode on             |
| PRQ-PERF-02 | The 95th percentile refresh duration is under 50 percent of the refresh interval                                             | Simulated device with 1 to 3 second responses |
| PRQ-PERF-03 | Entity states publish within one event-loop turn of a completed refresh                                                      | Single awaited refresh in tests               |
| PRQ-PERF-04 | A port toggle is confirmed within 5 seconds                                                                                  | Simulated device                              |
| PRQ-PERF-05 | Setup completes within platform time limits, including a delayed device                                                      | Setup test with a 5 second delay              |
| PRQ-PERF-06 | Memory stays bounded; no unbounded caches                                                                                    | Soak test of 24 hours of simulated refreshes  |
| PRQ-PERF-07 | Request count per refresh is at most 3 sequential core requests, plus at most one slow-tier page (identity or System Config) | Request log in tests                          |

### Reliability & Availability

- Availability objective: entities report the true device state or `unavailable`; they never report a false off state because of a parse or network failure (PRQ-CLI-04, PRQ-MON-04).
- Error-rate target: 99.5 percent of refreshes succeed against the simulated device without injected faults.
- Recovery: after the device returns, entities recover within two refresh intervals; recovery from a reboot needs no user action.
- No retry loops with bad credentials; at most one login retry per request (PRQ-CLI-03).
- Backup and recovery: no extra database; platform backups include entries and the key store; restoring both restores the switch; reinstalling the previous release completes in under 1 hour (PRQ-REL-04). Business continuity practice is informed by ISO 22301.
- Unload leaves no background work and logs out of the switch.

### Security & Data Protection

| ID          | Requirement                                                                                                                                                     | Standard link                                                                   |
| ----------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| PRQ-SECQ-01 | All entered connection data is encrypted before storage, with keys held apart (PRQ-SEC-01, PRQ-SEC-02)                                                          | OWASP ASVS secrets management (E9); SR-001, SR-020 of the security architecture |
| PRQ-SECQ-02 | No secret in logs, errors, diagnostics, URLs, tests or samples                                                                                                  | NIST CSF 2.0 Protect (E19)                                                      |
| PRQ-SECQ-03 | TLS with certificate verification on by default; a bypass is per entry, flagged by a repair issue (PRQ-TLS-03)                                                  | RFC 9846 (E11)                                                                  |
| PRQ-SECQ-04 | Authentication errors never loop; no brute-force retry                                                                                                          | OWASP ASVS authentication                                                       |
| PRQ-SECQ-05 | Administrator-only configuration, key rotation and dangerous actions; port and path inputs validated                                                            | Least privilege                                                                 |
| PRQ-SECQ-06 | Security events (setup, authentication failure, key rotation, certificate bypass) are logged with event, outcome and entry identifier only                      | ISO/IEC 27001:2022 logging controls                                             |
| PRQ-SECQ-07 | Dependency scanning, software bill of materials and a published security policy                                                                                 | CRA steward guidance (E13)                                                      |
| PRQ-SECQ-08 | The device's own weaknesses (cleartext HTTP, state-changing GET requests, script-readable cookie) are documented with a recommended isolated management network | Device facts (E17)                                                              |

Data classes: credentials and keys are restricted; address, MAC and serial are confidential; port and counter values are internal.

### Usability & Accessibility

- Learnability: a new user adds a switch without documentation; target a System Usability Scale score of at least 80 for the setup flow in moderated tests, and first-attempt success of at least 90 percent (UO-1).
- Every error message names the field to correct and the action to take.
- Accessibility: WCAG 2.2 level AA for supplied text and labels (E10); keyboard operation and screen-reader support come from the platform's forms; no information is conveyed by colour alone in supplied icons; EN 301 549 and the European Accessibility Act are the legal context for the platform, not separately certified here.
- Dangerous actions require confirmation in the platform UI.

### Maintainability & Supportability

- Layered code with import rules checked by an architecture test; static typing in strict mode and a linter with zero findings.
- Diagnostics download is redacted (PRQ-SEC-05) and contains the firmware string, port count, last refresh duration and error classes.
- Debug logging shows request duration, never bodies with secrets.
- Documentation: README, setup guide, troubleshooting (session limit, certificate errors, password length), security notes and a changelog.
- The client library has a stable public interface and its own tests; fixtures from the real unit are redacted.
- Release cadence: patch releases within 2 weeks of a Home Assistant release that breaks the integration; semantic versioning.

### Scalability & Extensibility

- Scale: one entry per switch; ten switches on one instance remain within the request budget because each switch has its own serialised coordinator and no shared lock.
- Growth: support for sibling models through feature detection (port count, PoE data present) rather than model names; PoE and optical module data are added only after verification on a unit.
- Extensibility: new entity platforms read from the shared snapshot without device access; the client library is separate so other tools can reuse it.
- Out of scope for scale: no public HTTP interface, no separate database.

### Internationalization and Localization

- English is the source language; all text uses translation keys so that community translations can be added and each locale file is validated for matching keys.
- Locale tags follow BCP 47; numbers, dates and byte sizes are formatted by the platform for the user's locale; unit conversions use the platform's data-size device class.
- Text direction and plural rules are handled by the platform's translation system.
- Regional regulatory differences are limited to the privacy position in the regulatory section; no region-specific behaviour exists in code.

> Assumption A18: Only English ships in 0.1.0 to 1.0.0; other languages follow community contributions.

## Product Roadmap & Release Plan

```mermaid
timeline
    title Product Roadmap
    section Q4 2026
        Version 0.1.0 : Guided Switch Setup, Encrypted Credential Vault, Session and Request Management
    section Q1 2027
        Version 0.2.0 : Periodic Data Refresh, Port and Device Telemetry Entities
        Version 0.3.0 : Port Enable Control, Maintenance Actions, Automation Events
        Version 1.0.0 : Switch Reconfiguration and Removal, Transport Security and Certificate Policy, Marketplace Release and Operations
    section Q2 2027
        Version 1.1.0 : Speed and duplex selection, repair guidance
    section Q3 2027
        Version 1.2.0 : Feature detection for sibling models
```

The timeline shows three early releases that build the secure foundation, read-only monitoring and control, then general availability in Q1 2027, followed by two enhancement releases. The simulated device and test suite epic runs continuously through every release.

| Release | Epics                                                                                                             | Priority basis (WSJF: value plus time criticality plus risk reduction, divided by size; relative 1 to 10) | Release assumptions                                                         |
| ------- | ----------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| 0.1.0   | Guided Switch Setup, Encrypted Credential Vault, Session and Request Management                                   | (8+8+9)/5 = 5.0                                                                                           | Fixtures and open items 1 to 3 of the interaction instructions closed first |
| 0.2.0   | Periodic Data Refresh, Port and Device Telemetry Entities                                                         | (8+5+5)/4 = 4.5                                                                                           | Read-only; no writes                                                        |
| 0.3.0   | Port Enable Control, Maintenance Actions, Automation Events                                                       | (9+5+7)/5 = 4.2                                                                                           | Lab-unit hardware test passes; reboot disabled by default                   |
| 1.0.0   | Switch Reconfiguration and Removal, Transport Security and Certificate Policy, Marketplace Release and Operations | (7+9+8)/6 = 4.0                                                                                           | 7-day early-adopter period; Marketplace acceptance (Assumption A13)         |
| 1.1.0   | Speed and duplex selection                                                                                        | (4+2+3)/3 = 3.0                                                                                           | Write encoding verified on a spare port (E17)                               |
| 1.2.0   | Feature detection for sibling models                                                                              | (5+3+4)/5 = 2.4                                                                                           | At least one more model unit available                                      |

> Assumption A11: Quarters and WSJF scores are proposals by this document; scores are relative estimates, not measured data.

## Appendices

The appendices define terms, list the references and summarise the supporting evidence and open assumptions.

### Appendix A: Glossary

| Term             | Definition                                                                                |
| ---------------- | ----------------------------------------------------------------------------------------- |
| AN8855           | The Airoha switch system-on-chip reported by the S21-5G                                   |
| Area             | A Home Assistant room or zone to which a device is assigned                               |
| Area Path        | A group of related Epics for one strategic theme                                          |
| ASVS             | Application Security Verification Standard of OWASP                                       |
| Config entry     | The stored configuration of one integration instance, here one switch                     |
| Config flow      | The platform's popup-driven setup procedure                                               |
| Coordinator      | The platform helper that polls a device on a fixed interval and shares one result         |
| CRA              | Cyber Resilience Act of the European Union                                                |
| Epic             | A large body of work realised by features, defined with a Business Outcome Hypothesis     |
| Fernet           | Symmetric authenticated encryption format of the cryptography library                     |
| GDPR             | General Data Protection Regulation of the European Union                                  |
| HACS             | Home Assistant Community Store; the basis of the built-in Marketplace since 2026.11       |
| Marketplace      | The built-in store for community integrations, cards and themes in Home Assistant 2026.11 |
| MAC address      | Hardware address of the switch, used as the entry unique identifier                       |
| MQTT             | Message-queue protocol used by the switch's Cloud Connection feature, which stays off     |
| Protected port   | A port that HA is not allowed to disable, usually the uplink                              |
| Reauthentication | The flow that asks for a new password when the stored one fails                           |
| SAFe             | Scaled Agile Framework                                                                    |
| SOM, SAM, TAM    | Serviceable obtainable, serviceable available and total addressable market                |
| Stub             | The 322-byte page the switch returns when no valid session exists                         |
| TLS              | Transport Layer Security                                                                  |
| WCAG             | Web Content Accessibility Guidelines                                                      |
| WSJF             | Weighted shortest job first prioritisation                                                |

### Appendix B: Reference Documents

All web pages were accessed on 2026-12-01. Internal documents are in this repository.

| ID  | Title                                                                                                                                                                          | Publisher                              | Year | URL                                                                                                                                                                                                                                                                                 |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | -------------------------------------- | ---- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| E1  | 2026.11: A lot in store! (release notes)                                                                                                                                       | Home Assistant                         | 2026 | https://www.home-assistant.io/blog/2026/11/04/release-202611/                                                                                                                                                                                                                       |
| E2  | Config flow; reauthentication rule; reconfiguration rule                                                                                                                       | Home Assistant developer documentation | 2026 | https://developers.home-assistant.io/docs/core/integration/config_flow ; https://developers.home-assistant.io/docs/core/integration-quality-scale/rules/reauthentication-flow ; https://developers.home-assistant.io/docs/core/integration-quality-scale/rules/reconfiguration-flow |
| E3  | Integration quality scale                                                                                                                                                      | Home Assistant developer documentation | 2026 | https://developers.home-assistant.io/docs/core/integration-quality-scale/                                                                                                                                                                                                           |
| E4  | Event entity                                                                                                                                                                   | Home Assistant developer documentation | 2026 | https://developers.home-assistant.io/docs/core/entity/event                                                                                                                                                                                                                         |
| E5  | Publish an integration                                                                                                                                                         | HACS                                   | 2026 | https://hacs.xyz/docs/publish/integration                                                                                                                                                                                                                                           |
| E6  | Creating an integration manifest                                                                                                                                               | Home Assistant developer documentation | 2026 | https://developers.home-assistant.io/docs/creating_integration_manifest                                                                                                                                                                                                             |
| E7  | Fernet (symmetric encryption)                                                                                                                                                  | Python Cryptographic Authority         | 2026 | https://cryptography.io/en/48.0.0/_sources/fernet.rst.txt                                                                                                                                                                                                                           |
| E8  | Advanced client usage (SSL contexts)                                                                                                                                           | aiohttp project                        | 2026 | https://aiohttp.readthedocs.io/en/latest/client_advanced.html                                                                                                                                                                                                                       |
| E9  | OWASP Application Security Verification Standard; Secrets Management Cheat Sheet                                                                                               | OWASP                                  | 2025 | https://owasp.org/asvs ; https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html                                                                                                                                                                         |
| E10 | Web Content Accessibility Guidelines (WCAG) 2.2                                                                                                                                | W3C                                    | 2023 | https://www.w3.org/TR/2023/REC-WCAG22-20231005/                                                                                                                                                                                                                                     |
| E11 | RFC 9846, The Transport Layer Security (TLS) Protocol Version 1.3                                                                                                              | IETF                                   | 2026 | https://www.rfc-editor.org/rfc/rfc9846.html                                                                                                                                                                                                                                         |
| E12 | What is the household exemption?                                                                                                                                               | Data Protection Commission (Ireland)   | 2026 | https://dataprotection.ie/en/faqs/general/what-household-exemption                                                                                                                                                                                                                  |
| E13 | Cyber Resilience Act and open source                                                                                                                                           | European Commission                    | 2026 | https://digital-strategy.ec.europa.eu/en/policies/cra-open-source                                                                                                                                                                                                                   |
| E14 | The first of many: Our 2025 Annual Report; Home Assistant analytics                                                                                                            | Open Home Foundation; Home Assistant   | 2026 | https://www.openhomefoundation.org/blog/the-first-of-many-our-2025-annual-report/ ; https://analytics.home-assistant.io/                                                                                                                                                            |
| E15 | UniFi Network; TP-Link Omada integrations                                                                                                                                      | Home Assistant                         | 2026 | https://www.home-assistant.io/integrations/unifi ; https://home-assistant.io/integrations/tplink_omada                                                                                                                                                                              |
| E16 | Fetching data (DataUpdateCoordinator)                                                                                                                                          | Home Assistant developer documentation | 2026 | https://developers.home-assistant.io/docs/integration_fetching_data/                                                                                                                                                                                                                |
| E17 | Internal: switch interaction instructions, discovery notes, technical implementation, coding, technical requirements, security architecture and layer architecture documents   | Project                                | 2026 | Files in `docs/`                                                                                                                                                                                                                                                                    |
| E18 | Home Assistant MCP server system information (core 2026.11.3, Python 3.14.10, Home Assistant OS 18.4)                                                                          | Project test instance                  | 2026 | Local tool result of 2026-12-01                                                                                                                                                                                                                                                     |
| E19 | The NIST Cybersecurity Framework (CSF) 2.0, NIST CSWP 29                                                                                                                       | NIST                                   | 2024 | https://csrc.nist.gov/pubs/cswp/29/the-nist-cybersecurity-framework-csf-20/final                                                                                                                                                                                                    |
| E20 | ISO/IEC 25010:2023 product quality model                                                                                                                                       | ISO, IEC                               | 2023 | https://www.iso.org/standard/78176.html                                                                                                                                                                                                                                             |
| E21 | ISO/IEC/IEEE 29148:2018 requirements engineering                                                                                                                               | ISO, IEC, IEEE                         | 2018 | https://ieeexplore.ieee.org/document/8559686                                                                                                                                                                                                                                        |
| E22 | The DeviceEntry.suggested_area attribute is deprecated and will be removed (2025-08-01); Devices are restricted to a single config entry and at most one subentry (2026-07-21) | Home Assistant developer documentation | 2026 | https://developers.home-assistant.io/blog/2025/08/01/suggested-area-removed-from-deviceentry ; https://developers.home-assistant.io/blog/2026/07/21/device-registry-single-config-entry                                                                                             |
| E23 | Config entry data storage discussions (WTH 2025 thread on plain-text passwords in the config entries file)                                                                     | Home Assistant community forum         | 2025 | https://community.home-assistant.io/t/wth-2025-a-secret-is-secret-why-are-passwords-in-plain-text-in-the-config-entries-file/809838                                                                                                                                                 |

### Appendix C: Supporting Research & Data

| Evidence ID | Source                        | Finding                                                                                          | Date       | Confidence        | Section supported                      |
| ----------- | ----------------------------- | ------------------------------------------------------------------------------------------------ | ---------- | ----------------- | -------------------------------------- |
| E1          | Release notes 2026.11         | HACS is the built-in Marketplace; custom items are unsupported; naming rule changed              | 2026-11-04 | High              | Executive Summary, Constraints, Design |
| E2          | Config flow and quality rules | Reauthentication and reconfiguration flows are expected; reconfigure must not change the account | 2026       | High              | Onboarding Area Path                   |
| E3          | Quality scale                 | Tiers build on each other; custom integrations are not graded                                    | 2026       | High              | Strategy, Business Objectives          |
| E4          | Event entity docs             | Integrations fire events through the entity; only declared types allowed                         | 2026       | High              | Automation Events                      |
| E5          | HACS publishing docs          | Manifest keys, `hacs.json` and brand assets required                                             | 2026       | Medium            | Release Epic                           |
| E7          | Fernet documentation          | Authenticated encryption with rotation support through multiple keys                             | 2026       | High              | Credential Vault                       |
| E8          | aiohttp documentation         | TLS behaviour is set by a security context; verification can be disabled explicitly              | 2026       | Medium            | Transport Epic                         |
| E10         | WCAG 2.2                      | Recommendation of 2023-10-05; level AA is the usual target                                       | 2023       | High              | Usability                              |
| E11         | RFC 9846                      | Current TLS 1.3 specification, obsoletes RFC 8446                                                | 2026-07    | High              | Security                               |
| E12         | Irish regulator FAQ           | Household exemption is narrow                                                                    | 2026       | Medium            | Regulatory                             |
| E13         | European Commission page      | Stewards have a lighter regime; reporting from 2027-12-11 per secondary summaries                | 2026       | Medium            | Regulatory                             |
| E14         | Annual report; analytics      | More than 2 million installations; about 661,000 opt-in                                          | 2026       | Medium            | Market                                 |
| E15         | Integration pages             | Controller-based vendors have integrations; none for HiSource                                    | 2026       | Medium            | Value Proposition                      |
| E17         | Internal documents            | Device is HTTP-only, serialised, session-limited; write quirks verified on one unit              | 2026-12-01 | Medium (one unit) | All                                    |
| E18         | MCP server                    | Test instance meets the target platform; catalog search for "hisource" returned no integration   | 2026-12-01 | High              | Dependencies, Executive Summary        |
| E22         | Developer blog posts          | Read `area_id`, never `suggested_area`; one config entry per device from 2026.8                  | 2025-2026  | High              | Guided Switch Setup (Decision A9)      |
| E23         | Community forum thread        | Users report config entry credentials stored in readable form; no platform encryption guidance   | 2025       | Low (Tier 4)      | Encrypted Credential Vault (A17)       |

**Method limits.** The research was refreshed on 2026-12-01 with web search, full-page fetches of the Home Assistant release notes, quality scale, event entity, config flow, device registry and HACS publishing pages, the European Commission CRA page, library documentation lookup and the Home Assistant MCP server. The aiohttp advice that a context trusting the switch certificate is safer than disabling verification (E8) comes from search results and community examples, so the implementation must re-check it against the pinned aiohttp version. Earlier research used web search and page snippets for standards and regulation; paid standards (ISO/IEC 25010, ISO/IEC/IEEE 29148) were confirmed by publisher abstracts only and need a licensed copy for clause-level confirmation; ISO/IEC 27001, 27002 and 22301 were named from the skill's standards catalogue and not re-verified online in this session. No primary user research exists. No source gives HiSource market size. Search results disagree on some details (CRA fine and reporting wording; TLS stream label), which counsel and the author should confirm.

**Open assumptions.**

- A1: "Velop" in the original brief is treated as a copy error and means the HiSource switch.
- A2: A user name field with default `admin` is shown, because the switch login has a user name field and the brief names only the admin password.
- A3 (decided): Default refresh 30 seconds, range 10 to 600 seconds; interaction instructions aligned, generic implementation instructions left unchanged.
- A4 (decided): Manifest integration type stays `device`; interaction instructions aligned.
- A5 (decided): Minimum TLS 1.2 with 1.3 preferred; HTTPS untested on real hardware, covered by the simulated device.
- A6: Host, port and user name are encrypted along with the password.
- A7: "All endpoints" excludes Cloud Connection and dangerous pages.
- A8: Client library published on a package index and pinned.
- A9 (decided): Area is applied through the device registry `area_id`; `suggested_area` is not used (E22).
- A10: Bronze and Silver quality scale rules are the minimum target.
- A11: Roadmap dates and WSJF scores are proposals.
- A12: SAM and SOM are unknown.
- A13: Marketplace default-list acceptance is not guaranteed.
- A14: Numeric quality targets are proposals.
- A15: Event latency is at most one refresh interval.
- A16: Reboot cannot be triggered while the switch is unreachable.
- A17: "Encrypted like the switch login" is read as the platform's level of care; the key store shares the host with the data.
- A18: Only English ships until 1.0.0.

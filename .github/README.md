# Cable Modem Monitor for Home Assistant

<!-- Versions & Install -->
[![GitHub Release](https://img.shields.io/github/v/release/solentlabs/cable_modem_monitor?include_prereleases)](https://github.com/solentlabs/cable_modem_monitor/releases)
[![Core](https://img.shields.io/badge/core-PyPI-3775A9?logo=pypi&logoColor=white)](https://pypi.org/project/solentlabs-cable-modem-monitor-core/#history)
[![Catalog](https://img.shields.io/badge/catalog-PyPI-3775A9?logo=pypi&logoColor=white)](https://pypi.org/project/solentlabs-cable-modem-monitor-catalog/#history)
[![HA analytics installs](https://img.shields.io/badge/dynamic/json?color=41BDF5&logo=home-assistant&label=HA%20analytics&suffix=%20installs&cacheSeconds=15600&url=https://analytics.home-assistant.io/custom_integrations.json&query=$.cable_modem_monitor.total)](https://analytics.home-assistant.io/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

<!-- Build Status -->
[![GitHub Actions](https://github.com/solentlabs/cable_modem_monitor/actions/workflows/tests.yml/badge.svg)](https://github.com/solentlabs/cable_modem_monitor/actions/workflows/tests.yml)
[![CodeQL](https://github.com/solentlabs/cable_modem_monitor/actions/workflows/codeql.yml/badge.svg)](https://github.com/solentlabs/cable_modem_monitor/actions/workflows/codeql.yml)

<!-- Meta -->
[![AI Assisted](https://img.shields.io/badge/AI-Claude%20Assisted-5A67D8.svg)](https://claude.ai)
[![Supported Modems](https://img.shields.io/badge/Supported%20Modems-View%20Catalog-blue.svg)](#supported-modems)

A Home Assistant integration for DOCSIS cable modems. It records every channel's power, signal to noise and error counts over time, and flags when the modem stops responding, so you have a history to check when the connection acts up.

> **⭐ If you find this integration useful, please star this repo!**
> It helps others find the project.

<!-- markdownlint-disable MD033 -->
<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/dashboard-screenshot-dark.png">
  <img src="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/dashboard-screenshot.png" alt="Cable Modem Health Dashboard" width="500">
</picture>
</p>
<!-- markdownlint-enable MD033 -->

> **🤖 AI-Assisted Development**: This project uses AI-assisted development (Claude) to accelerate implementation while maintaining human oversight for architecture and community decisions.

## What it does

- **Per-channel signal quality.** Power (dBmV), SNR, and frequency for every downstream and upstream channel.
- **Error tracking.** Corrected and uncorrected error counts, plus per-minute error rates.
- **Connection health.** One status sensor combining connection, health and DOCSIS lock, plus last boot time and reboot detection.
- **Health probes.** TCP latency, plus ping and HTTP latency where the modem answers them, on a separate cadence from the full data poll.
- **Remote restart.** Reboot the modem from a Home Assistant button, where the modem supports it.
- **Dashboards and automations.** A dashboard card configured in a form, plus [ready-made examples](../docs/EXAMPLES.md).
- **Local-only.** No cloud, no telemetry. Credentials stay in the Home Assistant config entry; the integration sends them only to the modem.

### Screenshots

<!-- markdownlint-disable MD033 -->
<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/downstream-power-levels-dark.png">
  <img src="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/downstream-power-levels.png" alt="Downstream Power Levels" width="500">
</picture><br>
<em>Real-time power level monitoring across all downstream channels</em>
</p>
<!-- markdownlint-enable MD033 -->

<!-- markdownlint-disable MD033 -->
<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/signal-to-noise-ratio-dark.png">
  <img src="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/signal-to-noise-ratio.png" alt="Signal-to-Noise Ratio" width="500">
</picture><br>
<em>SNR tracking helps identify signal quality issues before they cause problems</em>
</p>
<!-- markdownlint-enable MD033 -->

<!-- markdownlint-disable MD033 -->
<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/latency-dark.png">
  <img src="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/latency.png" alt="Modem Latency Monitoring" width="500">
</picture><br>
<em>Latency monitoring for real-time health assessment: TCP always, ping and HTTP where the modem answers them</em>
</p>
<!-- markdownlint-enable MD033 -->

<!-- markdownlint-disable MD033 -->
<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/corrected-errors-dark.png">
  <img src="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/corrected-errors.png" alt="Corrected Errors" width="500">
</picture><br>
<em>Track corrected errors over time to spot developing line issues</em>
</p>
<!-- markdownlint-enable MD033 -->

## Supported Modems

Modems from ARRIS, CommScope, Compal, Hitron, Motorola, Netgear, Sagemcom, SDMC, Sercomm, Technicolor and Ubee, including ISP-branded boxes such as Virgin Media and Xfinity. Compatibility varies with firmware and ISP customization.

> **[View the Supported Modems List](../packages/cable_modem_monitor_catalog/README.md#supported-modems)** - Complete list with DOCSIS versions, ISP compatibility, verification status, and model timelines.

**Modem not listed?** Use [har-capture](https://github.com/solentlabs/har-capture) to record your modem's web interface, then [file a request](../docs/MODEM_REQUEST.md). **Close but not working?** [Custom config](../docs/CUSTOM_CONFIG.md) lets you edit its config and test it, during setup or later from Configure. **Listed as ⏳ Awaiting?** [Report it working](https://github.com/solentlabs/cable_modem_monitor/issues/new?template=modem_verification.yml) to help verify support.

## Installation

Open **Settings → Marketplace** in Home Assistant 2026.11 or later, search for **"Cable Modem Monitor"** and click **Install**. On earlier versions, install it from HACS.

The [User Guide](../docs/USER_GUIDE.md) covers HACS, [NixOS](../docs/USER_GUIDE.md#nixos), beta releases, setup, every sensor, and removal.

## Documentation

- [User Guide](../docs/USER_GUIDE.md): installation, setup, options, sensors, services, removal and known limitations
- [Troubleshooting Guide](../docs/TROUBLESHOOTING.md): connection problems, missing sensors, duplicate entities
- [Examples Guide](../docs/EXAMPLES.md): dashboard and automation examples
- [Changelog](../CHANGELOG.md): what changed in each release

## Quality Scale

Home Assistant grades only its built-in integrations against its [Integration Quality Scale](https://contributors.home-assistant.io/core/quality-scale/). This is a self-assessment against the same rules; each rule's status and evidence is in [quality_scale.yaml](../custom_components/cable_modem_monitor/quality_scale.yaml). A tier is reached when all of its rules and every rule below it are met.

<!-- BEGIN GENERATED: quality-scale (from custom_components/cable_modem_monitor/quality_scale.yaml; run scripts/generate_quality_scale_table.py) -->
| Tier | Rules met | Open rules |
| ---- | --------- | ---------- |
| 🥉 Bronze | 19 / 20 | [`appropriate-polling`](https://contributors.home-assistant.io/core/quality-scale/appropriate-polling/) |
| 🥈 Silver | 7 / 10 | [`entity-unavailable`](https://contributors.home-assistant.io/core/quality-scale/entity-unavailable/), [`log-when-unavailable`](https://contributors.home-assistant.io/core/quality-scale/log-when-unavailable/), [`test-coverage`](https://contributors.home-assistant.io/core/quality-scale/test-coverage/) |
| 🥇 Gold | 14 / 21 | [`discovery`](https://contributors.home-assistant.io/core/quality-scale/discovery/), [`discovery-update-info`](https://contributors.home-assistant.io/core/quality-scale/discovery-update-info/), [`entity-device-class`](https://contributors.home-assistant.io/core/quality-scale/entity-device-class/), [`entity-disabled-by-default`](https://contributors.home-assistant.io/core/quality-scale/entity-disabled-by-default/), [`entity-translations`](https://contributors.home-assistant.io/core/quality-scale/entity-translations/), [`icon-translations`](https://contributors.home-assistant.io/core/quality-scale/icon-translations/), [`reconfiguration-flow`](https://contributors.home-assistant.io/core/quality-scale/reconfiguration-flow/) |
| 🏆 Platinum | 0 / 3 | [`async-dependency`](https://contributors.home-assistant.io/core/quality-scale/async-dependency/), [`inject-websession`](https://contributors.home-assistant.io/core/quality-scale/inject-websession/), [`strict-typing`](https://contributors.home-assistant.io/core/quality-scale/strict-typing/) |
<!-- END GENERATED: quality-scale -->

## Contributing

The catalog grows when people with a modem step up: a [modem request](../docs/MODEM_REQUEST.md) is the most useful contribution. With AI access, you can analyze captures and propose catalog entries yourself; see [AI-Assisted Catalog Contribution](../CONTRIBUTING.md#ai-assisted-catalog-contribution).

For code, start with the [Getting Started Guide](../docs/setup/GETTING_STARTED.md) (environment setup, running tests, your first commit), then the [Contributing Guide](../CONTRIBUTING.md) for workflow, code style, and PR guidelines. The code is two runtime pip packages in `packages/` (Core + Catalog) and a thin Home Assistant adapter in `custom_components/`. A third package, **Catalog Tools**, holds the authoring tools (HAR analysis, YAML generation, verification); Home Assistant never installs it. Each modem is a catalog entry of YAML config, with Python only for firmware quirks. See [Project Architecture](../CONTRIBUTING.md#project-architecture).

## Privacy and Security

The integration reads from the modem's local web interface; the only write action is a user-invoked restart. Details, including what the diagnostics file contains and the supported login methods, are in the [User Guide](../docs/USER_GUIDE.md#privacy-and-security). GitHub CodeQL scans every push to the main and release branches, every pull request to main, and weekly, with one custom query that flags HTTP requests without a timeout ([CodeQL Testing Guide](../docs/reference/CODEQL_TESTING_GUIDE.md)). To report a vulnerability, see [SECURITY.md](../SECURITY.md).

## Support

Cable Modem Monitor is maintained by one person, in the evenings, around a day job. What to expect from replies and reviews, and where to ask what, is in [SUPPORT.md](../SUPPORT.md).

- [GitHub Issues](https://github.com/solentlabs/cable_modem_monitor/issues)
- [Home Assistant Community Forum](https://community.home-assistant.io/)

## Related Solent Labs Projects

- [har-capture](https://github.com/solentlabs/har-capture) - Zero-dependency Python library for sanitizing HAR files. Contributors use it to capture a modem's web interface for a modem request without exposing passwords or network credentials.
- [Internet Health Monitor](https://github.com/solentlabs/internet_health_monitor) - Latency, jitter and loss for the gateway and the next two hops, DNS latency, reachability, and optional speed tests with a bufferbloat grade. In beta.

## License

MIT License - see LICENSE file for details. The project's names and logos are not covered by it; see [TRADEMARKS.md](../TRADEMARKS.md).

## Legal & Safety

**⚠️ Disclaimer:**
This integration interacts with the **user-facing diagnostic interface** (LAN side) of your modem. It does not modify boot files, interact with the ISP side (WAN), or bypass any service limits.

Solent Labs™ is not affiliated with Arris, Motorola, Netgear, or any ISP. All product names are trademarks of their respective owners. Use this software at your own risk.

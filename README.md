# Cable Modem Monitor

[![GitHub Release](https://img.shields.io/github/v/release/solentlabs/cable_modem_monitor?include_prereleases)](https://github.com/solentlabs/cable_modem_monitor/releases)
[![HA analytics installs](https://img.shields.io/badge/dynamic/json?color=41BDF5&logo=home-assistant&label=HA%20analytics&suffix=%20installs&cacheSeconds=15600&url=https://analytics.home-assistant.io/custom_integrations.json&query=$.cable_modem_monitor.total)](https://analytics.home-assistant.io/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Supported Modems](https://img.shields.io/badge/Supported%20Modems-View%20Catalog-blue.svg)](https://github.com/solentlabs/cable_modem_monitor/blob/main/packages/cable_modem_monitor_catalog/README.md#supported-modems)

A Home Assistant integration for DOCSIS cable modems. Your modem's status page only shows right now. When the internet drops at 9 pm, the evidence is gone by morning. Cable Modem Monitor keeps watching: it notices when the modem stops answering, and keeps a history of every channel's power, signal to noise and errors, so the bad hour is still there when you go looking.

Reads straight from the modem, nothing leaves your network. Works with ARRIS, Motorola, Netgear, Technicolor and more: [check yours](https://github.com/solentlabs/cable_modem_monitor/blob/main/packages/cable_modem_monitor_catalog/README.md#supported-modems).

> **⭐ If you find this integration useful, please [star it on GitHub](https://github.com/solentlabs/cable_modem_monitor)!**
> It helps others find the project.

## Features

- **Per-channel signal quality.** Power (dBmV), SNR, and frequency for every downstream and upstream channel.
- **Error tracking.** Corrected and uncorrected error counts, plus per-minute error rates.
- **Connection health.** Status, last boot time (shown as time since boot), and reboot detection from counter resets.
- **Health probes.** TCP latency, plus ping and HTTP latency where the modem answers them, on a separate cadence from the full data poll.
- **Remote restart.** Reboot the modem from a Home Assistant button.
- **Local-only.** No cloud, no telemetry. Credentials stay in the Home Assistant config entry; the integration sends them only to the modem.

## Dashboard

![Cable Modem Health Dashboard](https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/dashboard-screenshot-dark.png)

[More screenshots on GitHub](https://github.com/solentlabs/cable_modem_monitor#screenshots)

## Supported modems

Modems from ARRIS, CommScope, Compal, Hitron, Motorola, Netgear, Sagemcom, SDMC, Sercomm, Technicolor and Ubee, including ISP-branded boxes such as Virgin Media and Xfinity. Compatibility varies by firmware and ISP customization.

Check the [catalog of supported modems](https://github.com/solentlabs/cable_modem_monitor/blob/main/packages/cable_modem_monitor_catalog/README.md#supported-modems) before installing. Every supported model is listed with DOCSIS version and verification status.

Modem not listed? [File a request](https://github.com/solentlabs/cable_modem_monitor/blob/main/docs/MODEM_REQUEST.md); the guide walks through the capture.

## Support

Cable Modem Monitor is maintained by one person, in the evenings, around a day job. What to expect from replies and reviews, and where to ask what, is in [SUPPORT.md](https://github.com/solentlabs/cable_modem_monitor/blob/main/SUPPORT.md).

## Setup

1. Open **Settings → Marketplace**, search for "Cable Modem Monitor" and select **Install**. On Home Assistant before 2026.11, install it from HACS instead.
2. If Home Assistant asks for a restart, restart it.
3. Settings → Devices & Services → Add Integration → "Cable Modem Monitor". The setup page may open on its own after the install.
4. Choose **Add modem**, pick your manufacturer (or **Auto-detect**) and model, then enter your modem's IP (usually `192.168.100.1`) and credentials if required.

## Privacy and security

The integration reads from the modem's local web interface; the only write action is a user-invoked restart button. GitHub CodeQL scans every push to the main and release branches, every pull request to main, and weekly.

## Using the integration

- [Sensor reference](https://github.com/solentlabs/cable_modem_monitor#available-sensors) — full list of entities, naming patterns, and what each value means
- [Dashboard and automation examples](https://github.com/solentlabs/cable_modem_monitor/blob/main/docs/EXAMPLES.md) — ready-to-use Lovelace YAML and automation templates
- [Troubleshooting guide](https://github.com/solentlabs/cable_modem_monitor/blob/main/docs/TROUBLESHOOTING.md) — connection problems, missing sensors, duplicate entities
- [Changelog](https://github.com/solentlabs/cable_modem_monitor/blob/main/CHANGELOG.md) — what changed in each release

## Contributing and modem support

- [Modem request guide](https://github.com/solentlabs/cable_modem_monitor/blob/main/docs/MODEM_REQUEST.md) — how to capture the data needed to add your modem
- [Add modem with custom config](https://github.com/solentlabs/cable_modem_monitor/blob/main/docs/CUSTOM_CONFIG.md) — edit your modem's config and test it during setup
- [Contributing guide](https://github.com/solentlabs/cable_modem_monitor/blob/main/CONTRIBUTING.md) — workflow, code style, and PR guidelines
- [Getting started for developers](https://github.com/solentlabs/cable_modem_monitor/blob/main/docs/setup/GETTING_STARTED.md) — environment setup, running tests, first commit

## License

MIT. The project's names and logos are not covered by it; see [TRADEMARKS.md](https://github.com/solentlabs/cable_modem_monitor/blob/main/TRADEMARKS.md).

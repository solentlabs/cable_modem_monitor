# User Guide

Installing, setting up and using Cable Modem Monitor in Home Assistant. For problems, see the [Troubleshooting Guide](TROUBLESHOOTING.md); for dashboards and automations, the [Examples Guide](EXAMPLES.md).

## Contents

- [Installation](#installation): [Marketplace](#marketplace) · [NixOS](#nixos) · [Beta releases](#testing-a-beta-release)
- [Setup](#setup): [Parameters](#setup-parameters) · [Options](#options) · [Login protection](#login-protection)
- [Available Sensors](#available-sensors): [Controls](#controls) · [Services](#services)
- [Reading the Values](#reading-the-values)
- [Removing the Integration](#removing-the-integration)
- [Known Limitations](#known-limitations)
- [Privacy and Security](#privacy-and-security)

## Installation

### Marketplace

The Marketplace is built into Home Assistant 2026.11 and later. On earlier versions, install through [HACS](https://www.hacs.xyz/docs/use/download/download/) instead: open **HACS** from the sidebar, search for **"Cable Modem Monitor"** and click **Download**.

1. Open **Settings → Marketplace**.
2. Search for **"Cable Modem Monitor"** and open it.
3. Click **Install**.
4. If Home Assistant asks for a restart, restart it.

### NixOS

The integration is packaged in nixpkgs as `home-assistant-custom-components.cable_modem_monitor`. Add it to `services.home-assistant.customComponents`.

The ping check sends its echo through an ICMP socket and falls back to the `ping` command only when no socket is allowed. If the modem answers ping but no Ping Latency sensor appears, add `"ping"` to `services.home-assistant.extraComponents`, which puts the `ping` command on Home Assistant's `PATH`, then press the modem's **Reset Entities** button.

### Testing a Beta Release

Betas are opt-in. Pre-releases stay hidden until you turn on **Include pre-releases**, and you install each beta yourself.

1. Open **Settings → Marketplace → Cable Modem Monitor**.
2. Click the **⋮** menu → **Include pre-releases** and confirm.
3. Click the **⋮** menu → **Install another version**.
4. Pick the desired beta from the list. Betas are labeled **Pre-release**.
5. Click **Install** and restart Home Assistant if prompted.

If the list reports a rate limit, connect GitHub: **Settings → Devices & Services → Marketplace**, **⋮** menu → **Reconfigure**.

To leave the beta channel, click the **⋮** menu → **Exclude pre-releases**. The next stable release then arrives as a normal update. Installing an older stable release than the beta you ran can break your config entry, because migrations are one-way (see [Migration handler not found](TROUBLESHOOTING.md#migration-handler-not-found-after-rolling-back-to-an-older-version)). Restore a backup instead.

On Home Assistant before 2026.11, in HACS open **Cable Modem Monitor**, click the **⋯** menu → **Redownload**, click **Need a different version?**, pick the beta from the **Release** dropdown, then **Download**.

## Setup

1. Go to **Settings → Devices & Services → Add Integration**
2. Search for **Cable Modem Monitor**
3. Choose **Add modem**. For a modem that is not in the catalog, choose **Add modem with custom config** instead (see [Custom Config](CUSTOM_CONFIG.md))
4. Pick a manufacturer, **All** to see every catalog entry, or **Auto-detect** to look for your modem on the network
5. Select your modem model, the entity ID prefix, and Channel Number mode (recommended — stable entity IDs across reboots) or Channel ID mode
6. If your model has more than one firmware variant, pick the one that matches your modem
7. Enter your modem's IP address (typically `192.168.100.1`) and credentials if required

### Setup parameters

| Field | What it sets |
| ----- | ------------ |
| Modem Model | Which catalog entry this modem uses. Fixed after setup (see [Known Limitations](#known-limitations)). |
| Entity ID Prefix | **Default** names the device "Cable Modem". **Model** or **IP Address** adds the model or the modem's address to the device name, so two modems stay apart. Default is offered only for the first modem. |
| Channel Naming | **Channel Number** (recommended) names channel entities by their position in the modem's table, stable across reboots. **Channel ID** uses the DOCSIS channel ID, which matches ISP diagnostics but can change on reboot. Fixed after setup. |
| Variant | The firmware variant, when a model has more than one. If unsure, try the first. Options marked `*` are not yet verified on real hardware. |
| Modem IP Address | Usually `192.168.100.1`. Include `http://` or `https://` to skip protocol detection. |
| Username, Password | Leave blank if the modem does not ask for them. |

<!-- markdownlint-disable MD033 -->
<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/setup-step0-add-dark.png">
  <img src="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/setup-step0-add.png" alt="Setup step 3: add modem, or add modem with custom config" width="420">
</picture><br>
<em>Step 3 — Add modem, or add modem with custom config</em>
</p>
<!-- markdownlint-enable MD033 -->

<!-- markdownlint-disable MD033 -->
<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/setup-step1-manufacturer-dark.png">
  <img src="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/setup-step1-manufacturer.png" alt="Setup step 4: pick a manufacturer" width="420">
</picture><br>
<em>Step 4 — Pick a manufacturer, All, or Auto-detect</em>
</p>
<!-- markdownlint-enable MD033 -->

<!-- markdownlint-disable MD033 -->
<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/setup-step2-modem-dark.png">
  <img src="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/setup-step2-modem.png" alt="Setup step 5: select modem and channel naming" width="420">
</picture><br>
<em>Step 5 — Select your modem and channel naming</em>
</p>
<!-- markdownlint-enable MD033 -->

<!-- markdownlint-disable MD033 -->
<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/setup-step3-connection-dark.png">
  <img src="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/setup-step3-connection.png" alt="Setup step 7: connection details" width="420">
</picture><br>
<em>Step 7 — Enter connection details</em>
</p>
<!-- markdownlint-enable MD033 -->

### Options

After setup, configure via **Settings → Devices & Services → Cable Modem Monitor → Configure**:

- **Host**: Update modem IP / URL
- **Credentials**: Update username/password if your modem requires authentication
- **Polling Interval**: How often to fetch full modem status: 30 seconds to 24 hours (default: 10 minutes), or 00:00:00 to turn automatic polling off and poll only with the Update Modem Data button
- **Health Check Interval**: How often to run lightweight reachability probes: 10 seconds to 24 hours (default: 30 seconds), or 00:00:00 to turn health checks off. Status comes from ICMP ping and a TCP connect; an HTTP HEAD measures latency where the modem supports it

Modem Model and Channel Identity are install-time choices, not editable here. See [Known Limitations](#known-limitations).

<!-- markdownlint-disable MD033 -->
<p>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/cable-modem-settings-dark.png">
  <img src="https://raw.githubusercontent.com/solentlabs/cable_modem_monitor/main/images/cable-modem-settings.png" alt="Cable Modem Settings dialog" width="420">
</picture>
</p>
<!-- markdownlint-enable MD033 -->

### Login protection

Rejected credentials trip a circuit breaker that stops further login attempts until you re-enter credentials or reload the integration. On some modems, repeated bad logins cause a lockout or even a restart.

## Available Sensors

All sensors use the `cable_modem_` prefix. Supporting entities (system information, error totals and rates, latency, LAN statistics) sit in the device page's Diagnostic section.

**Entity Naming Pattern:**

System sensors: `sensor.cable_modem_{metric}` (e.g., `sensor.cable_modem_status`).

Channel sensor naming depends on the **Channel Identity** mode you picked at setup:

- **Channel Number mode** (recommended default — stable across reboots):
  `sensor.cable_modem_{direction}_ch_{number}_{metric}`
  - Example: `sensor.cable_modem_ds_ch_1_power`
  - Example: `sensor.cable_modem_us_ch_3_frequency`
- **Channel ID mode** (DOCSIS DCID-based):
  `sensor.cable_modem_{direction}_{type}_ch_{id}_{metric}`
  - Example: `sensor.cable_modem_ds_qam_ch_1_power`
  - Example: `sensor.cable_modem_us_atdma_ch_3_frequency`
  - DOCSIS 3.1 modems also have OFDM/OFDMA channels: `sensor.cable_modem_ds_ofdm_ch_1_power`

Channel sensor display names follow the same split: `DS Ch 32 Power` in Channel Number mode, `DS QAM Ch 32 Power` in Channel ID mode. DS is downstream, US is upstream.

Channel Identity is set when you add the integration; to switch it, see [Known Limitations](#known-limitations).

### Modem Status

- `sensor.cable_modem_status`: One state combining connection, health probes and DOCSIS lock, such as Operational, Unresponsive, Auth Failed, No Signal or Partial Lock. All ten states, in priority order, are in [Understanding the Status Sensor](TROUBLESHOOTING.md#understanding-the-status-sensor).

### System Information

- **Modem Info**: Detected model, with manufacturer, DOCSIS version, release date, and catalog status as attributes
- `sensor.cable_modem_software_version`: Modem firmware/software version
- `sensor.cable_modem_last_boot_time`: When the modem last rebooted (timestamp device class); Home Assistant renders it as relative age ("5 days ago"), which doubles as uptime
- `sensor.cable_modem_ds_channel_count`: Number of active downstream channels
- `sensor.cable_modem_us_channel_count`: Number of active upstream channels

Firmware and hardware versions also appear on the device info card. Other system fields your modem reports (provisioned speeds, for example) become sensors automatically, and LAN interface statistics get per-interface sensors for bytes, packets, errors, and drops.

### Latency Monitoring

- `sensor.cable_modem_tcp_latency`: TCP connect time in milliseconds
- `sensor.cable_modem_ping_latency`: Ping response time in milliseconds, where the modem answers ping
- `sensor.cable_modem_http_latency`: HTTP response time in milliseconds, where the modem answers an HTTP HEAD request

### Summary Sensors

- `sensor.cable_modem_total_corrected_errors`: Total corrected errors summed over downstream channels
- `sensor.cable_modem_total_uncorrected_errors`: Total uncorrected errors summed over downstream channels
- `sensor.cable_modem_rate_corrected_errors`: Corrected errors per minute
- `sensor.cable_modem_rate_uncorrected_errors`: Uncorrected errors per minute

The integration sums the totals from per-channel counters; no modem in the catalog reports one itself. What they cover depends on the modem:

- **DOCSIS 3.1 and 4.0 modems**: SC-QAM channels only. OFDM counters are not added in.
- **DOCSIS 3.0 modems**: every downstream channel, since all are SC-QAM.
- **No totals**: some catalog entries declare none, and these four sensors are not created. Where the modem reports per-channel error counts, those sensors still are, and a generated dashboard shows a note in place of the error graphs.

### Per-Channel Downstream Sensors (for each channel)

Replace `{type}` with channel type (qam, ofdm) and `X` with the channel number:

- `sensor.cable_modem_ds_{type}_ch_X_power`: Power level in dBmV
- `sensor.cable_modem_ds_{type}_ch_X_snr`: Signal-to-Noise Ratio in dB
- `sensor.cable_modem_ds_{type}_ch_X_frequency`: Channel frequency (MHz on Home Assistant 2026.5 and later, Hz before)
- `sensor.cable_modem_ds_{type}_ch_X_corrected`: Corrected errors
- `sensor.cable_modem_ds_{type}_ch_X_uncorrected`: Uncorrected errors

### Per-Channel Upstream Sensors (for each channel)

Replace `{type}` with channel type (atdma, ofdma) and `X` with the channel number:

- `sensor.cable_modem_us_{type}_ch_X_power`: Transmit power level in dBmV
- `sensor.cable_modem_us_{type}_ch_X_frequency`: Channel frequency (MHz on Home Assistant 2026.5 and later, Hz before)

### DOCSIS Channel Types

| Channel Type | Direction | DOCSIS | Description |
| ------------- | ----------- | -------- | ------------- |
| **QAM** | Downstream | 3.0/3.1 | Traditional downstream (256-QAM or 1024-QAM) |
| **OFDM** | Downstream | 3.1 | High-capacity DOCSIS 3.1 downstream (4096-QAM) |
| **ATDMA** | Upstream | 3.0/3.1 | Traditional upstream |
| **OFDMA** | Upstream | 3.1 | High-capacity DOCSIS 3.1 upstream |

**DOCSIS 3.0 modems:** Only have QAM (downstream) and ATDMA (upstream) channels.
**DOCSIS 3.1 modems:** Have both traditional channels (QAM/ATDMA) and high-capacity channels (OFDM/OFDMA).

### Sensor Attributes

Each channel sensor exposes the channel's other fields as attributes, for example:

- `channel_id`: CMTS-assigned channel identifier (stable per frequency)
- `channel_number`: The channel's position in the modem's table
- `channel_type`: Modulation type (qam, ofdm, atdma, ofdma)
- `frequency`: Channel frequency in Hz (on every channel sensor except the frequency sensor itself)
- `lock_status`, `modulation`, `symbol_rate`: where the modem reports them

### Controls

The integration registers two buttons under the modem device, plus Restart where the modem supports it:

- **Restart Modem**: Reboots the modem remotely (requires modem credentials)
- **Update Modem Data**: Triggers an immediate poll outside the regular cadence
- **Reset Entities**: Re-detects which health probes the modem answers and recreates its entities under their default IDs, so their history carries over

### Services

- **`cable_modem_monitor.generate_dashboard_card`**: Generates the YAML for one Lovelace card tailored to your modem's channels. Steps and options are in [Dashboard Card Generator](EXAMPLES.md#dashboard-card-generator).
- **`cable_modem_monitor.request_refresh`**: Triggers an immediate data poll for the selected device.
- **`cable_modem_monitor.request_health_check`**: Runs an immediate health probe (ICMP and TCP, plus HTTP where the modem supports it) outside the regular cadence.
- **`cable_modem_monitor.convert_channel_identity`**: Renames recorder statistics from the previous Channel Identity mode to the current one, so historical graphs survive a remove-and-re-add in the other mode. Modem must be online.
- **`cable_modem_monitor.orphaned_statistics`**: Lists recorder statistics left behind by a mode switch, channel rebonding, or a prefix change; call again with `execute: true` to purge them. See [Ghost Statistics in History](TROUBLESHOOTING.md#ghost-statistics-in-history).

## Reading the Values

### Downstream Power (dBmV)

- **Ideal range**: -7 to +7 dBmV
- **Acceptable**: -15 to +15 dBmV
- **Poor**: Below -15 or above +15 dBmV

### Signal-to-Noise Ratio (dB)

- **Excellent**: Above 40 dB
- **Good**: 33-40 dB
- **Acceptable**: 25-33 dB
- **Poor**: Below 25 dB

### Upstream Power (dBmV)

- **Ideal range**: 35-50 dBmV
- **Acceptable**: 30-55 dBmV
- **Poor**: Below 30 or above 55 dBmV

### Corrected vs Uncorrected Errors

- **Corrected errors**: Normal in small amounts; modem can fix these
- **Uncorrected errors**: Indicate data loss; any sustained increase is concerning
- **Monitor trends**: Sudden increases may indicate line issues

## Removing the Integration

To remove a single modem:

1. Go to **Settings → Devices & Services → Cable Modem Monitor**.
2. Click the modem entry, open the **⋯** menu, and choose **Delete**.
3. Confirm. The integration logs out of the modem, removes its device and entities, and deletes the per-entry state it stored (the channel-bond baseline) and the entry's credentials. No restart is required.

Deleting the integration does not purge recorded sensor history; your Home Assistant **recorder** settings govern it. To clear leftover channel history, use the `orphaned_statistics` service or follow [Ghost Statistics in History](TROUBLESHOOTING.md#ghost-statistics-in-history). To clear state history, see [Leftover State History](TROUBLESHOOTING.md#leftover-state-history).

To uninstall completely, delete every modem entry as above, then open **Settings → Marketplace → Cable Modem Monitor**, click the **⋮** menu → **Uninstall**, and restart Home Assistant if prompted. On Home Assistant before 2026.11, use **HACS** (open it, **⋯** menu → **Remove**).

## Known Limitations

- **Model is fixed at install time.** It identifies which modem this entry monitors. To point at a different modem, remove the integration and add it again.
- **Channel Identity (number vs ID) is chosen at setup and not changeable afterward.** To switch modes, remove and re-add the integration in the other mode, then call the `convert_channel_identity` service to carry your recorder statistics across.
- **Remote restart depends on the modem.** The Restart button appears only for modems whose firmware exposes a supported reboot path; others are monitored read-only.
- **Channel-bond changes do not notify.** One notification announces the first poll; after that the DS and US Channel Count sensors carry the totals. To be alerted to a change, use the [channel count automation](examples/automations/alert-channel-count.yaml).
- **Requires a reachable modem interface on your LAN.** Modems whose status page has been disabled by the ISP, or exposed only through the provider's cloud app, cannot be polled. See [ISP Disabled Web Interface](TROUBLESHOOTING.md#6-isp-disabled-web-interface).

## Privacy and Security

- **100% Local**: All data stays on your Home Assistant instance — no cloud services
- **Read-Only by Default**: Only reads data from your modem; the only write action is a user-invoked restart
- **Diagnostic Logs**: Private IPs (RFC1918) and filesystem paths are scrubbed from log lines included in the diagnostics file. Modem identity (model, firmware, channel data) is included verbatim — review before sharing publicly. The diagnostics file embeds a `_review_before_sharing` checklist to help you spot anything sensitive
- **HAR Captures**: When onboarding a new modem, [har-capture](https://github.com/solentlabs/har-capture) sanitizes HAR files (passwords, tokens, MACs) before you submit them
- **Credentials**: Kept in the Home Assistant config entry; the integration sends them only to the modem

### Supported logins

- HTTP Basic Authentication
- Form and JSON logins, including nonce, salted (PBKDF2) and encrypted (SJCL) variants
- Bearer-token, JSON-RPC, URL-token and HNAP/SOAP logins
- CBN logins (Compal and ARRIS)
- No authentication (for open modems)

# yagmon — Cross-Platform yagmon

> Continuously records CPU, RAM, disk, and network metrics on **Windows, Linux, and macOS** — with built-in Syslog forwarding to any remote log server.

![Python](https://img.shields.io/badge/python-3.10%2B-blue?logo=python)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey)
![License](https://img.shields.io/badge/license-Attribution-green)

---

## Motivation

The world already has excellent yagmons. This project is not an attempt to replace them.

It was born from a concrete frustration: **mixed-OS environments where no single monitoring approach works everywhere.**

### The problem

On enterprise hardware with a Baseboard Management Controller (BMC), life is easy. Standards like [Redfish](https://www.dmtf.org/standards/redfish) (DMTF) or IPMI give you clean, vendor-neutral access to temperatures, fan speeds, power draw, and health status — independent of the host operating system, independent of whether the OS is even running. Tools like [ipmitool](https://github.com/ipmitool/ipmitool), [redfish-client](https://github.com/DMTF/python-redfish-library), or full-stack solutions like [Prometheus + Redfish Exporter](https://github.com/jenningsloy318/redfish_exporter) make this even more comfortable.

But step outside the data-center world — into workstations, development machines, or mixed fleets where Windows sits alongside Linux — and the picture changes:

- **Linux** exposes hardware sensors cleanly via `/sys/class/hwmon`, readable by any tool.
- **Windows** hides the same data behind WMI, vendor drivers, and tools like [OpenHardwareMonitor](https://openhardwaremonitor.org/) or [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) that must run with elevated privileges.
- **Syslog forwarding** is native on Linux/macOS but absent on Windows out of the box.
- **Lightweight agent requirements** (no daemon infrastructure, no agent install, just Python) rule out many professional solutions in constrained or locked-down environments.

### The goal

**yagmon** fills the gap: a single Python script that runs without modification on Windows, Linux, and macOS, collects the same set of metrics everywhere, and forwards them to a common log sink — so a heterogeneous fleet can be observed from one place using one format.

If your environment has BMCs and Redfish, use Redfish — it is the better tool for that job. If it does not, or if you need host-level metrics alongside the out-of-band data, **yagmon** is designed to complement rather than compete.

### Why not just use an existing tool?

There are great alternatives — and you should know them:

| Tool | Strength | Why it may not fit |
|---|---|---|
| [Prometheus Node Exporter](https://github.com/prometheus/node_exporter) | Industry standard, rich ecosystem | Linux-first; Windows requires a separate exporter; full Prometheus stack needed |
| [Netdata](https://www.netdata.cloud/) | Beautiful real-time dashboard, auto-discovery | Agent install required; resource overhead; overkill for lightweight use |
| [Glances](https://github.com/nicolargo/glances) | Cross-platform, web UI, API | Interactive / foreground tool; no built-in syslog forwarding |
| [collectd](https://collectd.org/) | Extremely flexible, plugin-based | Complex configuration; Windows support is limited and unmaintained |
| [Telegraf](https://www.influxdata.com/time-series-platform/telegraf/) | InfluxDB ecosystem, wide plugin library | Requires InfluxDB or compatible TSDB to be useful; heavy for simple setups |
| [psrecord](https://github.com/astrofrog/psrecord) | Dead-simple per-process recording | Per-process only; no system-wide view; no forwarding |
| [OpenHardwareMonitor](https://openhardwaremonitor.org/) | Deep Windows sensor access | Windows only; no log forwarding; GUI-first |

**yagmon** sits at the lightweight end: one file, one dependency (`psutil`), the same output format on every OS, with optional Syslog forwarding that works out of the box — including on Windows.

---

## Features

- **Zero-config start** — runs immediately with sensible defaults; `config.ini` is auto-generated on first launch
- **Rich metrics** — CPU load, clock speed, temperature, RAM, disk I/O + usage, network throughput
- **Dual output** — human-readable text log and machine-parseable CSV, both in append mode
- **Syslog forwarding** — RFC 3164 compatible, UDP or TCP, configurable facility/level/tag
- **Per-host server logging** — included `rsyslog_yagmon.conf` routes messages to `/var/log/yagmon/<HOSTNAME>.log`
- **Cross-platform temperature** — WMI via OpenHardwareMonitor on Windows; psutil hwmon on Linux/macOS
- **systemd ready** — service unit included for Linux daemon operation
- **Tested** — pytest suite covering formatting, config loading, and the syslog connector

---

## Requirements

| Dependency | Version | Notes |
|---|---|---|
| Python | 3.10+ | f-string union types (`float \| None`) require 3.10 |
| [psutil](https://pypi.org/project/psutil/) | 5.9+ | All platforms |
| [wmi](https://pypi.org/project/WMI/) | 1.5+ | **Windows only**, optional — Python bridge to the WMI API |

On Windows, CPU temperature additionally requires [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) (recommended) or [OpenHardwareMonitor](https://openhardwaremonitor.org/) running as Administrator with WMI enabled. See [Platform Notes → Windows](#windows--cpu-temperature) for details.

---

## Installation

```bash
git clone https://github.com/YOUR_USERNAME/yagmon.git
cd yagmon
pip install -r requirements.txt   # installs psutil (+ pytest for tests)
```

On Windows, for CPU temperature support:
```bash
pip install wmi
# Then: start LibreHardwareMonitor as Administrator and enable Options → WMI Provider
# See Platform Notes section below for full setup instructions
```

---

## Quick Start

```bash
# Run with defaults (2-second interval, writes yagmon.log + .csv)
python yagmon.py

# Custom sampling interval
python yagmon.py --interval 5

# Disable CSV output
python yagmon.py --no-csv

# Use a custom config file
python yagmon.py --config /etc/yagmon/config.ini
```

Example terminal output:
```
[2026-06-18 14:32:10] CPU:  23.5% @ 3600 MHz | Temp:   55.2 C | RAM: 7.42/15.87 GB (46.8%) | Disk R/W: 0.12/1.03 MB/s | Disk: 120.0/500.0 GB (24.0%) | Net Up:0.05 Dn:0.33 MB/s
```

---

## Configuration

`config.ini` is auto-created on first run. Copy `config.ini.example` as a starting point:

```bash
cp config.ini.example config.ini
```

### `[monitor]` section

| Key | Default | Description |
|---|---|---|
| `interval_seconds` | `2` | Sampling interval in seconds (float) |
| `log_file` | `yagmon.log` | Text log output path |
| `csv_file` | `yagmon.csv` | CSV log output path |
| `write_csv` | `true` | Enable / disable CSV output |
| `disk_path_windows` | `C:\` | Disk to monitor on Windows |
| `disk_path_linux` | `/` | Disk to monitor on Linux / macOS |

### `[syslog]` section

| Key | Default | Description |
|---|---|---|
| `enabled` | `false` | Set to `true` to activate forwarding |
| `host` | `192.168.1.100` | Remote syslog server IP or hostname |
| `port` | `514` | UDP/TCP port |
| `protocol` | `udp` | `udp` or `tcp` |
| `facility` | `local0` | Syslog facility (`local0`–`local7`, `daemon`, …) |
| `level` | `info` | Syslog severity (`debug`, `info`, `warning`, …) |
| `tag` | `yagmon` | Program name tag in every syslog message |

---

## Syslog Integration

### Message format

Messages are sent as RFC 3164 packets with `key=value` pairs in the body — compatible with rsyslog property-based filters, Grafana Loki, and most log aggregators:

```
<134>Jun 18 14:32:10 myhost yagmon: host=myhost cpu_load=23.5 cpu_freq_MHz=3600.0 cpu_temp_C=55.2 ram_used_GB=7.42 ram_pct=46.8 disk_read_MBs=0.12 disk_write_MBs=1.03 disk_used_GB=120.0 disk_pct=24.0 net_sent_MBs=0.05 net_recv_MBs=0.33 platform=Linux
```

### Testing with the dummy server

A built-in dummy syslog server lets you verify forwarding without rsyslog:

```bash
# Terminal 1 – start the dummy server (port 5514 needs no root)
python tests/dummy_syslog_server.py --port 5514

# Terminal 2 – configure yagmon and start the monitor
#   Edit config.ini:  enabled=true  host=127.0.0.1  port=5514
python yagmon.py
```

The dummy server parses and color-codes incoming messages and prints a per-host statistics summary on exit.

### Setting up rsyslog on the server

```bash
# 1. Install the config
sudo cp config/rsyslog_yagmon.conf /etc/rsyslog.d/yagmon.conf

# 2. Create the log directory
sudo mkdir -p /var/log/yagmon
sudo chown syslog:adm /var/log/yagmon

# 3. Restart rsyslog
sudo systemctl restart rsyslog

# 4. Verify it is listening
sudo ss -ulnp | grep 514
```

Logs are written to `/var/log/yagmon/<HOSTNAME>.log` (one file per client) and `/var/log/yagmon/all_hosts.log`.

### Log rotation

```bash
sudo cp config/logrotate_yagmon /etc/logrotate.d/yagmon
```

Rotates daily, keeps 30 compressed copies.

---

## Running as a Linux Service

```bash
# 1. Create a dedicated user
sudo useradd -r -s /usr/sbin/nologin -M yagmon

# 2. Deploy the script
sudo mkdir -p /opt/yagmon
sudo cp yagmon.py config.ini /opt/yagmon/
sudo chown -R yagmon:yagmon /opt/yagmon

# 3. Install and start the service
sudo cp service/yagmon.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now yagmon

# 4. Check status
sudo systemctl status yagmon
journalctl -u yagmon -f
```

---

## Project Structure

```
yagmon/
├── yagmon.py       # Main script – runs on Windows, Linux, macOS
├── config.ini.example      # Annotated configuration template
├── requirements.txt        # Python dependencies
├── LICENSE                 # Attribution license
│
├── config/
│   ├── rsyslog_yagmon.conf # rsyslog routing rules (server side)
│   └── logrotate_yagmon    # logrotate configuration
│
├── service/
│   └── yagmon.service      # systemd unit file for Linux daemon mode
│
└── tests/
    ├── dummy_syslog_server.py  # UDP+TCP syslog receiver for local testing
    └── test_metrics.py         # pytest unit tests
```

---

## Running the Tests

```bash
pip install pytest
pytest tests/test_metrics.py -v
```

The test suite covers:

- `format_human_line` — output format, N/A handling, single-line guarantee
- `format_syslog_message` — tag, key=value structure, `NA` fallback for missing temperature
- `load_or_create_config` — auto-creation, default values, no-overwrite behaviour
- `get_disk_path` — Windows vs. Linux path selection
- `SyslogConnector` — disabled no-op, packet structure, facility/level resolution

---

## CLI Reference

```
usage: yagmon.py [-h] [--config CONFIG] [--interval INTERVAL] [--no-csv]

Cross-platform yagmon with optional Syslog forwarding.
Author: Erwin Erkinger  -  free to use with author mentioning.

options:
  -h, --help           show this help message and exit
  --config CONFIG      Path to INI config file (default: config.ini, auto-created if missing)
  --interval INTERVAL  Sampling interval in seconds (overrides config file value)
  --no-csv             Disable CSV output for this session without editing the config
```

---

## Platform Notes

### Windows — CPU Temperature

> **Note:** CPU temperature on Windows requires an external helper tool. This is an unavoidable limitation of the operating system, not a design choice of yagmon.

#### Why Windows needs a helper tool

Linux exposes hardware sensor data directly through the kernel (`/sys/class/hwmon`), readable by any process. Windows does not provide an equivalent public API. CPU core temperatures live in processor-internal registers (MSRs — Model Specific Registers) that are only accessible from kernel mode. Without a driver that bridges this gap, no user-space application — Python or otherwise — can read them.

#### The solution: LibreHardwareMonitor (recommended)

[**LibreHardwareMonitor**](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) is the actively maintained successor to the now-inactive OpenHardwareMonitor. It runs a kernel-mode driver that reads MSRs and other hardware interfaces, then publishes the values through a custom WMI namespace (`root\OpenHardwareMonitor`) that yagmon queries.

Setup:

1. Download the latest release from the [LibreHardwareMonitor releases page](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases)
2. Run `LibreHardwareMonitor.exe` **as Administrator** (required for kernel driver access)
3. In the application: `Options → WMI Provider → Enable`
4. Optionally: `Options → Run on Windows Startup` to start it automatically

Then install the Python WMI bridge and start the monitor:

```bash
pip install wmi
python yagmon.py
```

#### Fallback chain

yagmon tries three sources in order, stopping at the first success:

| Step | Source | Requires |
|---|---|---|
| 1 | LibreHardwareMonitor / OpenHardwareMonitor WMI namespace | LHM/OHM running as admin + `pip install wmi` |
| 2 | Windows ACPI thermal zone (WMI, `root\WMI`) | `pip install wmi` — no LHM needed, but returns firmware/chassis temperature, not per-core |
| 3 | `N/A` | All other metrics continue normally |

The ACPI fallback (step 2) works without any external tool but typically reports a single imprecise temperature from the firmware thermal zone — not the actual CPU core temperature. On many systems it returns nothing at all.

### Linux / macOS — CPU Temperature

Temperature is read via `psutil.sensors_temperatures()`. Supported kernel drivers (in priority order): `coretemp` (Intel), `k10temp` / `zenpower` (AMD), `acpitz`, `cpu_thermal` (ARM).

On macOS, temperature is available on Apple Silicon (M-series) via the IOKit backend; it may not be available on older Intel Macs without third-party tools.

---

## License

Copyright (c) 2026 **Erwin Erkinger**

MIT License — free to use, modify, and distribute for any purpose. If you find it useful, a mention of the author would be appreciated, but it's not required. See [LICENSE](LICENSE).

# ==============================================================================
#  yagmon.py
#  Cross-Platform yagmon with Syslog Connector
# ==============================================================================
#
#  Author  : Erwin Erkinger
#  License : MIT – free to use for any purpose. A mention of the author
#            (Erwin Erkinger) is appreciated but not required.
#
#  Description:
#      Continuously records system metrics (CPU load, CPU temperature, RAM,
#      disk I/O, disk usage, network throughput) and writes them to a local
#      logfile (text + CSV). Optionally forwards every record to a remote
#      Syslog server (RFC 5424 / RFC 3164) via UDP or TCP.
#
#      Supported platforms : Windows, Linux, macOS
#      Python version      : 3.10+
#
#  Dependencies:
#      pip install psutil
#      pip install wmi          # Windows only – for CPU temperature via WMI
#                               # Requires OpenHardwareMonitor running as service
#
#  Quick start:
#      python yagmon.py                        # run with defaults
#      python yagmon.py --config my.ini        # custom config file
#      python yagmon.py --interval 5           # 5-second sampling
#      python yagmon.py --no-csv               # text log only
#
#  Configuration file (config.ini) is auto-generated on first run.
#  Edit it to enable/configure the Syslog connector.
#
# ==============================================================================

import argparse
import configparser
import csv
import datetime
import os
import platform
import socket
import sys
import time

# ---------------------------------------------------------------------------
# Optional platform-specific imports
# ---------------------------------------------------------------------------

IS_WINDOWS = platform.system() == "Windows"
IS_LINUX   = platform.system() == "Linux"
IS_MACOS   = platform.system() == "Darwin"

try:
    import psutil
except ImportError:
    sys.exit(
        "ERROR: 'psutil' is not installed.\n"
        "       Please run:  pip install psutil"
    )

WMI_AVAILABLE = False
if IS_WINDOWS:
    try:
        import wmi
        WMI_AVAILABLE = True
    except ImportError:
        pass  # Graceful fallback – temperature will be reported as N/A


# ==============================================================================
# Configuration
# ==============================================================================

DEFAULT_CONFIG = {
    "monitor": {
        "interval_seconds":  "2",
        "log_file":          "yagmon.log",
        "csv_file":          "yagmon.csv",
        "write_csv":         "true",
        "disk_path_windows": "C:\\",
        "disk_path_linux":   "/",
    },
    "syslog": {
        "enabled":  "false",
        "host":     "192.168.1.100",
        "port":     "514",
        "protocol": "udp",      # "udp" or "tcp"
        "facility": "local0",   # syslog facility (local0 ... local7)
        "level":    "info",     # syslog severity level
        "tag":      "yagmon",   # program name tag in syslog message
    },
}

SYSLOG_FACILITIES = {
    "kern": 0, "user": 1, "mail": 2, "daemon": 3,
    "auth": 4, "syslog": 5, "lpr": 6, "news": 7,
    "uucp": 8, "cron": 9,
    "local0": 16, "local1": 17, "local2": 18, "local3": 19,
    "local4": 20, "local5": 21, "local6": 22, "local7": 23,
}

SYSLOG_LEVELS = {
    "emergency": 0, "alert": 1, "critical": 2, "error": 3,
    "warning":   4, "notice": 5, "info":     6, "debug":  7,
}

# Sensor driver names that are already covered by get_cpu_temperature()
# and must be excluded from the supplemental temperature collection.
_CPU_SENSOR_KEYS = {"coretemp", "k10temp", "zenpower", "acpitz", "cpu_thermal"}

# Human-readable short labels for known Linux hwmon driver names
_SENSOR_LABEL_MAP = {
    "it8720":   "MB",   "nct6775":  "MB",   "nct6776":  "MB",
    "nct6779":  "MB",   "nct6798":  "MB",   "nct6106":  "MB",
    "w83795g":  "MB",   "f71882fg": "MB",   "asus_wmi": "MB",
    "nvme":     "NVMe", "amdgpu":   "GPU",  "radeon":   "GPU",
    "nouveau":  "GPU",
}


def load_or_create_config(path: str) -> configparser.ConfigParser:
    """
    Load the INI configuration file from *path*.

    If the file does not exist, a default configuration is written to *path*
    and then loaded. This ensures the user always has a well-documented
    template to work from without any manual setup.

    Args:
        path (str): Absolute or relative path to the .ini config file.

    Returns:
        configparser.ConfigParser: Populated configuration object.
    """
    cfg = configparser.ConfigParser()
    cfg.read_dict(DEFAULT_CONFIG)

    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write("; =================================================================\n")
            f.write(";  config.ini  -  Configuration for yagmon.py\n")
            f.write(";  Author: Erwin Erkinger\n")
            f.write(";\n")
            f.write(";  [syslog] enabled = true  to activate remote log forwarding\n")
            f.write("; =================================================================\n\n")
            cfg.write(f)
        print(f"[INFO] Default config created: {os.path.abspath(path)}\n")
    else:
        cfg.read(path, encoding="utf-8")

    return cfg


# ==============================================================================
# Temperature helpers
# ==============================================================================

def _temp_via_wmi_ohm() -> float | None:
    """
    Read CPU temperature using the OpenHardwareMonitor WMI namespace.

    OpenHardwareMonitor (or LibreHardwareMonitor) must be running with
    administrator privileges and its WMI provider enabled for this to work.

    Returns:
        float | None: Average CPU core temperature in degrees Celsius,
                      or None if the sensor cannot be read.
    """
    try:
        w = wmi.WMI(namespace=r"root\OpenHardwareMonitor")
        temps = [
            s.Value for s in w.Sensor()
            if s.SensorType == "Temperature" and "CPU" in s.Name
        ]
        if temps:
            return round(sum(temps) / len(temps), 1)
    except Exception:
        pass
    return None


def _temp_via_wmi_acpi() -> float | None:
    """
    Read CPU temperature via the generic Windows ACPI WMI interface.

    Fallback when OpenHardwareMonitor is unavailable. Values come from
    the firmware ACPI thermal zone and may be rounded or imprecise.

    Returns:
        float | None: Temperature in degrees Celsius, or None on failure.
    """
    try:
        w = wmi.WMI(namespace=r"root\WMI")
        zones = w.MSAcpi_ThermalZoneTemperature()
        if zones:
            # Value is in tenths of Kelvin
            return round((zones[0].CurrentTemperature / 10.0) - 273.15, 1)
    except Exception:
        pass
    return None


def _temp_via_psutil() -> float | None:
    """
    Read CPU temperature using psutil's cross-platform sensor interface.

    Works on Linux (reads /sys/class/hwmon or /sys/class/thermal) and on
    macOS (via IOKit). Iterates a priority list of common kernel sensor
    names before falling back to the first available reasonable value.

    Returns:
        float | None: Temperature in degrees Celsius, or None if no
                      accessible sensor is found.
    """
    try:
        all_temps = psutil.sensors_temperatures()
        if not all_temps:
            return None

        # Priority order: Intel coretemp, AMD k10temp/zenpower, ACPI, ARM
        for key in ("coretemp", "k10temp", "zenpower", "acpitz", "cpu_thermal"):
            if key in all_temps:
                values = [e.current for e in all_temps[key] if e.current > 0]
                if values:
                    return round(sum(values) / len(values), 1)

        # Generic fallback: first sensor with a plausible CPU temperature
        for entries in all_temps.values():
            values = [e.current for e in entries if 10 < e.current < 120]
            if values:
                return round(values[0], 1)

    except (AttributeError, NotImplementedError):
        pass
    return None


def get_cpu_temperature() -> float | None:
    """
    Retrieve the current CPU temperature in a platform-aware manner.

    Dispatch strategy:
    - **Windows**: OpenHardwareMonitor WMI namespace (most accurate, needs
      OHM running as admin) → ACPI WMI fallback → None.
    - **Linux / macOS**: psutil.sensors_temperatures() via kernel hwmon
      drivers or IOKit.

    Returns:
        float | None: CPU temperature in degrees Celsius, or None if the
                      temperature cannot be determined on this platform.
    """
    if IS_WINDOWS and WMI_AVAILABLE:
        temp = _temp_via_wmi_ohm()
        if temp is not None:
            return temp
        return _temp_via_wmi_acpi()

    return _temp_via_psutil()


# ==============================================================================
# Supplemental temperature sensors  (non-CPU)
# ==============================================================================

def _extra_temps_via_psutil() -> dict[str, float]:
    """
    Collect all non-CPU temperature sensors available via psutil on Linux/macOS.

    Iterates over all hwmon driver entries returned by
    ``psutil.sensors_temperatures()``, skips the drivers already used by
    :func:`get_cpu_temperature`, and builds a deduplicated label→°C mapping.
    When the same display label appears more than once (e.g. two NVMe drives
    both mapped to "NVMe"), they are numbered: NVMe_1, NVMe_2.

    Returns:
        dict[str, float]: Mapping of short label → temperature in °C.
                          Empty dict if no additional sensors are found.
    """
    try:
        all_temps = psutil.sensors_temperatures()
        if not all_temps:
            return {}

        result: dict[str, float] = {}
        label_seen: dict[str, int] = {}

        for driver_key, entries in all_temps.items():
            if driver_key in _CPU_SENSOR_KEYS:
                continue

            base_label = _SENSOR_LABEL_MAP.get(driver_key, driver_key.upper()[:8])

            for entry in entries:
                temp = entry.current
                if not (0 < temp < 150):          # sanity: ignore implausible values
                    continue

                # Prefer the sensor's own label if it is short and meaningful
                raw_label = (entry.label or "").strip()
                label = raw_label if (raw_label and len(raw_label) <= 12) else base_label

                # Deduplicate: if label already used, number subsequent occurrences
                if label in result:
                    label_seen[label] = label_seen.get(label, 1) + 1
                    label = f"{label}_{label_seen[label]}"

                result[label] = round(temp, 1)

        return result

    except (AttributeError, NotImplementedError):
        return {}


def _extra_temps_via_wmi() -> dict[str, float]:
    """
    Collect all non-CPU temperature sensors from the LHM/OHM WMI namespace.

    Queries ``root\\OpenHardwareMonitor`` for all sensors with
    ``SensorType == "Temperature"`` that are not CPU cores (identified by
    the absence of "CPU" in the sensor name). This includes motherboard,
    GPU, storage, and other hardware temperature sensors exposed by
    LibreHardwareMonitor or OpenHardwareMonitor.

    Returns:
        dict[str, float]: Mapping of sensor name → temperature in °C.
                          Empty dict on any error or if LHM/OHM is not running.
    """
    try:
        w = wmi.WMI(namespace=r"root\OpenHardwareMonitor")
        result: dict[str, float] = {}
        for s in w.Sensor():
            if s.SensorType != "Temperature":
                continue
            if "CPU" in s.Name:
                continue   # already captured by get_cpu_temperature()
            temp = round(float(s.Value), 1)
            if 0 < temp < 150:
                result[s.Name.strip()] = temp
        return result
    except Exception:
        return {}


def get_extra_temperatures() -> dict[str, float]:
    """
    Retrieve all available non-CPU temperature readings in a platform-aware way.

    Dispatch strategy mirrors :func:`get_cpu_temperature`:

    - **Windows** with LHM/OHM: queries the ``root\\OpenHardwareMonitor``
      WMI namespace for all non-CPU temperature sensors (motherboard, GPU, …).
    - **Linux / macOS**: iterates ``psutil.sensors_temperatures()`` for all
      hwmon drivers not used by the CPU temperature path.

    Returns:
        dict[str, float]: Label → temperature in °C. Empty if no additional
                          sensors are available on this system.
    """
    if IS_WINDOWS and WMI_AVAILABLE:
        return _extra_temps_via_wmi()
    return _extra_temps_via_psutil()


# ==============================================================================
# Metric collection
# ==============================================================================

def get_disk_path(cfg: configparser.ConfigParser) -> str:
    """
    Determine the filesystem path to monitor for disk usage statistics.

    Reads separate config keys for Windows and Linux/macOS so that a single
    config file can be shared across platforms without modification.

    Args:
        cfg (configparser.ConfigParser): Loaded configuration.

    Returns:
        str: Filesystem path, e.g. ``"C:\\"`` on Windows or ``"/"`` on Linux.
    """
    if IS_WINDOWS:
        return cfg.get("monitor", "disk_path_windows", fallback="C:\\")
    return cfg.get("monitor", "disk_path_linux", fallback="/")


def collect_metrics(
    prev_disk: dict,
    prev_net:  dict,
    prev_time: float,
    disk_path: str,
) -> tuple[dict, dict, dict, float]:
    """
    Collect one complete snapshot of all system metrics.

    Rate-based values (disk I/O, network) are computed as the delta between
    the current psutil counter values and those from the previous call,
    divided by the elapsed wall-clock time, yielding MB/s throughput figures.

    Args:
        prev_disk (dict):  Previous disk I/O counters
                           ``{"read_bytes": int, "write_bytes": int}``.
        prev_net  (dict):  Previous network counters
                           ``{"bytes_sent": int, "bytes_recv": int}``.
        prev_time (float): Unix timestamp of the previous snapshot (seconds).
        disk_path (str):   Mount point or drive root for disk-usage query.

    Returns:
        tuple:
            - metrics  (dict)  – All metric values, keyed by metric name.
            - new_disk (dict)  – Updated disk counters for the next call.
            - new_net  (dict)  – Updated network counters for the next call.
            - now      (float) – Unix timestamp of this snapshot.
    """
    now     = time.time()
    elapsed = max(now - prev_time, 0.001)   # guard against division by zero

    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # ---- CPU ----------------------------------------------------------------
    cpu_load     = psutil.cpu_percent(interval=None)
    cpu_freq     = psutil.cpu_freq()
    cpu_freq_mhz = round(cpu_freq.current, 0) if cpu_freq else None
    cpu_temp     = get_cpu_temperature()
    extra_temps  = get_extra_temperatures()

    # ---- RAM ----------------------------------------------------------------
    ram          = psutil.virtual_memory()
    ram_used_gb  = round(ram.used  / (1024 ** 3), 2)
    ram_total_gb = round(ram.total / (1024 ** 3), 2)
    ram_percent  = ram.percent

    # ---- Disk I/O (all physical drives combined) ----------------------------
    disk_io        = psutil.disk_io_counters()
    disk_read_mbs  = 0.0
    disk_write_mbs = 0.0

    if disk_io and prev_disk:
        r_delta        = disk_io.read_bytes  - prev_disk.get("read_bytes",  0)
        w_delta        = disk_io.write_bytes - prev_disk.get("write_bytes", 0)
        disk_read_mbs  = round(max(r_delta, 0) / elapsed / (1024 ** 2), 2)
        disk_write_mbs = round(max(w_delta, 0) / elapsed / (1024 ** 2), 2)

    new_disk = {
        "read_bytes":  disk_io.read_bytes  if disk_io else 0,
        "write_bytes": disk_io.write_bytes if disk_io else 0,
    }

    # ---- Disk usage ---------------------------------------------------------
    disk_used_gb = disk_total_gb = disk_percent = None
    try:
        du            = psutil.disk_usage(disk_path)
        disk_used_gb  = round(du.used  / (1024 ** 3), 1)
        disk_total_gb = round(du.total / (1024 ** 3), 1)
        disk_percent  = du.percent
    except (PermissionError, FileNotFoundError):
        pass

    # ---- Network (all interfaces combined) ----------------------------------
    net_io        = psutil.net_io_counters()
    net_sent_mbs  = 0.0
    net_recv_mbs  = 0.0

    if net_io and prev_net:
        s_delta      = net_io.bytes_sent - prev_net.get("bytes_sent", 0)
        r_delta      = net_io.bytes_recv - prev_net.get("bytes_recv", 0)
        net_sent_mbs = round(max(s_delta, 0) / elapsed / (1024 ** 2), 2)
        net_recv_mbs = round(max(r_delta, 0) / elapsed / (1024 ** 2), 2)

    new_net = {
        "bytes_sent": net_io.bytes_sent if net_io else 0,
        "bytes_recv": net_io.bytes_recv if net_io else 0,
    }

    metrics = {
        "timestamp":        timestamp,
        "cpu_load_%":       cpu_load,
        "cpu_freq_MHz":     cpu_freq_mhz,
        "cpu_temp_C":       cpu_temp,
        "extra_temps":      extra_temps,
        "ram_used_GB":      ram_used_gb,
        "ram_total_GB":     ram_total_gb,
        "ram_%":            ram_percent,
        "disk_read_MB/s":   disk_read_mbs,
        "disk_write_MB/s":  disk_write_mbs,
        "disk_used_GB":     disk_used_gb,
        "disk_total_GB":    disk_total_gb,
        "disk_%":           disk_percent,
        "net_sent_MB/s":    net_sent_mbs,
        "net_recv_MB/s":    net_recv_mbs,
        "platform":         platform.system(),
        "hostname":         socket.gethostname(),
    }

    return metrics, new_disk, new_net, now


# ==============================================================================
# Formatting
# ==============================================================================

def format_human_line(m: dict) -> str:
    """
    Format a metrics dict as a compact, human-readable single log line.

    Designed to stay within ~140 characters for comfortable terminal display
    and grepping. All values use fixed-width fields for vertical alignment
    when tailing the log file.

    Args:
        m (dict): Metrics dictionary as returned by :func:`collect_metrics`.

    Returns:
        str: Formatted log line (no trailing newline).
    """
    freq = f"{int(m['cpu_freq_MHz'])} MHz" if m["cpu_freq_MHz"] else "N/A"

    # Build a compact temperature string that shows CPU + any extra sensors.
    # Without extras:  "Temp:   55.2 C"
    # With extras:     "Temps: CPU=55.2  MB=35.0  NVMe=42.1 C"
    extras: dict = m.get("extra_temps") or {}
    if extras:
        cpu_str   = str(m["cpu_temp_C"]) if m["cpu_temp_C"] is not None else "N/A"
        temp_parts = [f"CPU={cpu_str}"] + [f"{k}={v}" for k, v in extras.items()]
        temp_block = f"Temps: {'  '.join(temp_parts)} C"
    else:
        cpu_val    = f"{m['cpu_temp_C']} C" if m["cpu_temp_C"] is not None else "N/A"
        temp_block = f"Temp: {cpu_val:>8}"

    return (
        f"[{m['timestamp']}] "
        f"CPU: {m['cpu_load_%']:5.1f}% @ {freq} | "
        f"{temp_block} | "
        f"RAM: {m['ram_used_GB']:.2f}/{m['ram_total_GB']:.2f} GB ({m['ram_%']}%) | "
        f"Disk R/W: {m['disk_read_MB/s']:.2f}/{m['disk_write_MB/s']:.2f} MB/s | "
        f"Disk: {m['disk_used_GB']}/{m['disk_total_GB']} GB ({m['disk_%']}%) | "
        f"Net Up:{m['net_sent_MB/s']:.2f} Dn:{m['net_recv_MB/s']:.2f} MB/s"
    )


def format_syslog_message(m: dict, tag: str) -> str:
    """
    Format a metrics dict as a structured syslog message body.

    Uses ``key=value`` pairs separated by spaces – a format compatible with
    rsyslog property-based filters, Loki label extraction, and most log
    aggregators without requiring JSON parsing.

    Args:
        m   (dict): Metrics dictionary as returned by :func:`collect_metrics`.
        tag (str):  Application name / program tag for the syslog record.

    Returns:
        str: Syslog message body (the part after the PRI and timestamp header).
    """
    temp   = m["cpu_temp_C"] if m["cpu_temp_C"] is not None else "NA"
    extras: dict = m.get("extra_temps") or {}
    # Emit each extra sensor as its own key=value pair, e.g. temp_MB=35.0
    extra_kv = " ".join(
        f"temp_{k.replace(' ', '_')}={v}" for k, v in extras.items()
    )
    return (
        f"{tag}: "
        f"host={m['hostname']} "
        f"cpu_load={m['cpu_load_%']} "
        f"cpu_freq_MHz={m['cpu_freq_MHz']} "
        f"cpu_temp_C={temp} "
        + (extra_kv + " " if extra_kv else "")
        + f"ram_used_GB={m['ram_used_GB']} "
        f"ram_pct={m['ram_%']} "
        f"disk_read_MBs={m['disk_read_MB/s']} "
        f"disk_write_MBs={m['disk_write_MB/s']} "
        f"disk_used_GB={m['disk_used_GB']} "
        f"disk_pct={m['disk_%']} "
        f"net_sent_MBs={m['net_sent_MB/s']} "
        f"net_recv_MBs={m['net_recv_MB/s']} "
        f"platform={m['platform']}"
    )


# ==============================================================================
# Syslog connector
# ==============================================================================

class SyslogConnector:
    """
    Lightweight RFC 3164-compatible Syslog client.

    Sends log records to a remote syslog daemon (rsyslog, syslog-ng, etc.)
    over UDP or TCP. Fully optional – controlled by the ``[syslog]`` section
    in config.ini.  Setting ``enabled = false`` makes every method a no-op,
    so the rest of the code never needs to check the flag.

    The class does not use Python's ``logging.handlers.SysLogHandler``
    because that handler requires a local syslog socket (unavailable on
    Windows) or does not easily support both UDP and TCP in the same API.

    Attributes:
        enabled  (bool): Whether syslog forwarding is active.
        host     (str):  Remote syslog server hostname or IP address.
        port     (int):  Remote port (standard: 514).
        protocol (str):  Transport – ``"udp"`` or ``"tcp"``.
        facility (int):  Numeric facility code derived from config name.
        level    (int):  Numeric severity code derived from config name.
        tag      (str):  Application tag embedded in every syslog message.
    """

    def __init__(self, cfg: configparser.ConfigParser) -> None:
        """
        Initialise the connector from the ``[syslog]`` config section.

        Reads all settings from the configuration, resolves facility and
        level names to their numeric codes, and opens the UDP socket if
        the protocol is ``"udp"`` and the connector is enabled.

        Args:
            cfg (configparser.ConfigParser): Loaded configuration object.
        """
        self.enabled  = cfg.getboolean("syslog", "enabled",  fallback=False)
        self.host     = cfg.get       ("syslog", "host",     fallback="127.0.0.1")
        self.port     = cfg.getint    ("syslog", "port",     fallback=514)
        self.protocol = cfg.get       ("syslog", "protocol", fallback="udp").lower()
        self.tag      = cfg.get       ("syslog", "tag",      fallback="yagmon")

        facility_name = cfg.get("syslog", "facility", fallback="local0").lower()
        level_name    = cfg.get("syslog", "level",    fallback="info").lower()

        self.facility = SYSLOG_FACILITIES.get(facility_name, 16)  # default local0
        self.level    = SYSLOG_LEVELS.get(level_name, 6)          # default info

        self._sock = None

        if self.enabled:
            self._open_socket()

    def _open_socket(self) -> None:
        """
        Create and store the UDP socket, or print TCP ready-message.

        For UDP a single persistent socket is reused for all messages to
        avoid the overhead of creating a socket per send.  For TCP a new
        connection is opened per message, which is slightly slower but
        tolerates server restarts transparently.

        Side effect:
            Sets ``self._sock`` for UDP; leaves it None for TCP.
        """
        if self.protocol == "udp":
            self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            print(f"[Syslog] UDP -> {self.host}:{self.port}  "
                  f"facility={self._facility_name()}  tag={self.tag}")
        else:
            print(f"[Syslog] TCP -> {self.host}:{self.port}  "
                  f"facility={self._facility_name()}  tag={self.tag}")

    def _facility_name(self) -> str:
        """Return the human-readable facility name for display purposes."""
        return next(
            (k for k, v in SYSLOG_FACILITIES.items() if v == self.facility),
            str(self.facility)
        )

    def _build_packet(self, message: str) -> bytes:
        """
        Assemble a BSD syslog packet per RFC 3164.

        Packet format: ``<PRI>TIMESTAMP HOSTNAME MESSAGE``

        The PRI field encodes facility and severity as
        ``(facility * 8) + severity``, wrapped in angle brackets.
        The timestamp follows the ``Mmm DD HH:MM:SS`` format required by
        RFC 3164 (single space before single-digit days).

        Args:
            message (str): Plain-text message body to embed in the packet.

        Returns:
            bytes: UTF-8 encoded, network-ready syslog packet.
        """
        pri       = (self.facility * 8) + self.level
        now       = datetime.datetime.now()
        # RFC 3164 requires "Jan  5" (two spaces) for single-digit days
        timestamp = now.strftime("%b %d %H:%M:%S")
        hostname  = socket.gethostname()
        packet    = f"<{pri}>{timestamp} {hostname} {message}"
        return packet.encode("utf-8")

    def send(self, message: str) -> None:
        """
        Send a syslog message to the configured remote server.

        Network errors are caught and printed to stderr but never re-raised.
        This ensures that a temporarily unreachable syslog server cannot
        interrupt the local monitoring loop.

        Args:
            message (str): Plain-text message body (without PRI or header).
        """
        if not self.enabled:
            return

        packet = self._build_packet(message)

        try:
            if self.protocol == "udp":
                if self._sock is None:
                    self._open_socket()
                self._sock.sendto(packet, (self.host, self.port))
            else:
                # TCP: open, send, close – simple and resilient
                with socket.create_connection((self.host, self.port), timeout=3) as s:
                    s.sendall(packet + b"\n")

        except OSError as exc:
            print(f"[Syslog] Send failed: {exc}", file=sys.stderr)

    def close(self) -> None:
        """
        Release the UDP socket if one is open.

        Safe to call multiple times and when the connector is disabled.
        """
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None


# ==============================================================================
# Main loop
# ==============================================================================

CSV_FIELDNAMES = [
    "timestamp", "cpu_load_%", "cpu_freq_MHz", "cpu_temp_C", "extra_temps",
    "ram_used_GB", "ram_total_GB", "ram_%",
    "disk_read_MB/s", "disk_write_MB/s",
    "disk_used_GB", "disk_total_GB", "disk_%",
    "net_sent_MB/s", "net_recv_MB/s",
    "platform", "hostname",
]


def print_startup_banner(
    args: argparse.Namespace,
    cfg:  configparser.ConfigParser,
    disk_path: str,
) -> None:
    """
    Print a formatted startup summary to stdout.

    Shows the active configuration so the user can verify all settings
    at a glance without opening the config file.

    Args:
        args      (argparse.Namespace):      Parsed CLI arguments.
        cfg       (configparser.ConfigParser): Loaded configuration.
        disk_path (str): Resolved disk-usage path for the current platform.
    """
    syslog_on = cfg.getboolean("syslog", "enabled", fallback=False)
    write_csv = cfg.getboolean("monitor", "write_csv", fallback=True) and not args.no_csv

    print("=" * 62)
    print("  yagmon  -  by Erwin Erkinger")
    print("=" * 62)
    print(f"  Platform  : {platform.system()} {platform.release()}")
    print(f"  Hostname  : {socket.gethostname()}")
    print(f"  Interval  : {args.interval} s")
    print(f"  Log file  : {os.path.abspath(cfg.get('monitor', 'log_file'))}")
    if write_csv:
        print(f"  CSV file  : {os.path.abspath(cfg.get('monitor', 'csv_file'))}")
    print(f"  Disk path : {disk_path}")
    if IS_WINDOWS:
        print(f"  Temp src  : {'WMI (OpenHardwareMonitor/LibreHardwareMonitor)' if WMI_AVAILABLE else 'unavailable (pip install wmi + run LibreHardwareMonitor as admin)'}")
    else:
        print("  Temp src  : psutil sensors")
    if syslog_on:
        proto = cfg.get("syslog", "protocol").upper()
        print(f"  Syslog    : {cfg.get('syslog', 'host')}:{cfg.get('syslog', 'port')} ({proto})")
    else:
        print("  Syslog    : disabled  (set enabled=true in config.ini)")
    print("=" * 62)
    print("  Press Ctrl+C to stop.\n")


def run(args: argparse.Namespace, cfg: configparser.ConfigParser) -> None:
    """
    Main monitoring loop.

    Initialises all output channels (text log, CSV file, syslog connector),
    performs a warm-up psutil poll to prime the CPU percentage counter,
    then collects and records metrics every *interval* seconds until the
    user presses Ctrl+C (SIGINT).

    The text log and CSV are opened in append mode so that restarting the
    monitor does not overwrite historical data.

    Args:
        args (argparse.Namespace):      Parsed command-line arguments.
        cfg  (configparser.ConfigParser): Loaded configuration.
    """
    disk_path = get_disk_path(cfg)
    write_csv = cfg.getboolean("monitor", "write_csv", fallback=True) and not args.no_csv
    log_path  = os.path.abspath(cfg.get("monitor", "log_file"))
    csv_path  = os.path.abspath(cfg.get("monitor", "csv_file"))

    print_startup_banner(args, cfg, disk_path)

    # ---- Syslog connector ---------------------------------------------------
    syslog = SyslogConnector(cfg)

    # ---- CSV setup ----------------------------------------------------------
    csv_file   = None
    csv_writer = None

    if write_csv:
        needs_header = not os.path.exists(csv_path)
        csv_file     = open(csv_path, "a", newline="", encoding="utf-8")
        csv_writer   = csv.DictWriter(csv_file, fieldnames=CSV_FIELDNAMES)
        if needs_header:
            csv_writer.writeheader()

    # ---- Warm-up poll -------------------------------------------------------
    # psutil.cpu_percent() returns 0.0 on the very first call because it has
    # no prior measurement to compare against. One dummy call here ensures
    # the first logged value is real.
    psutil.cpu_percent(interval=None)

    prev_disk: dict  = {}
    prev_net:  dict  = {}
    prev_time: float = 0.0

    if (di := psutil.disk_io_counters()):
        prev_disk = {"read_bytes": di.read_bytes, "write_bytes": di.write_bytes}
    if (ni := psutil.net_io_counters()):
        prev_net  = {"bytes_sent": ni.bytes_sent, "bytes_recv": ni.bytes_recv}
    prev_time = time.time()

    # ---- Main loop ----------------------------------------------------------
    try:
        while True:
            time.sleep(args.interval)

            metrics, prev_disk, prev_net, prev_time = collect_metrics(
                prev_disk, prev_net, prev_time, disk_path
            )

            line = format_human_line(metrics)
            print(line)

            # Text log (append)
            with open(log_path, "a", encoding="utf-8") as lf:
                lf.write(line + "\n")

            # CSV log (append)
            # extra_temps is a dict at runtime; serialize to "k=v;k=v" for CSV.
            if csv_writer and csv_file:
                csv_row = dict(metrics)
                et = csv_row.get("extra_temps") or {}
                csv_row["extra_temps"] = ";".join(f"{k}={v}" for k, v in et.items())
                csv_writer.writerow(csv_row)
                csv_file.flush()

            # Syslog forwarding
            if syslog.enabled:
                syslog.send(
                    format_syslog_message(
                        metrics,
                        tag=cfg.get("syslog", "tag", fallback="yagmon"),
                    )
                )

    except KeyboardInterrupt:
        print("\n[INFO] Monitor stopped by user.")
    finally:
        if csv_file:
            csv_file.close()
        syslog.close()


# ==============================================================================
# CLI
# ==============================================================================

def parse_args() -> argparse.Namespace:
    """
    Parse and return command-line arguments.

    CLI flags take precedence over config file values where both are
    specified (e.g. ``--interval`` overrides ``interval_seconds`` in the INI).

    Returns:
        argparse.Namespace: Object with attributes for each defined argument.
    """
    parser = argparse.ArgumentParser(
        description=(
            "Cross-platform yagmon with optional Syslog forwarding.\n"
            "Author: Erwin Erkinger  -  free to use, a mention is appreciated."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--config", default="config.ini",
        help="Path to INI config file (default: config.ini, auto-created if missing)"
    )
    parser.add_argument(
        "--interval", type=float, default=None,
        help="Sampling interval in seconds (overrides config file value)"
    )
    parser.add_argument(
        "--no-csv", action="store_true",
        help="Disable CSV output for this session without editing the config"
    )
    return parser.parse_args()


def main() -> None:
    """
    Application entry point.

    Parses CLI arguments, loads (or auto-creates) the configuration file,
    applies CLI overrides, and delegates to :func:`run`.
    """
    args = parse_args()
    cfg  = load_or_create_config(args.config)

    # --interval CLI flag overrides config file setting
    if args.interval is None:
        args.interval = cfg.getfloat("monitor", "interval_seconds", fallback=2.0)

    run(args, cfg)


if __name__ == "__main__":
    main()

"""
tests/test_metrics.py
Unit tests for yagmon.py

Run with:
    pip install pytest
    pytest tests/test_metrics.py -v

    # Windows-specific tests only:
    pytest tests/test_metrics.py -v -k "Windows"

    # Skip Windows-specific tests on Linux/macOS:
    pytest tests/test_metrics.py -v -k "not Windows"

Author: Erwin Erkinger
"""

import configparser
import os
import sys
import tempfile
import unittest.mock as mock

import pytest

# ---------------------------------------------------------------------------
# Make the project root importable so we can import yagmon directly
# ---------------------------------------------------------------------------
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import yagmon as sm


# ===========================================================================
# Fixtures
# ===========================================================================

@pytest.fixture
def sample_metrics() -> dict:
    """A complete metrics dict as returned by collect_metrics()."""
    return {
        "timestamp":       "2026-06-18 12:00:00",
        "cpu_load_%":      23.5,
        "cpu_freq_MHz":    3600.0,
        "cpu_temp_C":      55.2,
        "ram_used_GB":     7.42,
        "ram_total_GB":    15.87,
        "ram_%":           46.8,
        "disk_read_MB/s":  0.12,
        "disk_write_MB/s": 1.03,
        "disk_used_GB":    120.0,
        "disk_total_GB":   500.0,
        "disk_%":          24.0,
        "net_sent_MB/s":   0.05,
        "net_recv_MB/s":   0.33,
        "platform":        "Linux",
        "hostname":        "testhost",
    }


@pytest.fixture
def metrics_no_temp(sample_metrics) -> dict:
    """Metrics dict where CPU temperature is unavailable."""
    m = dict(sample_metrics)
    m["cpu_temp_C"] = None
    m["cpu_freq_MHz"] = None
    return m


@pytest.fixture
def default_cfg() -> configparser.ConfigParser:
    """ConfigParser loaded with the built-in DEFAULT_CONFIG values."""
    cfg = configparser.ConfigParser()
    cfg.read_dict(sm.DEFAULT_CONFIG)
    return cfg


# ===========================================================================
# format_human_line
# ===========================================================================

class TestFormatHumanLine:
    def test_contains_timestamp(self, sample_metrics):
        line = sm.format_human_line(sample_metrics)
        assert "2026-06-18 12:00:00" in line

    def test_contains_cpu_load(self, sample_metrics):
        line = sm.format_human_line(sample_metrics)
        assert "23.5%" in line

    def test_contains_cpu_freq(self, sample_metrics):
        line = sm.format_human_line(sample_metrics)
        assert "3600 MHz" in line

    def test_contains_cpu_temp(self, sample_metrics):
        line = sm.format_human_line(sample_metrics)
        assert "55.2" in line

    def test_na_when_no_temp(self, metrics_no_temp):
        line = sm.format_human_line(metrics_no_temp)
        assert "N/A" in line

    def test_na_when_no_freq(self, metrics_no_temp):
        line = sm.format_human_line(metrics_no_temp)
        assert "N/A" in line

    def test_contains_ram(self, sample_metrics):
        line = sm.format_human_line(sample_metrics)
        assert "7.42" in line
        assert "15.87" in line

    def test_contains_disk_io(self, sample_metrics):
        line = sm.format_human_line(sample_metrics)
        assert "0.12" in line   # disk read
        assert "1.03" in line   # disk write

    def test_contains_network(self, sample_metrics):
        line = sm.format_human_line(sample_metrics)
        assert "0.05" in line   # net sent
        assert "0.33" in line   # net recv

    def test_single_line(self, sample_metrics):
        """Output must be a single line (no embedded newlines)."""
        line = sm.format_human_line(sample_metrics)
        assert "\n" not in line


# ===========================================================================
# format_syslog_message
# ===========================================================================

class TestFormatSyslogMessage:
    def test_starts_with_tag(self, sample_metrics):
        msg = sm.format_syslog_message(sample_metrics, tag="yagmon")
        assert msg.startswith("yagmon:")

    def test_contains_hostname(self, sample_metrics):
        msg = sm.format_syslog_message(sample_metrics, tag="yagmon")
        assert "host=testhost" in msg

    def test_contains_cpu_load(self, sample_metrics):
        msg = sm.format_syslog_message(sample_metrics, tag="yagmon")
        assert "cpu_load=23.5" in msg

    def test_temp_na_when_none(self, metrics_no_temp):
        msg = sm.format_syslog_message(metrics_no_temp, tag="yagmon")
        assert "cpu_temp_C=NA" in msg

    def test_contains_platform(self, sample_metrics):
        msg = sm.format_syslog_message(sample_metrics, tag="yagmon")
        assert "platform=Linux" in msg

    def test_key_value_format(self, sample_metrics):
        """All key=value pairs must be space-separated (no commas, no quotes)."""
        msg = sm.format_syslog_message(sample_metrics, tag="yagmon")
        import re
        pairs = re.findall(r"\w+=\S+", msg)
        assert len(pairs) >= 10, f"Expected >= 10 key=value pairs, got: {pairs}"

    def test_custom_tag(self, sample_metrics):
        msg = sm.format_syslog_message(sample_metrics, tag="myapp")
        assert msg.startswith("myapp:")


# ===========================================================================
# load_or_create_config
# ===========================================================================

class TestLoadOrCreateConfig:
    def test_creates_file_when_missing(self, tmp_path):
        cfg_path = str(tmp_path / "new_config.ini")
        assert not os.path.exists(cfg_path)
        sm.load_or_create_config(cfg_path)
        assert os.path.exists(cfg_path)

    def test_default_interval(self, tmp_path):
        cfg_path = str(tmp_path / "config.ini")
        cfg = sm.load_or_create_config(cfg_path)
        assert cfg.getfloat("monitor", "interval_seconds") == 2.0

    def test_default_syslog_disabled(self, tmp_path):
        cfg_path = str(tmp_path / "config.ini")
        cfg = sm.load_or_create_config(cfg_path)
        assert cfg.getboolean("syslog", "enabled") is False

    def test_existing_file_is_read(self, tmp_path):
        cfg_path = str(tmp_path / "custom.ini")
        with open(cfg_path, "w") as f:
            f.write("[monitor]\ninterval_seconds = 10\n")
        cfg = sm.load_or_create_config(cfg_path)
        assert cfg.getfloat("monitor", "interval_seconds") == 10.0

    def test_does_not_overwrite_existing(self, tmp_path):
        cfg_path = str(tmp_path / "config.ini")
        with open(cfg_path, "w") as f:
            f.write("[syslog]\nenabled = true\n")
        cfg = sm.load_or_create_config(cfg_path)
        assert cfg.getboolean("syslog", "enabled") is True


# ===========================================================================
# get_disk_path
# ===========================================================================

class TestGetDiskPath:
    def test_returns_string(self, default_cfg):
        path = sm.get_disk_path(default_cfg)
        assert isinstance(path, str)
        assert len(path) > 0

    def test_linux_default(self, default_cfg, monkeypatch):
        monkeypatch.setattr(sm, "IS_WINDOWS", False)
        path = sm.get_disk_path(default_cfg)
        assert path == "/"

    def test_windows_default(self, default_cfg, monkeypatch):
        monkeypatch.setattr(sm, "IS_WINDOWS", True)
        path = sm.get_disk_path(default_cfg)
        assert path == "C:\\"

    def test_custom_linux_path(self, monkeypatch):
        monkeypatch.setattr(sm, "IS_WINDOWS", False)
        cfg = configparser.ConfigParser()
        cfg.read_dict(sm.DEFAULT_CONFIG)
        cfg.set("monitor", "disk_path_linux", "/mnt/data")
        path = sm.get_disk_path(cfg)
        assert path == "/mnt/data"


# ===========================================================================
# SyslogConnector
# ===========================================================================

class TestSyslogConnector:
    def _make_connector(self, enabled: bool = False, protocol: str = "udp") -> sm.SyslogConnector:
        cfg = configparser.ConfigParser()
        cfg.read_dict(sm.DEFAULT_CONFIG)
        cfg.set("syslog", "enabled",  str(enabled).lower())
        cfg.set("syslog", "protocol", protocol)
        return sm.SyslogConnector(cfg)

    def test_disabled_by_default(self):
        c = self._make_connector(enabled=False)
        assert c.enabled is False

    def test_send_noop_when_disabled(self):
        """send() must return silently when disabled – no exception."""
        c = self._make_connector(enabled=False)
        c.send("test message")   # must not raise

    def test_close_noop_when_disabled(self):
        c = self._make_connector(enabled=False)
        c.close()               # must not raise

    def test_facility_resolved(self):
        c = self._make_connector()
        assert c.facility == sm.SYSLOG_FACILITIES["local0"]

    def test_level_resolved(self):
        c = self._make_connector()
        assert c.level == sm.SYSLOG_LEVELS["info"]

    def test_build_packet_contains_pri(self):
        c = self._make_connector()
        packet = c._build_packet("hello world")
        assert packet.startswith(b"<")
        assert b">" in packet

    def test_build_packet_contains_message(self):
        c = self._make_connector()
        packet = c._build_packet("hello world")
        assert b"hello world" in packet

    def test_build_packet_is_bytes(self):
        c = self._make_connector()
        packet = c._build_packet("test")
        assert isinstance(packet, bytes)


# ===========================================================================
# SYSLOG_FACILITIES / SYSLOG_LEVELS constants
# ===========================================================================

class TestConstants:
    def test_local0_facility(self):
        assert sm.SYSLOG_FACILITIES["local0"] == 16

    def test_local7_facility(self):
        assert sm.SYSLOG_FACILITIES["local7"] == 23

    def test_info_level(self):
        assert sm.SYSLOG_LEVELS["info"] == 6

    def test_emergency_level(self):
        assert sm.SYSLOG_LEVELS["emergency"] == 0

    def test_all_levels_present(self):
        expected = {"emergency", "alert", "critical", "error",
                    "warning", "notice", "info", "debug"}
        assert expected == set(sm.SYSLOG_LEVELS.keys())


# ===========================================================================
# Windows-specific tests
#
# These tests simulate the Windows environment using monkeypatching and mocks
# so they run on any OS without requiring actual WMI or Windows APIs.
# On a real Windows machine, run with:
#   pytest tests/test_metrics.py -v -k "Windows"
# ===========================================================================

class TestWindowsDiskPath:
    """get_disk_path() must return the Windows disk path when IS_WINDOWS is True."""

    def test_default_windows_path(self, monkeypatch):
        monkeypatch.setattr(sm, "IS_WINDOWS", True)
        cfg = configparser.ConfigParser()
        cfg.read_dict(sm.DEFAULT_CONFIG)
        assert sm.get_disk_path(cfg) == "C:\\"

    def test_custom_windows_path(self, monkeypatch):
        monkeypatch.setattr(sm, "IS_WINDOWS", True)
        cfg = configparser.ConfigParser()
        cfg.read_dict(sm.DEFAULT_CONFIG)
        cfg.set("monitor", "disk_path_windows", "D:\\")
        assert sm.get_disk_path(cfg) == "D:\\"

    def test_windows_ignores_linux_key(self, monkeypatch):
        """When IS_WINDOWS is True, the linux path key must have no effect."""
        monkeypatch.setattr(sm, "IS_WINDOWS", True)
        cfg = configparser.ConfigParser()
        cfg.read_dict(sm.DEFAULT_CONFIG)
        cfg.set("monitor", "disk_path_linux", "/mnt/data")
        assert sm.get_disk_path(cfg) == "C:\\"


class TestWindowsTemperatureDispatch:
    """
    get_cpu_temperature() dispatch logic on Windows.

    WMI is not available in the test environment, so we mock the WMI module
    and the helper functions to verify the correct call order:
      1. _temp_via_wmi_ohm  (OpenHardwareMonitor namespace)
      2. _temp_via_wmi_acpi (ACPI fallback)
      3. None               (if both fail)
    """

    def test_ohm_result_returned_when_available(self, monkeypatch):
        monkeypatch.setattr(sm, "IS_WINDOWS", True)
        monkeypatch.setattr(sm, "WMI_AVAILABLE", True)
        monkeypatch.setattr(sm, "_temp_via_wmi_ohm",  lambda: 61.5)
        monkeypatch.setattr(sm, "_temp_via_wmi_acpi", lambda: 55.0)
        assert sm.get_cpu_temperature() == 61.5

    def test_acpi_fallback_when_ohm_returns_none(self, monkeypatch):
        monkeypatch.setattr(sm, "IS_WINDOWS", True)
        monkeypatch.setattr(sm, "WMI_AVAILABLE", True)
        monkeypatch.setattr(sm, "_temp_via_wmi_ohm",  lambda: None)
        monkeypatch.setattr(sm, "_temp_via_wmi_acpi", lambda: 48.0)
        assert sm.get_cpu_temperature() == 48.0

    def test_none_when_both_wmi_sources_fail(self, monkeypatch):
        monkeypatch.setattr(sm, "IS_WINDOWS", True)
        monkeypatch.setattr(sm, "WMI_AVAILABLE", True)
        monkeypatch.setattr(sm, "_temp_via_wmi_ohm",  lambda: None)
        monkeypatch.setattr(sm, "_temp_via_wmi_acpi", lambda: None)
        assert sm.get_cpu_temperature() is None

    def test_none_when_wmi_not_available(self, monkeypatch):
        """Without the wmi package installed, temperature must fall back to None
        (not crash), because IS_WINDOWS=True but WMI_AVAILABLE=False."""
        monkeypatch.setattr(sm, "IS_WINDOWS", True)
        monkeypatch.setattr(sm, "WMI_AVAILABLE", False)
        # psutil has no temperature sensors in the test sandbox – patch it out
        monkeypatch.setattr(sm, "_temp_via_psutil", lambda: None)
        result = sm.get_cpu_temperature()
        assert result is None

    def test_psutil_not_called_on_windows_with_wmi(self, monkeypatch):
        """On Windows with WMI, psutil temperature path must never be reached."""
        monkeypatch.setattr(sm, "IS_WINDOWS", True)
        monkeypatch.setattr(sm, "WMI_AVAILABLE", True)
        monkeypatch.setattr(sm, "_temp_via_wmi_ohm",  lambda: 70.0)
        psutil_called = []
        monkeypatch.setattr(sm, "_temp_via_psutil", lambda: psutil_called.append(1) or 99.0)
        sm.get_cpu_temperature()
        assert psutil_called == [], "_temp_via_psutil must not be called on Windows with WMI"


class TestWindowsWmiOhmHelper:
    """
    _temp_via_wmi_ohm() must return None gracefully when the WMI namespace
    is unavailable (standard case in non-Windows or without OHM installed).
    """

    def test_returns_none_on_exception(self, monkeypatch):
        """Any exception inside the WMI call must be caught and return None."""
        # Simulate wmi module being importable but the namespace call failing
        fake_wmi_module = mock.MagicMock()
        fake_wmi_module.WMI.side_effect = Exception("namespace not found")
        monkeypatch.setattr(sm, "wmi", fake_wmi_module, raising=False)
        result = sm._temp_via_wmi_ohm()
        assert result is None

    def test_returns_average_of_cpu_sensors(self, monkeypatch):
        """When OHM exposes CPU sensors, _temp_via_wmi_ohm() returns their average."""
        sensor_a = mock.MagicMock(SensorType="Temperature", Name="CPU Core #1", Value=60.0)
        sensor_b = mock.MagicMock(SensorType="Temperature", Name="CPU Core #2", Value=62.0)
        sensor_c = mock.MagicMock(SensorType="Temperature", Name="GPU Core",    Value=80.0)  # must be excluded

        fake_wmi_instance = mock.MagicMock()
        fake_wmi_instance.Sensor.return_value = [sensor_a, sensor_b, sensor_c]

        fake_wmi_module = mock.MagicMock()
        fake_wmi_module.WMI.return_value = fake_wmi_instance

        monkeypatch.setattr(sm, "wmi", fake_wmi_module, raising=False)
        result = sm._temp_via_wmi_ohm()
        assert result == 61.0   # average of 60 and 62

    def test_ignores_non_cpu_sensors(self, monkeypatch):
        """GPU and other non-CPU temperature sensors must not influence the result."""
        gpu_sensor = mock.MagicMock(SensorType="Temperature", Name="GPU Core", Value=85.0)
        fan_sensor = mock.MagicMock(SensorType="Fan",         Name="CPU Fan",  Value=1200.0)

        fake_wmi_instance = mock.MagicMock()
        fake_wmi_instance.Sensor.return_value = [gpu_sensor, fan_sensor]

        fake_wmi_module = mock.MagicMock()
        fake_wmi_module.WMI.return_value = fake_wmi_instance

        monkeypatch.setattr(sm, "wmi", fake_wmi_module, raising=False)
        result = sm._temp_via_wmi_ohm()
        assert result is None


class TestWindowsWmiAcpiHelper:
    """_temp_via_wmi_acpi() converts tenths-of-Kelvin to Celsius correctly."""

    def test_converts_kelvin_to_celsius(self, monkeypatch):
        # 3031 * 0.1 - 273.15 = 303.1 - 273.15 = 29.95 → rounded to 30.0
        zone = mock.MagicMock(CurrentTemperature=3031)
        fake_wmi_instance = mock.MagicMock()
        fake_wmi_instance.MSAcpi_ThermalZoneTemperature.return_value = [zone]

        fake_wmi_module = mock.MagicMock()
        fake_wmi_module.WMI.return_value = fake_wmi_instance

        monkeypatch.setattr(sm, "wmi", fake_wmi_module, raising=False)
        result = sm._temp_via_wmi_acpi()
        assert result == round((3031 / 10.0) - 273.15, 1)

    def test_returns_none_when_no_zones(self, monkeypatch):
        fake_wmi_instance = mock.MagicMock()
        fake_wmi_instance.MSAcpi_ThermalZoneTemperature.return_value = []

        fake_wmi_module = mock.MagicMock()
        fake_wmi_module.WMI.return_value = fake_wmi_instance

        monkeypatch.setattr(sm, "wmi", fake_wmi_module, raising=False)
        result = sm._temp_via_wmi_acpi()
        assert result is None

    def test_returns_none_on_exception(self, monkeypatch):
        fake_wmi_module = mock.MagicMock()
        fake_wmi_module.WMI.side_effect = Exception("access denied")
        monkeypatch.setattr(sm, "wmi", fake_wmi_module, raising=False)
        result = sm._temp_via_wmi_acpi()
        assert result is None


class TestWindowsSyslogOnWindows:
    """
    Verify that SyslogConnector behaves correctly in a simulated Windows
    environment — particularly that it does not depend on a local syslog
    socket (which does not exist on Windows).
    """

    def _windows_cfg(self, protocol: str = "udp") -> configparser.ConfigParser:
        cfg = configparser.ConfigParser()
        cfg.read_dict(sm.DEFAULT_CONFIG)
        cfg.set("syslog", "enabled",  "false")
        cfg.set("syslog", "protocol", protocol)
        cfg.set("syslog", "host",     "192.168.1.100")
        cfg.set("syslog", "port",     "514")
        return cfg

    def test_connector_initialises_on_windows(self, monkeypatch):
        monkeypatch.setattr(sm, "IS_WINDOWS", True)
        conn = sm.SyslogConnector(self._windows_cfg())
        assert conn.enabled is False
        conn.close()

    def test_packet_has_correct_pri_for_local0_info(self, monkeypatch):
        """PRI = (facility * 8) + level = (16 * 8) + 6 = 134"""
        monkeypatch.setattr(sm, "IS_WINDOWS", True)
        conn = sm.SyslogConnector(self._windows_cfg())
        packet = conn._build_packet("test").decode()
        assert packet.startswith("<134>")

    def test_udp_send_on_windows(self, monkeypatch):
        """send() over UDP must not raise even in a simulated Windows context."""
        monkeypatch.setattr(sm, "IS_WINDOWS", True)
        cfg = self._windows_cfg(protocol="udp")
        cfg.set("syslog", "enabled", "true")

        # Intercept the actual socket send so the test doesn't need a real server
        sent_packets = []
        fake_sock = mock.MagicMock()
        fake_sock.sendto.side_effect = lambda data, addr: sent_packets.append(data)

        with mock.patch("socket.socket", return_value=fake_sock):
            conn = sm.SyslogConnector(cfg)
            conn.send("cpu_load=12.3")

        assert len(sent_packets) == 1
        assert b"cpu_load=12.3" in sent_packets[0]

    def test_tcp_send_on_windows(self, monkeypatch):
        """TCP send must append a newline to the packet (required by syslog over TCP)."""
        monkeypatch.setattr(sm, "IS_WINDOWS", True)
        cfg = self._windows_cfg(protocol="tcp")
        cfg.set("syslog", "enabled", "true")

        sent_data = []
        fake_sock = mock.MagicMock()
        fake_sock.__enter__ = lambda s: s
        fake_sock.__exit__ = mock.MagicMock(return_value=False)
        fake_sock.sendall.side_effect = lambda d: sent_data.append(d)

        with mock.patch("socket.create_connection", return_value=fake_sock):
            conn = sm.SyslogConnector(cfg)
            conn.send("cpu_load=12.3")

        assert len(sent_data) == 1
        assert sent_data[0].endswith(b"\n")


class TestWindowsFormatting:
    """
    On Windows, format_human_line() and format_syslog_message() must produce
    identical output structure regardless of OS — only the 'platform' field value differs.
    """

    @pytest.fixture
    def windows_metrics(self, sample_metrics):
        m = dict(sample_metrics)
        m["platform"] = "Windows"
        m["hostname"] = "WIN-TESTPC"
        return m

    def test_human_line_windows_platform(self, windows_metrics):
        line = sm.format_human_line(windows_metrics)
        # Output format is OS-independent; only the data values differ
        assert "23.5%" in line
        assert "55.2" in line

    def test_syslog_message_windows_platform(self, windows_metrics):
        msg = sm.format_syslog_message(windows_metrics, tag="yagmon")
        assert "platform=Windows" in msg
        assert "host=WIN-TESTPC" in msg

    def test_na_temp_windows(self, windows_metrics):
        """On Windows without OHM, temperature is N/A — must be handled gracefully."""
        windows_metrics["cpu_temp_C"] = None
        line = sm.format_human_line(windows_metrics)
        msg  = sm.format_syslog_message(windows_metrics, tag="yagmon")
        assert "N/A"           in line
        assert "cpu_temp_C=NA" in msg

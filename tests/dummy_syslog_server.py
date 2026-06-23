#!/usr/bin/env python3
# ==============================================================================
#  tests/dummy_syslog_server.py
#  Dummy Syslog Server for testing yagmon.py
# ==============================================================================
#
#  Author  : Erwin Erkinger
#  License : MIT – free to use for any purpose. A mention of the author
#            (Erwin Erkinger) is appreciated but not required.
#
#  Description:
#      A lightweight UDP + TCP syslog receiver that prints incoming messages
#      to stdout and optionally writes them to a file. Use this to verify
#      that yagmon.py forwards metrics correctly without needing a
#      real rsyslog installation.
#
#      The server parses the RFC 3164 PRI header and decodes the key=value
#      pairs produced by yagmon.py's format_syslog_message().
#
#  Usage:
#      # Start on non-privileged port (no root required)
#      python tests/dummy_syslog_server.py
#
#      # Custom host / port / output file
#      python tests/dummy_syslog_server.py --host 0.0.0.0 --port 5514 --out received.log
#
#      # Then configure yagmon.py:
#      #   [syslog]
#      #   enabled  = true
#      #   host     = 127.0.0.1
#      #   port     = 5514
#      #   protocol = udp
#
# ==============================================================================

import argparse
import re
import socket
import sys
import threading
import datetime

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

FACILITIES = {
    0: "kern",  1: "user",   2: "mail",   3: "daemon",
    4: "auth",  5: "syslog", 6: "lpr",    7: "news",
    8: "uucp",  9: "cron",
    16: "local0", 17: "local1", 18: "local2", 19: "local3",
    20: "local4", 21: "local5", 22: "local6", 23: "local7",
}

LEVELS = {
    0: "EMERGENCY", 1: "ALERT",   2: "CRITICAL", 3: "ERROR",
    4: "WARNING",   5: "NOTICE",  6: "INFO",      7: "DEBUG",
}

LEVEL_COLORS = {
    0: "\033[91m", 1: "\033[91m", 2: "\033[91m", 3: "\033[91m",
    4: "\033[93m", 5: "\033[96m", 6: "\033[92m", 7: "\033[90m",
}
RESET = "\033[0m"

# Regex for RFC 3164 PRI field:  <nnn>
PRI_RE = re.compile(r"^<(\d+)>")


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def decode_pri(pri_value: int) -> tuple[str, str, int, int]:
    """Decode a numeric PRI value into facility name, level name, and raw codes."""
    facility_code = pri_value >> 3
    level_code    = pri_value & 0x07
    facility_name = FACILITIES.get(facility_code, f"facility({facility_code})")
    level_name    = LEVELS.get(level_code,    f"level({level_code})")
    return facility_name, level_name, facility_code, level_code


def parse_yagmon_fields(message: str) -> dict:
    """
    Extract key=value pairs from a yagmon message body.

    Returns a dict of all parsed fields, or an empty dict if none are found.
    Handles values with or without quotes.
    """
    return dict(re.findall(r"(\w+)=([^\s]+)", message))


def parse_packet(raw: bytes) -> dict:
    """
    Parse a raw syslog packet (RFC 3164) into its components.

    Returns a dict with keys: pri, facility, level, level_code, header, message, fields.
    """
    try:
        text = raw.decode("utf-8", errors="replace").strip()
    except Exception:
        return {"raw": repr(raw), "error": "decode failed"}

    result = {
        "raw":      text,
        "pri":      None,
        "facility": "unknown",
        "level":    "UNKNOWN",
        "level_code": 6,
        "header":   "",
        "message":  text,
        "fields":   {},
    }

    m = PRI_RE.match(text)
    if m:
        pri_value = int(m.group(1))
        facility, level, _, level_code = decode_pri(pri_value)
        rest = text[m.end():]

        result["pri"]        = pri_value
        result["facility"]   = facility
        result["level"]      = level
        result["level_code"] = level_code

        # RFC 3164 header: "Mmm DD HH:MM:SS HOSTNAME " (up to 25 chars after PRI)
        # Try to split off timestamp + hostname
        parts = rest.split(" ", 3)
        if len(parts) >= 4:
            result["header"]  = " ".join(parts[:3])   # Mmm DD HH:MM:SS
            result["message"] = parts[3]               # rest is the message
        else:
            result["message"] = rest

    result["fields"] = parse_yagmon_fields(result["message"])
    return result


# ---------------------------------------------------------------------------
# Output / display
# ---------------------------------------------------------------------------

def format_parsed(parsed: dict, use_color: bool = True) -> str:
    """Format a parsed syslog record for human-readable stdout output."""
    now   = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    level = parsed.get("level", "UNKNOWN")
    lcode = parsed.get("level_code", 6)
    fac   = parsed.get("facility", "?")

    color = LEVEL_COLORS.get(lcode, "") if use_color else ""
    reset = RESET if use_color else ""

    header = f"{color}[{now}] [{fac}.{level}]{reset}"
    msg    = parsed.get("message", parsed.get("raw", ""))

    lines = [f"{header}  {msg}"]

    fields = parsed.get("fields", {})
    if fields:
        kv_str = "  ".join(f"{k}={v}" for k, v in fields.items())
        lines.append(f"  {'Fields:':10s} {kv_str}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Server threads
# ---------------------------------------------------------------------------

class UDPServer(threading.Thread):
    """Listens for syslog packets over UDP."""

    def __init__(self, host: str, port: int, handler):
        super().__init__(daemon=True, name="UDP-Syslog")
        self.host    = host
        self.port    = port
        self.handler = handler
        self._sock   = None

    def run(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        print(f"[UDP] Listening on {self.host}:{self.port}")
        while True:
            try:
                data, addr = self._sock.recvfrom(65535)
                self.handler(data, addr, "UDP")
            except OSError:
                break

    def stop(self):
        if self._sock:
            self._sock.close()


class TCPServer(threading.Thread):
    """Listens for syslog connections over TCP."""

    def __init__(self, host: str, port: int, handler):
        super().__init__(daemon=True, name="TCP-Syslog")
        self.host    = host
        self.port    = port
        self.handler = handler
        self._sock   = None

    def run(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.port))
        self._sock.listen(10)
        print(f"[TCP] Listening on {self.host}:{self.port}")
        while True:
            try:
                conn, addr = self._sock.accept()
                t = threading.Thread(
                    target=self._handle_client,
                    args=(conn, addr),
                    daemon=True,
                )
                t.start()
            except OSError:
                break

    def _handle_client(self, conn: socket.socket, addr):
        with conn:
            buf = b""
            while True:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if line:
                        self.handler(line, addr, "TCP")

    def stop(self):
        if self._sock:
            self._sock.close()


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------

class Stats:
    def __init__(self):
        self.total   = 0
        self.by_host = {}
        self._lock   = threading.Lock()

    def record(self, host: str):
        with self._lock:
            self.total += 1
            self.by_host[host] = self.by_host.get(host, 0) + 1

    def summary(self) -> str:
        lines = [f"  Total messages received: {self.total}"]
        for host, count in sorted(self.by_host.items()):
            lines.append(f"    {host:<30} {count:>6}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description=(
            "Dummy Syslog Server – receives and displays messages from yagmon.py.\n"
            "Author: Erwin Erkinger"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--host", default="0.0.0.0",
                        help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=5514,
                        help="UDP + TCP port to listen on (default: 5514, no root needed)")
    parser.add_argument("--out",  default=None,
                        help="Optional file to append received raw messages to")
    parser.add_argument("--no-color", action="store_true",
                        help="Disable ANSI color output")
    args = parser.parse_args()

    use_color = not args.no_color and sys.stdout.isatty()
    out_file  = open(args.out, "a", encoding="utf-8") if args.out else None
    stats     = Stats()

    print("=" * 60)
    print("  Dummy Syslog Server  -  by Erwin Erkinger")
    print("=" * 60)
    print(f"  Bind : {args.host}:{args.port}  (UDP + TCP)")
    if out_file:
        print(f"  Log  : {args.out}")
    print("  Press Ctrl+C to stop.\n")

    def handle(data: bytes, addr, proto: str):
        parsed  = parse_packet(data)
        src_ip  = addr[0]
        display = format_parsed(parsed, use_color=use_color)
        print(f"[{proto}] from {src_ip}:{addr[1]}")
        print(display)
        print()

        if out_file:
            ts = datetime.datetime.now().isoformat(sep=" ", timespec="milliseconds")
            out_file.write(f"{ts} [{proto}] {src_ip} {parsed.get('raw', '')}\n")
            out_file.flush()

        stats.record(src_ip)

    udp = UDPServer(args.host, args.port, handle)
    tcp = TCPServer(args.host, args.port, handle)
    udp.start()
    tcp.start()

    try:
        udp.join()
    except KeyboardInterrupt:
        print("\n[INFO] Shutting down...")
    finally:
        udp.stop()
        tcp.stop()
        if out_file:
            out_file.close()
        print("\n" + "=" * 60)
        print("  Session Statistics")
        print("=" * 60)
        print(stats.summary())


if __name__ == "__main__":
    main()

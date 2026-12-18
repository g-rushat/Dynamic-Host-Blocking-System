#!/usr/bin/env python3
"""
Defaults:
    Listen address: 0.0.0.0
    Port: 5000
    Alert threshold: more than 10 connections from one IP in 10 seconds

This program detects and logs suspicious connection rates, then requests a
source-IP block from the local OS-Ken controller REST API.
"""
import argparse
import csv
import socket
import threading
import time
import json
import urllib.error
import urllib.request
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path

LOG_FILE = Path("connection_log.csv")
WINDOW_SECONDS = 10
THRESHOLD = 10
CONTROLLER_BLOCK_URL = "http://127.0.0.1:8080/block"
CONTROLLER_TIMEOUT_SECONDS = 3


class ConnectionDetector:
    def __init__(self, threshold: int, window_seconds: int, log_file: Path):
        self.threshold = threshold
        self.window_seconds = window_seconds
        self.log_file = log_file
        self.events = defaultdict(deque)
        self.alerted = set()
        self.lock = threading.Lock()
        self._ensure_log()

    def _ensure_log(self):
        if not self.log_file.exists():
            with self.log_file.open("w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(["timestamp_utc", "source_ip", "event", "connections_in_window", "details"])

    def _log(self, ip: str, event: str, count: int, details: str = ""):
        timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.log_file.open("a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow([timestamp, ip, event, count, details])

    def record_connection(self, ip: str) -> bool:
        """Return True only when this connection newly crosses the threshold."""
        now = time.monotonic()
        with self.lock:
            times = self.events[ip]
            times.append(now)
            while times and now - times[0] > self.window_seconds:
                times.popleft()

            count = len(times)
            self._log(ip, "CONNECTION", count, f"window={self.window_seconds}s")

            if count > self.threshold and ip not in self.alerted:
                self.alerted.add(ip)
                self._log(ip, "SUSPICIOUS", count, f"threshold={self.threshold}/{self.window_seconds}s")
                print(
                    f"\n[ALERT] Suspicious activity from {ip}: "
                    f"{count} connections in {self.window_seconds} seconds "
                    f"(threshold: {self.threshold}).",
                    flush=True,
                )
                return True

            # Permit a future alert if this IP's rate drops below threshold
            # and later crosses it again.
            if count <= self.threshold:
                self.alerted.discard(ip)
            return False


def request_controller_block(ip: str) -> bool:
    """Ask the local SDN controller to drop packets sourced from ip."""
    payload = json.dumps({"ip": ip}).encode("utf-8")
    request = urllib.request.Request(
        CONTROLLER_BLOCK_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=CONTROLLER_TIMEOUT_SECONDS) as response:
            result = json.loads(response.read().decode("utf-8"))
        if not result.get("ok"):
            print(f"[BLOCK ERROR] Controller rejected block request for {ip}: {result}", flush=True)
            return False
        switches_updated = result.get("switches_updated", 0)
        if switches_updated > 0:
            print(
                f"[BLOCKED] Controller installed the block for {ip}; "
                f"switches_updated={switches_updated}",
                flush=True,
            )
        else:
            print(
                f"[BLOCK PENDING] Controller recorded the block for {ip}, "
                "but no switch is currently connected.",
                flush=True,
            )
        return True
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        print(f"[BLOCK ERROR] Could not contact controller for {ip}: {exc}", flush=True)
        return False


def handle_client(conn: socket.socket, address, detector: ConnectionDetector):
    ip, source_port = address[0], address[1]
    try:
        conn.settimeout(2)
        data = conn.recv(1024)
        newly_suspicious = detector.record_connection(ip)
        message = data.decode("utf-8", errors="replace").strip() if data else "(no message)"
        print(f"[CONNECTION] {ip}:{source_port} | message={message!r}", flush=True)
        if newly_suspicious:
            # The detector runs on the Ubuntu host, so it can reach the
            # controller's loopback REST API directly.
            block_started = time.monotonic()
            blocked = request_controller_block(ip)
            elapsed_ms = (time.monotonic() - block_started) * 1000
            if blocked:
                print(f'[METRIC] Detection-to-block request time for {ip}: {elapsed_ms:.2f} ms', flush=True)
            if blocked:
                conn.sendall(b"ALERT: suspicious activity detected; host blocked\n")
            else:
                conn.sendall(b"ALERT: suspicious activity detected; block request failed\n")
        else:
            conn.sendall(b"OK: connection received\n")
    except (ConnectionError, OSError) as exc:
        print(f"[ERROR] Connection with {ip}:{source_port}: {exc}", flush=True)
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="TCP connection-rate detector")
    parser.add_argument("--host", default="0.0.0.0", help="IP address to listen on (default: all interfaces)")
    parser.add_argument("--port", type=int, default=5000, help="TCP port (default: 5000)")
    parser.add_argument("--threshold", type=int, default=THRESHOLD,
                        help=f"maximum normal connections per window (default: {THRESHOLD})")
    parser.add_argument("--window", type=int, default=WINDOW_SECONDS,
                        help=f"window length in seconds (default: {WINDOW_SECONDS})")
    parser.add_argument("--log", default=str(LOG_FILE), help="CSV log filename")
    args = parser.parse_args()

    detector = ConnectionDetector(args.threshold, args.window, Path(args.log))
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

    try:
        server.bind((args.host, args.port))
        server.listen()
        print(f"TCP detector listening on {args.host}:{args.port}")
        print(f"Alert when a source IP exceeds {args.threshold} connections in {args.window}s")
        print(f"Logging to: {Path(args.log).resolve()}")
        print("Press Ctrl+C to stop.\n")

        while True:
            conn, address = server.accept()
            threading.Thread(
                target=handle_client,
                args=(conn, address, detector),
                daemon=True,
            ).start()
    except KeyboardInterrupt:
        print("\nStopping TCP detector.")
    finally:
        server.close()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
Examples:
    python client.py --host 127.0.0.1
    python client.py --host 127.0.0.1 --count 15 --interval 0.2
    python client.py --host 10.0.0.1 --count 15 --interval 0.2

For the integrated Mininet topology, run this client from h2 and target
the host-facing bridge address 10.0.0.254 where server.py listens.
"""
import argparse
import socket
import time


def main():
    parser = argparse.ArgumentParser(description="Generate TCP connections for testing")
    parser.add_argument("--host", default="127.0.0.1", help="server IP address")
    parser.add_argument("--port", type=int, default=5000, help="server TCP port")
    parser.add_argument("--count", type=int, default=1, help="number of connections to make")
    parser.add_argument("--interval", type=float, default=1.0, help="seconds between connections")
    parser.add_argument("--message", default="hello", help="message sent on each connection")
    args = parser.parse_args()

    if args.count < 1:
        parser.error("--count must be at least 1")
    if args.interval < 0:
        parser.error("--interval cannot be negative")

    for number in range(1, args.count + 1):
        try:
            with socket.create_connection((args.host, args.port), timeout=3) as client:
                client.sendall(args.message.encode("utf-8"))
                response = client.recv(1024).decode("utf-8", errors="replace").strip()
                print(f"[{number}/{args.count}] {response}")
        except OSError as exc:
            print(f"[{number}/{args.count}] Connection failed: {exc}")
            break

        if number < args.count and args.interval:
            time.sleep(args.interval)


if __name__ == "__main__":
    main()

# Dynamic Host Blocking System

A software-defined networking system that monitors TCP connection rates, identifies hosts exceeding a configurable threshold, and requests traffic blocking through an OpenFlow controller.

The system combines a Python TCP connection detector, a traffic-generation client, a Mininet network topology, an Open vSwitch (OVS) switch, and an OS-Ken controller using OpenFlow 1.3.

## Overview

The detector tracks TCP connections by source IP address. By default, it raises an alert when a source exceeds 10 connections within a rolling 10-second window. When a threshold crossing occurs, the detector sends a request to the controller's local REST API. The controller installs a flow rule that drops IPv4 traffic originating from the specified address.

The supplied topology contains three hosts connected to one Open vSwitch bridge:

- `h1` — `10.0.0.1/24`
- `h2` — `10.0.0.2/24`
- `h3` — `10.0.0.3/24`

The bridge interface is assigned `10.0.0.254/24`, providing a reachable address for the detector running on the Ubuntu host.

## Architecture

```text
                         Mininet network
              ┌─────────┐  ┌─────────┐  ┌─────────┐
              │   h1    │  │   h2    │  │   h3    │
              │10.0.0.1 │  │10.0.0.2 │  │10.0.0.3 │
              └────┬────┘  └────┬────┘  └────┬────┘
                   └────────────┼────────────┘
                           ┌────┴────┐
                           │   s1    │
                           │   OVS   │
                           └────┬────┘
                                │
                    10.0.0.254/24 (bridge)
                                │
                    ┌───────────▼───────────┐
                    │    TCP Detector       │
                    │    0.0.0.0:5000       │
                    └───────────┬───────────┘
                                │ HTTP REST
                                │ 127.0.0.1:8080
                    ┌───────────▼───────────┐
                    │   OS-Ken Controller   │
                    │   OpenFlow 1.3        │
                    └───────────┬───────────┘
                                │ OpenFlow
                                │ 127.0.0.1:6653
                                └──────► OVS
```

## Detection and blocking workflow

1. A Mininet host opens TCP connections to `10.0.0.254:5000`.
2. The detector records each connection against its source IP address.
3. Connection timestamps are maintained in a rolling time window.
4. When the number of connections from one source exceeds the configured threshold, the detector raises an alert.
5. The detector sends a `POST /block` request to the controller at `127.0.0.1:8080`.
6. The controller validates the IPv4 address and installs an OpenFlow 1.3 drop rule matching IPv4 packets with that source address.
7. Traffic from the blocked source is dropped by the switch. Traffic from other sources is not matched by that source-specific rule.
8. An explicit `POST /unblock` request removes the corresponding drop rule.

Automatic timed unblocking is not implemented. Recovery is initiated manually through the controller API.

## Components

### TCP connection detector

`src/detector/server.py`

- Listens for TCP connections on `0.0.0.0:5000` by default.
- Handles client connections in separate threads.
- Tracks connection timestamps independently for each source IP.
- Uses a rolling 10-second window and a default threshold of 10 connections.
- Logs connection events and threshold crossings to a CSV file.
- Sends a block request to the controller when a source newly crosses the threshold.
- Reports the elapsed time for the detector's block-request operation.

The threshold and window can be changed through command-line arguments.

### TCP traffic generator

`src/detector/client.py`

Generates TCP connections to a specified server address and port. The number of connections, interval between attempts, and message can be configured through command-line arguments.

### SDN controller

`src/controller/controller_osken.py`

- Uses OS-Ken and OpenFlow 1.3.
- Learns source MAC addresses and switch ports for forwarding.
- Tracks connected switch datapaths.
- Exposes a local HTTP REST API on `127.0.0.1:8080`.
- Installs source-IP drop rules when a block request is received.
- Removes the corresponding source-IP rule when an unblock request is received.
- Reinstalls recorded blocks when a switch reconnects.

### Mininet topology

`src/topology/topology.py`

Creates three Mininet hosts connected to one Open vSwitch switch. The switch connects to the controller at `127.0.0.1:6653`. The topology assigns `10.0.0.254/24` to the switch interface so that Mininet hosts can reach the detector running on the Ubuntu host.

## Controller API

The controller exposes the following endpoints on `127.0.0.1:8080`.

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/status` | Returns the currently blocked IP addresses |
| `POST` | `/block` | Adds a source-IP drop rule |
| `POST` | `/unblock` | Removes a source-IP drop rule |

The POST endpoints accept a JSON body containing an IPv4 address:

```json
{
  "ip": "10.0.0.2"
}
```

## Network configuration

| Component | Address | Purpose |
|---|---|---|
| Mininet host `h1` | `10.0.0.1/24` | Connectivity test host |
| Mininet host `h2` | `10.0.0.2/24` | Traffic source and block target |
| Mininet host `h3` | `10.0.0.3/24` | Unaffected-host connectivity test |
| OVS bridge interface `s1` | `10.0.0.254/24` | Reachable detector address |
| TCP detector | `0.0.0.0:5000` | TCP connection listener |
| OpenFlow controller | `127.0.0.1:6653` | Switch-controller connection |
| Controller REST API | `127.0.0.1:8080` | Local block-management API |

## Technology stack

- Python 3
- TCP sockets and multithreading
- Mininet
- Open vSwitch
- OS-Ken
- OpenFlow 1.3
- HTTP REST API
- CSV logging

## Limitations

- Detection is based on connection rate per source IP; it is not a general-purpose intrusion detection system.
- The supplied topology contains three hosts and one switch. Its behaviour should not be treated as a production-scale performance evaluation.
- The controller REST API is bound to loopback and has no authentication. It is intended for the local detector-controller setup.
- Unblocking is manual; no timed block expiration is implemented.
- The reported detection-to-block-request duration measures the detector's request operation. It is not a precise measurement of switch rule installation or end-to-end enforcement latency.

See [EXECUTION.md](EXECUTION.md) for installation, startup, operation, verification, and shutdown instructions.

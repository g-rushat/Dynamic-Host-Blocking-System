# Execution Guide

This guide describes how to install and run the system in an Ubuntu environment.

## 1. Environment requirements

Use a full Ubuntu installation or Ubuntu virtual machine with Linux network namespaces and Open vSwitch support. Mininet and OVS depend on Linux networking features; restricted environments may not support the topology correctly.

The environment used during development was reported as:

- Python 3.12.3
- Mininet 2.3.0
- Open vSwitch 3.3.9

Other versions may work, but compatibility should be checked.

## 2. Install dependencies

Update package lists and install the required packages:

```bash
sudo apt update
sudo apt install -y mininet openvswitch-switch python3 python3-pip python3-venv python3-os-ken curl
sudo systemctl enable --now openvswitch-switch
```

Verify the installations:

```bash
python3 --version
sudo mn --version
ovs-vsctl --version
python3 -c "import os_ken; print('OS-Ken import OK')"
curl --version
```

If `python3-os-ken` is unavailable for the Ubuntu release, check the distribution version and package availability before attempting to install a different controller version. The controller launch method below uses the OS-Ken package and `AppManager.run_apps`.

## 3. Repository layout

Open a terminal in the repository root. The commands below assume this structure:

```text
dynamic-host-blocking-system/
├── src/
│   ├── detector/
│   │   ├── server.py
│   │   └── client.py
│   ├── controller/
│   │   └── controller_osken.py
│   └── topology/
│       └── topology.py
└── scripts/
```

If using the supplied shell scripts, make them executable once:

```bash
chmod +x scripts/*.sh
```

## 4. Start the controller

Open Terminal 1. From the repository root:

```bash
cd src/controller
sudo python3 -c "from os_ken.base.app_manager import AppManager; AppManager.run_apps(['controller_osken'])"
```

Expected startup messages include:

```text
REST API listening on 127.0.0.1:8080
Dynamic Host Blocking controller initialized (OpenFlow 1.3)
```

Leave this terminal running.

## 5. Start the Mininet topology

Open Terminal 2. From the repository root:

```bash
cd src/topology
sudo python3 topology.py
```

Wait for the `mininet>` prompt. The topology creates hosts `h1`, `h2`, and `h3`, connects them to switch `s1`, and assigns `10.0.0.254/24` to the switch interface.

At the `mininet>` prompt, check initial connectivity:

```text
pingall
h2 ping -c 2 10.0.0.254
```

The hosts should initially communicate, and `h2` should be able to reach `10.0.0.254`. Do not continue if the bridge address is unreachable.

Leave the Mininet CLI running.

## 6. Start the TCP detector

Open Terminal 3. From the repository root:

```bash
cd src/detector
python3 server.py
```

Expected startup output:

```text
TCP detector listening on 0.0.0.0:5000
Alert when a source IP exceeds 10 connections in 10s
```

The detector runs on the Ubuntu host, not inside a Mininet host. It listens on all interfaces so Mininet hosts can connect through `10.0.0.254`. Its controller REST request goes to `127.0.0.1:8080`.

The detector writes `connection_log.csv` in its current working directory unless another log path is supplied with `--log`.

## 7. Generate TCP traffic

At the `mininet>` prompt in Terminal 2, run the client from `h2`.

Use the absolute path to the repository on your Ubuntu filesystem. Replace `/absolute/path/to/dynamic-host-blocking-system` below with the actual path:

```text
h2 python3 /absolute/path/to/dynamic-host-blocking-system/src/detector/client.py --host 10.0.0.254 --port 5000 --count 15 --interval 0.2
```

The client attempts 15 connections, with 0.2 seconds between attempts.

Expected sequence:

1. The detector logs connections from `10.0.0.2`.
2. When the source exceeds 10 connections within 10 seconds, the detector prints an `[ALERT]` message.
3. The detector sends a block request to the controller.
4. If a switch is connected, the controller reports the number of switches updated.
5. Subsequent traffic sourced from `h2` is dropped after the flow rule is installed. A later client connection may therefore fail.

The threshold-crossing connection's response may also be affected by the rule being installed. Use the detector/controller logs and controller status endpoint to confirm the block.

## 8. Check controller status

From a normal Ubuntu terminal, not the Mininet prompt:

```bash
curl -s http://127.0.0.1:8080/status
```

The JSON response should include `10.0.0.2` in `blocked_ips` after the block request has been processed.

A block response with `switches_updated` equal to zero means the controller recorded the block but no switch was connected at that moment.

## 9. Verify blocking and unaffected connectivity

At the `mininet>` prompt:

```text
h2 ping -c 3 h1
h1 ping -c 3 h3
```

Expected behaviour:

- Traffic sourced from `h2` to `h1` is dropped by the source-IP rule.
- `h1` can still communicate with `h3`.

## 10. Unblock the host

From a normal Ubuntu terminal:

```bash
curl -s -X POST http://127.0.0.1:8080/unblock \
  -H 'Content-Type: application/json' \
  -d '{"ip":"10.0.0.2"}'
```

The response should indicate that the address was unblocked.

At the `mininet>` prompt, verify recovery:

```text
h2 ping -c 3 h1
pingall
```

Connectivity from `h2` should be restored.

## 11. Manual REST API commands

With the controller and topology running, the controller can also be operated directly:

Check status:

```bash
curl -s http://127.0.0.1:8080/status
```

Block an address:

```bash
curl -s -X POST http://127.0.0.1:8080/block \
  -H 'Content-Type: application/json' \
  -d '{"ip":"10.0.0.2"}'
```

Unblock an address:

```bash
curl -s -X POST http://127.0.0.1:8080/unblock \
  -H 'Content-Type: application/json' \
  -d '{"ip":"10.0.0.2"}'
```

## 12. Stop the system

1. Type `exit` at the Mininet prompt.
2. Press `Ctrl+C` in the detector terminal.
3. Press `Ctrl+C` in the controller terminal.

## Troubleshooting

| Problem | Check |
|---|---|
| `No module named os_ken` | Confirm `python3-os-ken` is installed and importable. |
| Controller port `6653` is unavailable | Check controller startup output before launching Mininet. |
| REST port `8080` refuses connections | Check that the controller process is running. |
| `switches_updated=0` | Confirm the Mininet switch has connected to the controller. |
| `h2` cannot ping `10.0.0.254` | Check that the topology added the bridge address to interface `s1`. |
| Detector cannot bind port `5000` | Check whether another detector process is already listening on that port. |
| Detector reports a block request error | Check the controller process and `127.0.0.1:8080` REST endpoint. |
| Detector logs a different source IP | Ensure the traffic generator command is executed by `h2` inside Mininet. |
| Host remains blocked | Send the `/unblock` request and check `/status`. |
| Mininet or OVS fails to start | Confirm OVS is running and execute topology with `sudo` in a supported Ubuntu environment. |

#!/usr/bin/env python3
"""Three-host Mininet topology connected to the local OS-Ken controller."""
from mininet.net import Mininet
from mininet.node import RemoteController, OVSSwitch
from mininet.cli import CLI
from mininet.log import setLogLevel, info
from mininet.link import TCLink


def main():
    net = Mininet(controller=None, switch=OVSSwitch, link=TCLink, autoSetMacs=True)
    info('*** Adding remote OS-Ken controller\n')
    net.addController('c0', controller=RemoteController,
                      ip='127.0.0.1', port=6653)

    info('*** Adding hosts\n')
    h1 = net.addHost('h1', ip='10.0.0.1/24')
    h2 = net.addHost('h2', ip='10.0.0.2/24')
    h3 = net.addHost('h3', ip='10.0.0.3/24')

    info('*** Adding OpenFlow 1.3 switch and links\n')
    s1 = net.addSwitch('s1', protocols='OpenFlow13')
    for host in (h1, h2, h3):
        net.addLink(host, s1)

    info('*** Starting network\n')
    net.start()

    # Give the Ubuntu host a reachable address on the Mininet LAN. The TCP
    # detector runs on the host and listens on 0.0.0.0:5000; Mininet hosts
    # connect to it through this OVS bridge address. The controller REST API
    # remains bound to host loopback at 127.0.0.1:8080.
    result = s1.cmd('ip addr replace 10.0.0.254/24 dev s1 && ip link set dev s1 up')
    info('*** Host-facing Mininet bridge address: 10.0.0.254/24\n')
    if result.strip():
        info('*** Bridge address command output: %s\n' % result)

    info('*** Topology is ready. Try: h1 ping -c 3 h2\n')
    info('*** Host IPs: h1=10.0.0.1, h2=10.0.0.2, h3=10.0.0.3\n')
    info('*** Type exit to stop Mininet.\n')
    try:
        CLI(net)
    finally:
        net.stop()


if __name__ == '__main__':
    setLogLevel('info')
    main()

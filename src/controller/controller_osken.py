#!/usr/bin/env python3
"""OS-Ken OpenFlow 1.3 controller for the Dynamic Host Blocking System.

Provides a local HTTP REST API:
  POST http://127.0.0.1:8080/block   {"ip":"10.0.0.2"}
  POST http://127.0.0.1:8080/unblock {"ip":"10.0.0.2"}
  GET  http://127.0.0.1:8080/status

The controller is launched using OS-Ken's AppManager.
"""
import ipaddress
import json
import logging

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from os_ken.base import app_manager
from os_ken.controller import ofp_event
from os_ken.controller.handler import CONFIG_DISPATCHER, MAIN_DISPATCHER, DEAD_DISPATCHER, set_ev_cls
from os_ken.ofproto import ofproto_v1_3
from os_ken.lib.packet import packet, ethernet, ether_types, ipv4

LOG = logging.getLogger('dynamic_host_blocking')
API_INSTANCE_NAME = 'dynamic_host_blocking_api_app'


def valid_ipv4(value):
    try:
        return str(ipaddress.IPv4Address(value))
    except (ipaddress.AddressValueError, TypeError):
        raise ValueError('ip must be a valid IPv4 address')


class DynamicHostBlockingController(app_manager.OSKenApp):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]

    def __init__(self, *args, **kwargs):
        super(DynamicHostBlockingController, self).__init__(*args, **kwargs)
        self.mac_to_port = {}       # dpid -> {MAC: port}
        self.datapaths = {}         # dpid -> datapath
        self.blocked_ips = set()
        handler = make_http_handler(self)
        self.http_server = ThreadingHTTPServer(('127.0.0.1', 8080), handler)
        self.http_thread = Thread(target=self.http_server.serve_forever, daemon=True)
        self.http_thread.start()
        self.logger.info('REST API listening on 127.0.0.1:8080')
        self.logger.info('Dynamic Host Blocking controller initialized (OpenFlow 1.3)')

    def add_flow(self, datapath, priority, match, actions=None, buffer_id=None):
        ofp = datapath.ofproto
        parser = datapath.ofproto_parser
        instructions = []
        if actions:
            instructions = [parser.OFPInstructionActions(ofp.OFPIT_APPLY_ACTIONS, actions)]
        kwargs = {'datapath': datapath, 'priority': priority,
                  'match': match, 'instructions': instructions}
        if buffer_id is not None:
            kwargs['buffer_id'] = buffer_id
        datapath.send_msg(parser.OFPFlowMod(**kwargs))

    def block_ip(self, ip):
        ip = valid_ipv4(ip)
        self.blocked_ips.add(ip)
        for datapath in list(self.datapaths.values()):
            parser = datapath.ofproto_parser
            match = parser.OFPMatch(eth_type=ether_types.ETH_TYPE_IP, ipv4_src=ip)
            # Empty action list means drop. High priority overrides normal forwarding.
            self.add_flow(datapath, 100, match, actions=[])
        self.logger.warning('BLOCK requested for %s; installed on %d switch(es)', ip, len(self.datapaths))
        return {'ok': True, 'action': 'blocked', 'ip': ip,
                'switches_updated': len(self.datapaths)}

    def unblock_ip(self, ip):
        ip = valid_ipv4(ip)
        self.blocked_ips.discard(ip)
        for datapath in list(self.datapaths.values()):
            ofp = datapath.ofproto
            parser = datapath.ofproto_parser
            match = parser.OFPMatch(eth_type=ether_types.ETH_TYPE_IP, ipv4_src=ip)
            # Remove only our priority-100 source-IP drop rule.
            datapath.send_msg(parser.OFPFlowMod(
                datapath=datapath, command=ofp.OFPFC_DELETE,
                out_port=ofp.OFPP_ANY, out_group=ofp.OFPG_ANY,
                priority=100, match=match))
        self.logger.info('UNBLOCK requested for %s', ip)
        return {'ok': True, 'action': 'unblocked', 'ip': ip}

    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def switch_features_handler(self, ev):
        datapath = ev.msg.datapath
        ofp = datapath.ofproto
        parser = datapath.ofproto_parser
        self.datapaths[datapath.id] = datapath
        # Send unknown packets to the controller for learning-switch forwarding.
        match = parser.OFPMatch()
        actions = [parser.OFPActionOutput(ofp.OFPP_CONTROLLER, ofp.OFPCML_NO_BUFFER)]
        self.add_flow(datapath, 0, match, actions)
        # Reinstall blocks if a switch reconnects after a host was blocked.
        for ip in self.blocked_ips:
            blocked_match = parser.OFPMatch(eth_type=ether_types.ETH_TYPE_IP, ipv4_src=ip)
            self.add_flow(datapath, 100, blocked_match, actions=[])
        self.logger.info('Switch connected: dpid=%s', datapath.id)

    @set_ev_cls(ofp_event.EventOFPStateChange, [MAIN_DISPATCHER, CONFIG_DISPATCHER])
    def state_change_handler(self, ev):
        datapath = ev.datapath
        if ev.state == MAIN_DISPATCHER:
            self.datapaths[datapath.id] = datapath
        elif ev.state == DEAD_DISPATCHER:
            self.datapaths.pop(datapath.id, None)
            self.mac_to_port.pop(datapath.id, None)

    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def packet_in_handler(self, ev):
        msg = ev.msg
        datapath = msg.datapath
        ofp = datapath.ofproto
        parser = datapath.ofproto_parser
        in_port = msg.match['in_port']
        pkt = packet.Packet(msg.data)
        eth = pkt.get_protocol(ethernet.ethernet)
        if eth is None or eth.ethertype == ether_types.ETH_TYPE_LLDP:
            return
        dpid = datapath.id
        self.mac_to_port.setdefault(dpid, {})
        self.mac_to_port[dpid][eth.src] = in_port
        out_port = self.mac_to_port[dpid].get(eth.dst, ofp.OFPP_FLOOD)
        actions = [parser.OFPActionOutput(out_port)]

        # Don't forward IPv4 packets from a blocked source, even before flow-table
        # processing catches up. The installed drop rule handles subsequent packets.
        ip_pkt = pkt.get_protocol(ipv4.ipv4)
        if ip_pkt and ip_pkt.src in self.blocked_ips:
            return

        if out_port != ofp.OFPP_FLOOD:
            match = parser.OFPMatch(in_port=in_port, eth_dst=eth.dst, eth_src=eth.src)
            if msg.buffer_id != ofp.OFP_NO_BUFFER:
                self.add_flow(datapath, 10, match, actions, msg.buffer_id)
                return
            self.add_flow(datapath, 10, match, actions)
        data = None if msg.buffer_id != ofp.OFP_NO_BUFFER else msg.data
        datapath.send_msg(parser.OFPPacketOut(
            datapath=datapath, buffer_id=msg.buffer_id, in_port=in_port,
            actions=actions, data=data))




def make_http_handler(controller):
    class BlockingHTTPHandler(BaseHTTPRequestHandler):
        def send_json(self, status, data):
            body = json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path != "/status":
                return self.send_json(404, {"ok": False, "error": "Not found"})
            self.send_json(200, {
                "ok": True,
                "blocked_ips": sorted(controller.blocked_ips)
            })

        def do_POST(self):
            if self.path not in ("/block", "/unblock"):
                return self.send_json(404, {"ok": False, "error": "Not found"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict) or "ip" not in payload:
                    raise ValueError('JSON body must contain an ip field')

                if self.path == "/block":
                    result = controller.block_ip(payload["ip"])
                else:
                    result = controller.unblock_ip(payload["ip"])

                self.send_json(200, result)
            except (ValueError, json.JSONDecodeError) as exc:
                self.send_json(400, {"ok": False, "error": str(exc)})
            except Exception:
                LOG.exception("REST request failed")
                self.send_json(500, {
                    "ok": False,
                    "error": "Internal controller error"
                })

        def log_message(self, format, *args):
            LOG.info("REST: " + format, *args)

    return BlockingHTTPHandler

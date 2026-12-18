#!/usr/bin/env python3
"""Ryu OpenFlow 1.3 controller for the Dynamic Host Blocking System.

Starts an HTTP API through Ryu's WSGI support:
  POST http://127.0.0.1:8080/block   {"ip":"10.0.0.2"}
  POST http://127.0.0.1:8080/unblock {"ip":"10.0.0.2"}
  GET  http://127.0.0.1:8080/status

Run with:
  ryu-manager --ofp-tcp-listen-port 6653 controller.py
"""
import ipaddress
import json
import logging

from ryu.app.wsgi import ControllerBase, WSGIApplication, route
from ryu.base import app_manager
from ryu.controller import ofp_event
from ryu.controller.handler import CONFIG_DISPATCHER, MAIN_DISPATCHER, DEAD_DISPATCHER, set_ev_cls
from ryu.ofproto import ofproto_v1_3
from ryu.lib.packet import packet, ethernet, ether_types, ipv4

LOG = logging.getLogger('dynamic_host_blocking')
API_INSTANCE_NAME = 'dynamic_host_blocking_api_app'


def valid_ipv4(value):
    try:
        return str(ipaddress.IPv4Address(value))
    except (ipaddress.AddressValueError, TypeError):
        raise ValueError('ip must be a valid IPv4 address')


class DynamicHostBlockingController(app_manager.RyuApp):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]
    _CONTEXTS = {'wsgi': WSGIApplication}

    def __init__(self, *args, **kwargs):
        super(DynamicHostBlockingController, self).__init__(*args, **kwargs)
        self.mac_to_port = {}       # dpid -> {MAC: port}
        self.datapaths = {}         # dpid -> datapath
        self.blocked_ips = set()
        wsgi = kwargs['wsgi']
        wsgi.register(BlockingAPI, {API_INSTANCE_NAME: self})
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


class BlockingAPI(ControllerBase):
    """Small local REST interface used by the Part 3 integration."""
    def __init__(self, req, link, data, **config):
        super(BlockingAPI, self).__init__(req, link, data, **config)
        self.controller = data[API_INSTANCE_NAME]

    @route('blocking_status', '/status', methods=['GET'])
    def status(self, req, **kwargs):
        body = json.dumps({'ok': True, 'blocked_ips': sorted(self.controller.blocked_ips)})
        return self._response(200, body)

    @route('blocking_block', '/block', methods=['POST'])
    def block(self, req, **kwargs):
        return self._perform(req, self.controller.block_ip)

    @route('blocking_unblock', '/unblock', methods=['POST'])
    def unblock(self, req, **kwargs):
        return self._perform(req, self.controller.unblock_ip)

    def _perform(self, req, operation):
        try:
            payload = req.json if req.body else {}
            if not isinstance(payload, dict) or 'ip' not in payload:
                raise ValueError('JSON body must contain an "ip" field')
            result = operation(payload['ip'])
            return self._response(200, json.dumps(result))
        except (ValueError, json.JSONDecodeError) as exc:
            return self._response(400, json.dumps({'ok': False, 'error': str(exc)}))
        except Exception as exc:
            LOG.exception('Controller API request failed')
            return self._response(500, json.dumps({'ok': False, 'error': 'internal controller error'}))

    @staticmethod
    def _response(status, body):
        from webob import Response
        return Response(status=status, content_type='application/json', charset='utf-8', body=body.encode('utf-8'))

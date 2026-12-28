"""BGP and OSPF neighbours over SNMP (#395), against a pretend agent."""
from __future__ import annotations

from unittest import mock

from django.test import SimpleTestCase

from danbyte_checks import snmp_facts
from danbyte_checks.snmp_routing import fetch_routing_sync

from .tests_mac_collector import FakeAgent, walk

BGP = """
.1.3.6.1.2.1.15.3.1.2.10.0.0.9 = INTEGER: established(6)
.1.3.6.1.2.1.15.3.1.2.10.0.0.10 = INTEGER: active(3)
.1.3.6.1.2.1.15.3.1.3.10.0.0.9 = INTEGER: start(2)
"""
V6 = "32.1.13.184.0.0.0.0.0.0.0.0.0.0.0.9"
CISCO = f"""
.1.3.6.1.4.1.9.9.187.1.2.5.1.3.1.4.10.0.0.9 = INTEGER: established(6)
.1.3.6.1.4.1.9.9.187.1.2.5.1.3.2.16.{V6} = INTEGER: established(6)
.1.3.6.1.4.1.9.9.187.1.2.5.1.3.2.16.{V6[:-1]}8 = INTEGER: idle(1)
"""
OSPF = """
.1.3.6.1.2.1.14.10.1.6.10.0.0.8.0 = INTEGER: full(8)
.1.3.6.1.2.1.14.10.1.6.10.0.0.7.0 = INTEGER: twoWay(4)
.1.3.6.1.2.1.14.10.1.6.10.0.0.6.0 = INTEGER: exchange(6)
.1.3.6.1.2.1.191.1.9.1.8.3.0.167772161 = INTEGER: full(8)
"""


class Routing(SimpleTestCase):
    def read(self, agent, secret="public"):
        with mock.patch.object(snmp_facts, "_load_pysnmp", return_value=agent):
            return fetch_routing_sync("192.0.2.1", "v2c", {}, {"community": secret}, 200)

    def test_what_is_up(self):
        self.assertEqual(self.read(FakeAgent(walk(BGP, CISCO, OSPF))), {
            "bgp": ["10.0.0.9", "2001:db8::9"],
            "ospf": ["10.0.0.7", "10.0.0.8", "router 10.0.0.1"]})

    def test_a_switch_without_routing(self):
        self.assertEqual(self.read(FakeAgent(walk(".1.3.6.1.2.1.1.5.0 = STRING: \"sw\""))),
                         {"bgp": [], "ospf": []})

    def test_no_answer_is_not_no_neighbours(self):
        self.assertIsNone(self.read(FakeAgent(walk(BGP)), secret="wrong"))

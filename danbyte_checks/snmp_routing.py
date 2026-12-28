"""Which BGP and OSPF neighbours a device has up, read over SNMP (#395).

Read on its own, not with every poll (:func:`~danbyte_checks.snmp_facts.fetch_snmp`):
only a software upgrade asks, before and after.

* BGP: ``bgpPeerState`` (BGP4-MIB, IPv4), and ``cbgpPeer2State`` (CISCO-BGP4-MIB)
  for IPv6. Up is *established*.
* OSPF: ``ospfNbrState`` (OSPF-MIB) and ``ospfv3NbrState`` (OSPFV3-MIB). Up is
  *full* or *two-way*: two routers that are neither DR nor BDR stay two-way, and
  who is DR can change when one restarts.

These tables hold the default VRF. An agent without one of them has no rows.
"""
from __future__ import annotations

import asyncio
import ipaddress

from . import snmp_facts as facts

_BGP_PEER_STATE = "1.3.6.1.2.1.15.3.1.2"
_CBGP_PEER2_STATE = "1.3.6.1.4.1.9.9.187.1.2.5.1.3"
_OSPF_NBR_STATE = "1.3.6.1.2.1.14.10.1.6"
_OSPFV3_NBR_STATE = "1.3.6.1.2.1.191.1.9.1.8"

ESTABLISHED = "6"
ADJACENT = ("4", "8")  # twoWay, full
BUDGET_S = 20
ROWS = 5000


def _address(parts) -> str:
    try:
        return str(ipaddress.ip_address(bytes(int(p) for p in parts)))
    except ValueError:
        return ""


def _up(rows: dict, states, name) -> set[str]:
    return {n for index, row in rows.items()
            if row.get("state") in states and (n := name(index.split(".")))}


def _peer2(index) -> str:
    """The index is the type of the address, its length, and the address. One
    with a zone (link-local) ends with that, and is known without it."""
    size = 16 if index[0] in ("2", "4") else 4
    return _address(index[2:2 + size]) if len(index) >= 2 + size else ""


def parse(bgp: dict, cisco: dict, ospf: dict, ospfv3: dict) -> dict:
    """``{"bgp": [address], "ospf": [address or router id]}`` that are up. By
    what stays the same after a restart, so without interface numbers."""
    return {
        "bgp": sorted(_up(bgp, (ESTABLISHED,), _address) | _up(cisco, (ESTABLISHED,), _peer2)),
        "ospf": sorted(
            _up(ospf, ADJACENT, lambda i: _address(i[:4]))
            | _up(ospfv3, ADJACENT, lambda i: _router_id(i[-1]))),
    }


def _router_id(number: str) -> str:
    return f"router {ipaddress.IPv4Address(int(number))}"


async def fetch_routing(target, version, params, secret_params, timeout_ms=4000) -> dict | None:
    """What :func:`parse` gives, or None when a table wasn't read to its end:
    a neighbour that is not in half a table isn't down."""
    mod = facts._load_pysnmp()
    auth = facts._auth_data(version, params, secret_params, mod)
    transport = await mod.UdpTransportTarget.create(
        (target, int(params.get("port", 161))), timeout=max(timeout_ms / 1000, 0.2), retries=0)
    engine = mod.SnmpEngine()
    budget = facts._WalkBudget(BUDGET_S, ROWS)
    tables = []
    try:
        for oid in (_BGP_PEER_STATE, _CBGP_PEER2_STATE, _OSPF_NBR_STATE, _OSPFV3_NBR_STATE):
            rows, complete = await facts._walk_columns(
                mod, engine, auth, transport, {"state": oid}, max_rep=25,
                budget=budget, cap_rows=True)
            if not complete:
                return None
            tables.append(rows)
    finally:
        facts._close_engine(engine)
    return parse(*tables)


def fetch_routing_sync(target, version, params, secret_params, timeout_ms=4000) -> dict | None:
    return asyncio.run(fetch_routing(
        target, version, params or {}, secret_params or {}, timeout_ms))

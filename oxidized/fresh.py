"""A new backup now, and whether it came: a software upgrade waits for it before
it installs (#395). Danbyte asks Oxidized to take the node next and then looks in
its list of nodes until the time of the last backup is another one. Only the time
and the status are read, never the configuration."""
from __future__ import annotations

from django.core.cache import cache

from . import configs
from .client import OxidizedClient
from .models import OxidizedNodeLink
from .sync import split_full_name
from .versions import backup_time

#: The list is of all nodes, and a batch of devices asks for it together.
LIST_TTL = 10


def links_of(tenant, device_ids) -> dict:
    """``{device id: its node link}`` of the devices whose configuration
    Oxidized has. A proposed link doesn't count, as everywhere."""
    out: dict = {}
    for link in OxidizedNodeLink.objects.filter(
            tenant=tenant, device_id__in=list(device_ids), connection__tenant=tenant,
            connection__enabled=True, proposed=False,
    ).select_related("connection").order_by("connection__name"):
        out.setdefault(link.device_id, link)
    return out


def _node(link, *, new=False) -> dict | None:
    key = f"oxidized:nodes:v1:{link.connection_id}"
    rows = None if new else cache.get(key)
    if rows is None:
        rows = {}
        for node in OxidizedClient.for_connection(link.connection).nodes():
            last = node.get("last") if isinstance(node.get("last"), dict) else {}
            at = backup_time(node)
            rows[split_full_name(node)[0]] = {
                "at": at.isoformat() if at else "",
                "status": str(node.get("status") or last.get("status") or "")}
        cache.set(key, rows, LIST_TTL)
    return rows.get(link.full_name)


def ask(link, user: str = "", why: str = "") -> str:
    """Have the node backed up next. Returns the time of its last backup, ""
    without one. Raises :class:`~oxidized.client.OxidizedError`."""
    was = _node(link, new=True)
    OxidizedClient.for_connection(link.connection).next(
        link.node_name, link.node_group, user=user, msg=why)
    configs.forget(link)
    return was["at"] if was else ""


def came(link, was: str) -> tuple[str, str]:
    """``(when the new backup was made or "", the status of the last try)``."""
    node = _node(link)
    if node is None:
        return "", "Oxidized doesn't have this device any more."
    if node["status"] == "success" and node["at"] and node["at"] != was:
        configs.forget(link)
        return node["at"], ""
    return "", node["status"]

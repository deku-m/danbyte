"""Devices that back each other up are never upgraded at the same time (#395).

Danbyte takes what it already has. Two devices are a pair, whatever the vendor, when

* they are in the same VRRP, HSRP, GLBP or CARP group;
* they are each other's *peer*, or another device depends on both with the same
  redundancy group (``DeviceDependency``);
* they are in the same redundancy group of an SLA;
* the ports of one LAG are cabled to both of them.

A stack counts as one device, through its master: it restarts as one.

A device waits while one that backs it up is busy in any upgrade, and isn't
installed when that one failed in the same upgrade or doesn't answer. One that goes
back only waits: then both may be broken, and that is what it is for.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

WAITS = "It waits for a device that backs it up."


def partners_of(tenant_id, device_ids) -> dict:
    """``{device id: {device ids that back it up}}``, only for who has one."""
    from api.models import Device, DeviceDependency, FHRPGroupAssignment, Interface
    from monitoring.models import SlaMember
    from monitoring.vc_stack import stacks

    asked = set(device_ids)
    if not asked:
        return {}
    chassis = {vc for vc in Device.objects.filter(
        tenant_id=tenant_id, pk__in=asked).values_list("virtual_chassis_id", flat=True) if vc}
    members = stacks(chassis, tenant_id)
    ours = asked | {m.pk for group in members.values() for m in group}
    groups: dict = defaultdict(set)

    def add(rows):
        for key, device in rows:
            if device:
                groups[key].add(device)

    fhrp = FHRPGroupAssignment.objects.filter(
        fhrp_group__tenant_id=tenant_id, interface__device__tenant_id=tenant_id
    ).exclude(fhrp_group__protocol="anycast")
    add(((("fhrp", g), d) for g, d in fhrp.filter(
        fhrp_group__in=fhrp.filter(interface__device__in=ours).values("fhrp_group"))
        .values_list("fhrp_group_id", "interface__device_id")))

    links = DeviceDependency.objects.filter(tenant_id=tenant_id)
    for pk, a, b in links.filter(Q(upstream__in=ours) | Q(downstream__in=ours), kind="peer") \
            .values_list("pk", "upstream_id", "downstream_id"):
        add([(("peer", pk), a), (("peer", pk), b)])
    grouped = links.filter(kind="dependency").exclude(redundancy_group="")
    below = grouped.filter(upstream__in=ours).values("downstream")
    add(((("needs", down, name), up) for down, name, up in grouped.filter(
        downstream__in=below).values_list("downstream_id", "redundancy_group", "upstream_id")))

    sla = SlaMember.objects.filter(
        tenant_id=tenant_id, left_at__isnull=True, excluded=False,
        object_type__in=("api.device", "api.virtualchassis")).exclude(redundancy_group="")
    seen = sla.filter(Q(object_type="api.device", object_id__in=ours)
                      | Q(object_type="api.virtualchassis", object_id__in=chassis))
    rows = list(sla.filter(agreement__in=seen.values("agreement")).values_list(
        "agreement_id", "group_id", "redundancy_group", "object_type", "object_id"))
    members |= stacks({r[4] for r in rows if r[3] == "api.virtualchassis"} - set(members),
                      tenant_id)
    for agreement, group, name, kind, pk in rows:
        if kind == "api.virtualchassis":
            pk = members[pk][0].pk if members.get(pk) else None
        add([(("sla", agreement, group, name), pk)])

    # Whose LAGs end on ours, and where else the ports of those go.
    far = "terminations__cable__terminations__interface"
    lags = set(Interface.objects.filter(
        device__in=ours, **{f"{far}__lag__isnull": False,
                            f"{far}__device__tenant_id": tenant_id})
        .values_list(f"{far}__lag_id", flat=True))
    add(((("lag", lag), d) for lag, own, d in Interface.objects.filter(
        lag__in=lags, **{f"{far}__device__tenant_id": tenant_id}).values_list(
            "lag_id", "device_id", f"{far}__device_id") if d != own))

    # A member of a stack stands for the master.
    every = set().union(*groups.values()) if groups else set()
    in_stack = {vc for vc in Device.objects.filter(
        tenant_id=tenant_id, pk__in=every, virtual_chassis__isnull=False)
        .values_list("virtual_chassis_id", flat=True)}
    members |= stacks(in_stack - set(members), tenant_id)
    owner = {m.pk: group[0].pk for group in members.values() for m in group}
    out: dict = defaultdict(set)
    for group in groups.values():
        group = {owner.get(d, d) for d in group}
        for device in asked:
            me = owner.get(device, device)
            if me in group and len(group) > 1:
                out[device] |= group - {me}
    return dict(out)


def seems_down(device) -> bool:
    """Whether everything Danbyte reads of it says that it is down. One that it
    reads nothing of isn't."""
    from .upgrade_checks import check_states, snmp_state

    states = [s.status for s in check_states(device) if s.last_checked is not None]
    snmp = snmp_state(device)
    if snmp is not None and snmp.polled_at is None:
        snmp = None
    if any(s in ("up", "degraded") for s in states) or (snmp is not None and snmp.reachable):
        return False
    return bool(states) or snmp is not None


def sort_out(job, rows) -> tuple[list, list, dict]:
    """``(may start, wait, {row id: why not to install})`` of the rows that are
    next. Locks them and their partners, so that two upgrades don't each start
    one of a pair."""
    from api.models import Device

    from .models import UpgradeDevice

    if not job.keep_pairs:
        return rows, [], {}
    ids = {r.device_id for r in rows if r.device_id}
    partners = partners_of(job.tenant_id, ids)
    if not partners:
        return rows, [], {}
    others = set().union(*partners.values())
    locked = {d.pk: d for d in Device.objects.select_for_update(of=("self",)).filter(
        tenant_id=job.tenant_id, pk__in=ids | others).order_by("pk")}
    busy = set(UpgradeDevice.objects.filter(
        device_id__in=others, status="running").values_list("device_id", flat=True))
    mine = {r.device_id: r for r in job.devices.filter(device_id__in=others)}
    go, wait, not_now = [], [], {}
    for row in rows:
        pair = partners.get(row.device_id, set())
        # Installed already, so it is only looked at again.
        if row.phase == "after":
            go.append(row)
            continue
        if pair & busy:
            wait.append(row)
            continue
        if not job.back_of_id:
            state, why = _look(job, [locked[p] for p in pair if p in locked], mine)
            if state == "wait":
                wait.append(row)
                continue
            if state == "no":
                not_now[row.pk] = why
        go.append(row)
        if row.pk not in not_now and row.device_id:
            busy.add(row.device_id)
    return go, wait, not_now


def _look(job, pair, mine) -> tuple[str, str]:
    for device in pair:
        row = mine.get(device.pk)
        if row is not None and row.status == "failed" and not row.went_back_to and (
                row.phase in ("install", "after")):
            return "no", ("A device that backs it up failed in this upgrade, so nothing was "
                          "installed.")
        if seems_down(device):
            # Just upgraded: monitoring may not have seen yet that it is back.
            if (row is not None and row.status == "succeeded" and row.finished_at
                    and timezone.now() < row.finished_at + timedelta(minutes=job.settle_minutes)):
                return "wait", ""
            return "no", ("A device that backs it up doesn't answer, so nothing was installed.")
    return "", ""

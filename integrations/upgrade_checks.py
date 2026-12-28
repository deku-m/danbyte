"""What Danbyte sees of a device before and after a software upgrade (#395).

Nothing here signs in to a device. It compares what monitoring and SNMP already
read, and asks both for a new reading (:func:`probe`):

* **before**: a device without a new reading is left alone. Of one with it,
  :func:`snapshot` keeps which checks are up, which ports have a link and which
  switches and access points it sees;
* **after** the runner said it is done: :func:`compare` wants a reading from
  after that moment, in which the device runs the version and all of that is
  back, the BGP and OSPF neighbours too. A port that isn't cabled in Danbyte and
  is down is only mentioned: a laptop may have gone home.

What Danbyte can't know after it (no SNMP, a version it can't read) is said, and
never counts as a failure.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from django.db.models import Q
from django.utils import timezone

logger = logging.getLogger("danbyte.deploy")

NOTHING = "Nothing was installed."
#: How long a device waits for its reading. Without one it isn't upgraded.
BEFORE_MINUTES = 5
#: Not asked again within this time.
PROBE_SECONDS = 50
#: Names kept per finding.
NAMES = 50


# ── reading what is known ────────────────────────────────────────────────────


def check_states(device):
    """The checks on the addresses of ``device`` that run at all."""
    from monitoring.models import CheckState

    return (CheckState.objects.filter(tenant_id=device.tenant_id)
            .filter(Q(target_ip__assigned_device=device)
                    | Q(target_ip__assigned_interface__device=device)
                    | Q(target_ip__primary_for=device) | Q(target_ip__oob_for=device))
            .exclude(status="skipped").exclude(next_run__isnull=True, in_flight=False)
            .select_related("template", "target_ip").distinct().order_by("pk"))


def snmp_state(device):
    from monitoring.vc_stack import stack_state

    return stack_state(device, device.tenant)


def _answers(state, since) -> bool:
    return bool(state is not None and state.reachable and state.polled_at
                and state.polled_at >= since)


def _links(state, up=None):
    from monitoring.models import InterfaceLink

    rows = InterfaceLink.objects.filter(snmp=state, interface__isnull=False)
    return rows if up is None else rows.filter(up=up)


def _neighbors(state):
    from monitoring.models import NetworkNeighbor as N

    return N.objects.filter(polled_device_id=state.device_id, seen_by__isnull=True,
                            ignored=False, kind__in=(N.SWITCH, N.AP))


# ── asking for a new reading ─────────────────────────────────────────────────


def probe(row_id) -> None:
    """Have the checks of one device run now, and read it over SNMP. A background
    job; the upgrade goes on after it."""
    from .models import UpgradeDevice
    from .upgrades import enqueue_advance

    row = (UpgradeDevice.objects.select_related("job__tenant", "device__tenant")
           .filter(pk=row_id, status="running", phase__in=("before", "after")).first())
    if row is None or row.device is None or row.device.tenant_id != row.job.tenant_id:
        return
    device = row.device
    ids = list(check_states(device).values_list("pk", flat=True))
    if ids:
        from monitoring.models import CheckState

        # As Check now: not one that is running, and not a parked one.
        CheckState.objects.filter(pk__in=ids, in_flight=False, next_run__isnull=False).update(
            next_run=timezone.now())
    new = {"snmp": _read_snmp(device)}
    if new["snmp"] and (found := _read_routing(device)) is not None:
        new["routing"] = {**found, "at": timezone.now().isoformat()}
    UpgradeDevice.objects.filter(pk=row.pk).update(**new)
    enqueue_advance(row.job_id, row.job.tenant_id)


def _read_snmp(device) -> bool:
    """Whether a reading over SNMP is to be expected."""
    from monitoring import snmp_bulk
    from monitoring.snmp_target import SnmpTarget

    try:
        outcome = snmp_bulk._poll_one(snmp_bulk.POLL, device, device.tenant)
        if outcome == "outpost":
            target = SnmpTarget.of(device).owner()
            if target.resolve_profile(device.tenant)[0] is None or not target.address():
                return False
            snmp_bulk._ask_outposts(snmp_bulk.split_outposts(device.tenant, [target.obj])[1])
        return outcome != "failed"
    except Exception:  # noqa: BLE001 - the upgrade goes on with what is known
        logger.exception("reading %s for its upgrade failed", device.pk)
        return True


def _read_routing(device) -> dict | None:
    """The BGP and OSPF neighbours that are up; None when they can't be read. An
    Outpost doesn't read them, so a device behind one is checked without."""
    from danbyte_checks.snmp_routing import fetch_routing_sync
    from monitoring.engines import engine_for_target
    from monitoring.models import MonitoringEngine
    from monitoring.snmp_poll import snmp_params
    from monitoring.snmp_target import SnmpTarget

    state = snmp_state(device)
    if state is None or not state.reachable:
        return None
    try:
        target = SnmpTarget.of(device).owner()
        engine = engine_for_target(target)
        if engine.kind == MonitoringEngine.REMOTE and engine.enabled:
            return None
        profile, address = target.resolve_profile(device.tenant)[0], target.address()
        if profile is None or not address:
            return None
        return fetch_routing_sync(address, profile.version, snmp_params(profile),
                                  profile.secret_params, profile.timeout_ms)
    except Exception:  # noqa: BLE001 - the upgrade goes on with what is known
        logger.exception("reading the routing neighbours of %s failed", device.pk)
        return None


def _routing(row, since) -> dict | None:
    """The last reading of the routing neighbours, if it is from after ``since``."""
    at = (row.routing or {}).get("at")
    return row.routing if at and datetime.fromisoformat(at) >= since else None


# ── before ───────────────────────────────────────────────────────────────────


def gathered(row, now=None) -> bool:
    """Whether the reading before the upgrade is in, or took too long."""
    now = now or timezone.now()
    since = row.started_at
    if now >= since + timedelta(minutes=BEFORE_MINUTES) or row.device is None:
        return True
    if row.snmp is None:
        return False
    if row.snmp:
        state = snmp_state(row.device)
        if state is None or state.polled_at is None or state.polled_at < since:
            return False
    return not check_states(row.device).filter(
        Q(last_checked__isnull=True) | Q(last_checked__lt=since)).exists()


def snapshot(row) -> tuple[dict, str]:
    """``(what there is before, why not to start)``."""
    from .upgrade_own import checks_of

    device, since = row.device, row.started_at
    states = list(check_states(device))
    # One from before it was asked says nothing about now.
    fresh = [s for s in states if s.last_checked and s.last_checked >= since]
    up = [s for s in fresh if s.status in ("up", "degraded")]
    snmp = snmp_state(device)
    reads = _answers(snmp, since)
    # Checks of the operator's own are done by the runner, before and after.
    if not states and not row.snmp and not checks_of(row.job):
        return {}, (f"Danbyte doesn't monitor this device, so there is nothing to compare it with "
                    f"after the upgrade. {NOTHING} Add a check or SNMP, or turn off the check "
                    "before and after for this upgrade.")
    if row.snmp and not reads:
        return {}, f"The device didn't answer SNMP before the upgrade. {NOTHING}"
    if states and not fresh:
        return {}, f"The checks of the device gave no new result before the upgrade. {NOTHING}"
    if states and not up and not reads:
        return {}, f"The device didn't answer before the upgrade. {NOTHING}"
    before = {"checks": [str(s.pk) for s in up], "snmp": reads, "ports": [], "loose": [],
              "neighbors": [], "bgp": [], "ospf": []}
    if reads:
        cabled = set(_links(snmp, True).filter(interface__terminations__isnull=False)
                     .values_list("interface_id", flat=True))
        for pk in _links(snmp, True).values_list("interface_id", flat=True):
            before["ports" if pk in cabled else "loose"].append(str(pk))
        before["neighbors"] = [str(pk) for pk in _neighbors(snmp).filter(gone_at__isnull=True)
                               .values_list("pk", flat=True)]
        if found := _routing(row, since):
            before |= {"bgp": found["bgp"], "ospf": found["ospf"]}
    return before, ""


# ── after ────────────────────────────────────────────────────────────────────


def _finding(key, ok, text, names=()) -> dict:
    names = sorted(names)
    return {"key": key, "ok": ok, "text": text, "names": names[:NAMES],
            "more": max(len(names) - NAMES, 0)}


def _n(n, one, many) -> str:
    return f"{n} {one if n == 1 else many}"


def same_version(reported: str, wanted: str) -> bool:
    """``17.09.05`` is ``17.9.5``, and a device on ``17.9.5`` runs ``17.9``."""
    from api.software_versions import _parts, less_specific

    return (reported == wanted or (bool(_parts(wanted)) and _parts(reported) == _parts(wanted))
            or less_specific(wanted, reported))


def _version(device, snmp, since) -> str:
    """What the device says it runs, read after ``since``; "" if it doesn't say."""
    from api.software_versions import extract, owned_by_person, platform_pattern

    if _answers(snmp, since):
        got = extract((snmp.data or {}).get("sys_descr"), platform_pattern(device))
        if got:
            return got[0]
    if (device.software_version and not owned_by_person(device)
            and device.software_version_seen_at >= since):
        return device.software_version
    return ""


def compare(row, version) -> list[dict]:
    """How the device is now, against before. ``ok`` is None where Danbyte
    can't tell. A False may still turn: the device may be busy starting."""
    device, since, before = row.device, row.installed_at, row.before or {}
    out = []
    snmp = snmp_state(device)
    reads = _answers(snmp, since)
    expects = bool(before.get("snmp"))

    if got := _version(device, snmp, since):
        ok = same_version(got, version)
        out.append(_finding("version", ok, f"It reports {got}." if ok
                            else f"It reports {got}, not {version}."))
    elif expects and not reads:
        out.append(_finding("version", False, "It doesn't answer over SNMP yet."))
    else:
        out.append(_finding("version", None, "Danbyte can't read which version it runs."))

    if before.get("checks"):
        now = list(check_states(device).filter(pk__in=before["checks"]))
        bad = [s for s in now if s.status not in ("up", "degraded") or s.consecutive_fail
               or s.last_checked is None or s.last_checked < since]
        if now:
            out.append(_finding(
                "checks", not bad,
                f"{_n(len(bad), 'check is', 'checks are')} not up again." if bad
                else f"{_n(len(now), 'check is', 'checks are')} up.",
                [f"{s.template.name} on {str(s.target_ip.ip_address).split('/')[0]}"
                 for s in bad]))
    else:
        out.append(_finding("checks", None, "It had no monitoring check that was up."))

    if expects and reads:
        out += _ports(snmp, before) + _seen(snmp, before, since)
        out += _routed(row, before, since)
    return out


def _ports(snmp, before) -> list[dict]:
    from api.models import Interface

    wanted = {*before.get("ports", ()), *before.get("loose", ())}
    if not wanted:
        return []
    up = {str(pk) for pk in _links(snmp, True).values_list("interface_id", flat=True)}
    names = {str(pk): name for pk, name in Interface.objects.filter(
        pk__in=wanted - up, device__tenant_id=snmp.tenant_id).values_list("pk", "name")}
    down = [names[pk] for pk in before.get("ports", ()) if pk in names]
    loose = [names[pk] for pk in before.get("loose", ()) if pk in names]
    out = []
    if cabled := before.get("ports"):
        out.append(_finding(
            "ports", not down,
            f"{_n(len(down), 'cabled port is', 'cabled ports are')} down that had a link." if down
            else f"{_n(len(cabled), 'cabled port has', 'cabled ports have')} a link.", down))
    if loose:
        out.append(_finding(
            "loose", None,
            f"{_n(len(loose), 'other port is', 'other ports are')} down that had a link.", loose))
    return out


def _seen(snmp, before, since) -> list[dict]:
    ids = before.get("neighbors")
    if not ids:
        return []
    # By their port: who is on it may be a device that the reader can't see.
    gone = [n.port_name or n.port_key for n in _neighbors(snmp).filter(pk__in=ids)
            if n.gone_at is not None or n.last_seen < since]
    return [_finding(
        "neighbors", not gone,
        f"{_n(len(gone), 'neighbour is', 'neighbours are')} not seen again." if gone
        else f"{_n(len(ids), 'neighbour is', 'neighbours are')} seen again.",
        [f"On {port}" for port in gone])]


def _routed(row, before, since) -> list[dict]:
    """The BGP and OSPF neighbours. They come back some time after the device."""
    out, now = [], _routing(row, since)
    for key, name in (("bgp", "BGP"), ("ospf", "OSPF")):
        if not (had := before.get(key)):
            continue
        if now is None:
            out.append(_finding(key, False, f"Its {name} neighbours aren't read again yet."))
            continue
        gone = set(had) - set(now[key])
        one, many = f"{name} neighbour is", f"{name} neighbours are"
        out.append(_finding(
            key, not gone,
            f"{_n(len(gone), one, many)} not up again." if gone
            else f"{_n(len(had), one, many)} up again.", gone))
    return out


def verdict(findings) -> bool | None:
    """False: something is wrong. None: Danbyte could tell nothing."""
    said = [f["ok"] for f in findings if f["ok"] is not None]
    return all(said) if said else None


def sentence(findings) -> str:
    """What to say of the device in one line."""
    found = verdict(findings)
    if found is None:
        return "Not checked: Danbyte doesn't monitor it and can't read its version."
    if found:
        return " ".join(f["text"] for f in findings if f["ok"] or f["key"] == "loose")
    return "Installed, but: " + " ".join(f["text"] for f in findings if f["ok"] is False)


def stale(row, now=None) -> bool:
    """Whether it is time to ask for a reading again."""
    at: datetime | None = row.probed_at
    return at is None or at <= (now or timezone.now()) - timedelta(seconds=PROBE_SECONDS)

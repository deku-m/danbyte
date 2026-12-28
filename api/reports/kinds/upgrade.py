"""The software upgrade report: ``GET|POST /api/upgrades/<id>/report/``
(docs/features/software-upgrades.md → Keep a report).

One PDF of one upgrade, to keep or to send. It holds, as the reader ticks them:

* **The upgrade** - who made, approved and started it, and the image;
* **Devices** - each with its versions, its times and how it went;
* **Checks after the install** - what Danbyte saw of each device;
* **Your own checks** - before and after.

Plus the usual cover (``api.reports.cover``) and sensitivity marking.

**What is read.** What the upgrade's own page shows the reader
(``UpgradeJobDetailSerializer``), so no device or name that they can't see
there. Nothing is written or audited. The limits are the object reports'.
"""

from __future__ import annotations

import logging
from datetime import datetime
from html import escape

from django.urls import reverse
from rest_framework import serializers
from rest_framework.response import Response

from ... import object_report as rep
from ...drawing_pdf import (
    MAX_BODY_BYTES,
    RenderTimeout,
    body_too_large,
    deliver,
    detail,
    file_name,
    flag,
    kept_pdf,
    reader_now,
    reader_zone,
    render_guarded,
    run_with_deadline,
    stamp,
)
from ..blocks import pill
from ..cover import cover_for_request
from ..engine import ReportContext, document_html, render
from ..marking import marking_for
from ..registry import ReportKind, SectionSpec, register_kind, register_section
from .inventory import ORIENTATIONS, PAPERS, InventoryReportOptionsSerializer

log = logging.getLogger(__name__)

SLUG = "software-upgrade"
LABELS = {"upgrade": "The upgrade", "devices": "Devices",
          "checks": "Checks after the install", "own": "Your own checks"}
SECTIONS = tuple(LABELS)

for _key, _label in LABELS.items():
    register_section(SectionSpec(key=_key, label=_label, applies_to=("upgradejob",),
                                 rbac=("upgradejob",), path="/api/upgrades/"))
KIND = register_kind(ReportKind(slug=SLUG, label="Software upgrade report", scope="upgradejob",
                                sections=SECTIONS, path="/api/upgrades/{id}/report/"))

_GREEN, _RED, _AMBER, _BLUE = "#16a34a", "#dc2626", "#d97706", "#0284c7"
_STATUS = {"succeeded": _GREEN, "failed": _RED, "paused": _AMBER, "waiting": _AMBER,
           "running": _BLUE, "scheduled": _BLUE, "ready": _BLUE}


class UpgradeReportRequestSerializer(serializers.Serializer):
    title = serializers.CharField(required=False, allow_blank=True, max_length=200)
    sections = serializers.ListField(child=serializers.ChoiceField(SECTIONS),
                                     required=False, default=list(SECTIONS))
    options = InventoryReportOptionsSerializer(required=False, default=dict)


# ─── The page ───────────────────────────────────────────────────────────────

def _badge(name: str, color: str = "") -> str:
    return pill({"name": name, "color": color, "text_color": "#ffffff" if color else ""})


def _e(v) -> str:
    return escape(str(v)) if v not in (None, "") else "-"


def _ok(ok: bool | None) -> str:
    return _badge("Good", _GREEN) if ok else _badge("Note") if ok is None else _badge("Wrong", _RED)


_SAID = {"good": True, "wrong": False}


def _went(state: str | None) -> str:
    if not state:
        return "-"
    return _ok(_SAID[state]) if state in _SAID else _badge("Not known")


def _table(head: list[str], body: list[list[str]], widths: tuple[int, ...]) -> str:
    """``body``: cells of HTML; a row of one cell is the band above the next ones."""
    cols = "".join(f"<col style='width:{w}%'>" for w in widths)
    ths = "".join(f"<th>{escape(h)}</th>" for h in head)
    trs = "".join(
        f"<tr class='band'><td colspan='{len(head)}'>{r[0]}</td></tr>" if len(r) == 1
        else "<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in body)
    return (f"<table class='grid'><colgroup>{cols}</colgroup><thead><tr>{ths}</tr></thead>"
            f"<tbody>{trs}</tbody></table>")


def _section(key: str, inner: str) -> str:
    return f"<section class='list'><h2>{escape(LABELS[key])}</h2>{inner}</section>"


def _band(device: dict) -> list[str]:
    return [f"<b>{escape(device['device_name'])}</b> "
            f"{_badge(device['status_display'], _STATUS.get(device['status'], ''))}"]


def _upgrade(job: dict, at) -> tuple[str, int]:
    def who(name, when):
        return f"{at(when)}{f' by {name}' if name else ''}" if when else ""

    window, back_of = job["maintenance"], job["back_of"]
    facts = [(k, _e(v)) for k, v in (
        ("Platform", job["platform"]["name"]),
        ("Version", job["version"]),
        ("Description", job["description"]),
        ("Made", who(job["created_by_name"], job["created_at"])),
        ("Approved", who(job["approved_by_name"], job["approved_at"])),
        ("Approved until", at(job["approved_until"]) if job["approved_until"] else ""),
        ("Started", who(job["started_by_name"], job["started_at"])),
        ("Finished", at(job["finished_at"])),
        ("Maintenance", window["name"] if window else ""),
        ("Automation target", job["target"]["name"]),
        ("Goes back from", back_of["name"] if back_of else ""),
        ("Went back in", ", ".join(j["name"] for j in job["went_back"])),
        ("Outcome", job["detail"])) if v]
    # What was sent to the devices, which may have been changed on the image since.
    files = {(d["image_file"], d["image_checksum"]) for d in job["devices"] if d["image_file"]} or {
        (i["file_name"], i["checksum"]) for i in job["images"]}
    for name, checksum in sorted(files):
        facts += [("Image", _e(name)), ("Checksum", _e(checksum))]
    trs = "".join(f"<tr><th>{escape(k)}</th><td>{v}</td></tr>" for k, v in facts)
    return _section("upgrade", "<table class='kv'><colgroup><col style='width:22%'>"
                               f"<col></colgroup>{trs}</table>"), 2 * len(facts)


def _devices(job: dict, at) -> tuple[str, int]:
    head = ["Device", "Result", "From", "Runs now", "Checksum", "Started", "Finished"]
    right = {True: _badge("Right", _GREEN), False: _badge("Wrong", _RED), None: "-"}
    body = [[f"<b>{escape(d['device_name'])}</b>",
             _badge(d["status_display"], _STATUS.get(d["status"], "")),
             _e(d["from_version"]), _e(d["current_version"]), right[d["checksum_ok"]],
             _e(at(d["started_at"])), _e(at(d["finished_at"]))] for d in job["devices"]]
    hidden = job["hidden_devices"]
    more = f"<p class='muted'>{hidden:,} more that you can't see.</p>" if hidden else ""
    return (_section("devices", _table(head, body, (18, 12, 10, 10, 10, 20, 20)) + more),
            len(body) * len(head))


def _checks(job: dict, _at) -> tuple[str, int]:
    body = []
    for d in job["devices"]:
        rows = [[_ok(f["ok"]), escape(f["text"]),
                 escape(", ".join(f["names"]) + (f" and {f['more']} more" if f["more"] else ""))]
                for f in d["findings"]]
        if not rows and d["detail"]:
            rows = [["-", escape(d["detail"]), ""]]
        if rows:
            body += [_band(d), *rows]
    return ((_section("checks", _table(["Result", "What was seen", "Which"], body, (13, 52, 35))),
             len(body) * 3) if body else ("", 0))


def _own(job: dict, _at) -> tuple[str, int]:
    body = []
    for d in job["devices"]:
        if d["own"]:
            body += [_band(d), *([escape(o["name"]), _went(o["before"]), _went(o["after"]),
                                  _e(o["said"])] for o in d["own"])]
    return ((_section("own", _table(["Check", "Before", "After", "Last answer"], body,
                                    (35, 13, 13, 39))), len(body) * 4) if body else ("", 0))


_BUILD = {"upgrade": _upgrade, "devices": _devices, "checks": _checks, "own": _own}


def build(request, data: dict, job, shown: dict) -> dict:
    """``shown``: the job as its page has it for this reader."""
    zone = reader_zone(request.user, job.tenant)

    def at(when) -> str:
        if not when:
            return ""
        when = datetime.fromisoformat(when) if isinstance(when, str) else when
        return stamp(when.astimezone(zone))

    made = [_BUILD[key](shown, at) for key in SECTIONS if key in data["sections"]]
    return {"title": (data.get("title") or "").strip() or job.name,
            "body": "".join(html for html, _n in made), "cells": sum(n for _h, n in made),
            "generated": reader_now(request.user, job.tenant)}


def page_html(request, data: dict, job, shown: dict, report: dict) -> str:
    options, marking, counts = data["options"], data.get("_marking"), shown["counts"]
    ctx = ReportContext(title=report["title"], tenant=job.tenant.name,
                        generated=report["generated"], paper=options.get("paper") or "a4",
                        orientation=options.get("orientation") or "portrait", marking=marking)
    pw, ph = ctx.size
    cover = ""
    if options.get("cover"):
        total = counts["total"]
        cover = cover_for_request(
            request, job.tenant,
            title=(options.get("cover_title") or "").strip() or report["title"],
            pw=pw, ph=ph, project=(options.get("cover_project") or "").strip(),
            subtitle=(options.get("cover_subtitle") or "").strip()
            or f"Software upgrade of {total:,} {'device' if total == 1 else 'devices'}",
            background=options.get("cover_background") or "default",
            when=report["generated"], marking=marking)
    head = rep._header_html(report["title"], [
        ("Tenant", job.tenant.name), ("Generated", stamp(report["generated"])),
        ("Status", shown["status_display"]),
        ("Devices", f"{counts['succeeded']:,} of {counts['total']:,} succeeded")])
    return document_html(ctx, head + report["body"], cover=cover)


def _render(_svg: bytes, *, html: str) -> bytes:
    return render(html)


def _too_large(report: dict) -> str:
    return (f"This report is too large to render in time: {report['cells']:,} table cells, and "
            f"about {rep.cells_that_fit():,} fit. Leave out a section.")


def _print_key(user_id, job_id) -> str:
    return f"upgrade-report-print:{user_id}:{job_id}"


def describe() -> Response:
    return Response({"kind": SLUG,
                     "sections": [{"key": k, "label": v} for k, v in LABELS.items()],
                     "papers": list(PAPERS), "orientations": list(ORIENTATIONS)})


def make(request, job, shown: dict) -> Response:
    """The POST: ``?estimate=1`` says what it would cost, ``?print=1`` keeps it
    for a print link."""
    if body_too_large(request, MAX_BODY_BYTES):
        return detail("The request is over 10 MB.", 413)
    ser = UpgradeReportRequestSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    data = dict(ser.validated_data)
    data["options"] = dict(data.get("options") or {})
    data["_marking"] = marking_for(request, job.tenant, data["options"])
    report = build(request, data, job, shown)
    seconds = rep.estimate_seconds(report["cells"])
    fits = seconds <= rep.RENDER_BUDGET
    if flag(request, "estimate"):
        return Response({"cells": report["cells"], "seconds": round(seconds, 1),
                         "mode": "now" if fits else "too_large",
                         **({} if fits else {"detail": _too_large(report)})})
    if not fits:
        return detail(_too_large(report), 400)
    html = page_html(request, data, job, shown, report)
    try:
        out = render_guarded(
            request, "", sanitize=lambda _t: b"",
            render=lambda _s: run_with_deadline(_render, b"", timeout=rep.RENDER_TIMEOUT,
                                                html=html))
    except RenderTimeout:
        log.warning("Upgrade report for user %s stopped after %ss", request.user.pk,
                    rep.RENDER_TIMEOUT)
        return detail(rep._RENDER_STOPPED, 503)
    if isinstance(out, Response):
        return out
    return deliver(
        request, out, name=file_name(report["title"], report["generated"], "upgrade"),
        key=_print_key(request.user.pk, job.pk),
        link=lambda token: reverse("upgrade-report-file", kwargs={"pk": job.pk, "token": token}),
        label="Software upgrade report")


def kept(request, job, token: str):
    return kept_pdf(request, token, key=_print_key(request.user.pk, job.pk))

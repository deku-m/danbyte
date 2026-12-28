"""An upgrade as a PDF, to keep or to send (#395).

Made from what its page shows the reader (``UpgradeJobDetailSerializer``), so it
holds no device or name that they can't see there."""
from __future__ import annotations

from datetime import datetime
from html import escape

from rest_framework.response import Response

SAID = {"good": "Good", "wrong": "Wrong", "unknown": "Not known", None: ""}
OK = {True: "Good", False: "Wrong", None: "Note"}


def _table(head, rows, widths) -> str:
    cols = "".join(f"<col style='width:{w}%'>" for w in widths)
    ths = "".join(f"<th>{escape(h)}</th>" for h in head)
    trs = "".join("<tr>" + "".join(f"<td>{escape(str(c or '-'))}</td>" for c in row) + "</tr>"
                  for row in rows)
    return (f"<table class='grid'><colgroup>{cols}</colgroup><thead><tr>{ths}</tr></thead>"
            f"<tbody>{trs}</tbody></table>")


def _section(title, inner, kind="list") -> str:
    return f"<section class='{kind}'><h2>{escape(title)}</h2>{inner}</section>"


def _facts(rows) -> str:
    return _table(["", ""], [r for r in rows if r[1]], (24, 76))


def body(job, at) -> tuple[list, list[str]]:
    """``(facts for the header, sections)``. ``job``: the data of its page; ``at``
    writes a time."""
    counts, rows = job["counts"], job["devices"]

    def who(name, when):
        return f"{at(when)}{f' by {name}' if name else ''}" if when else ""

    facts = [("Status", job["status_display"]), ("Version", job["version"]),
             ("Devices", f"{counts['succeeded']} of {counts['total']} succeeded")]
    window = job["maintenance"]
    parts = [_section("The upgrade", _facts([
        ("Platform", job["platform"]["name"]),
        ("Description", job["description"]),
        ("Made", who(job["created_by_name"], job["created_at"])),
        ("Approved", who(job["approved_by_name"], job["approved_at"])),
        ("Started", who(job["started_by_name"], job["started_at"])),
        ("Finished", at(job["finished_at"])),
        ("Maintenance", window["name"] if window else ""),
        ("Automation target", job["target"]["name"]),
        ("Goes back from", job["back_of"]["name"] if job["back_of"] else ""),
        ("Went back in", ", ".join(j["name"] for j in job["went_back"])),
        ("Outcome", job["detail"])]), "summary")]
    # What was sent to the devices, which may have been changed on the image since.
    files = {(d["image_file"], d["image_checksum"]) for d in rows if d["image_file"]} or {
        (i["file_name"], i["checksum"]) for i in job["images"]}
    if files:
        parts.append(_section("Image", _table(
            ["File", "Checksum"], sorted(files), (34, 66))))
    parts.append(_section("Devices", _table(
        ["Device", "From", "Runs now", "Result", "Checksum", "Started", "Finished"],
        [[d["device_name"], d["from_version"], d["current_version"], d["status_display"],
          {True: "Right", False: "Wrong", None: ""}[d["checksum_ok"]],
          at(d["started_at"]), at(d["finished_at"])] for d in rows],
        (20, 12, 12, 12, 10, 17, 17)) + (
        f"<p>{job['hidden_devices']} more that the reader can't see.</p>"
        if job["hidden_devices"] else "")))
    looked = []
    for d in rows:
        for f in d["findings"]:
            names = ", ".join(f["names"]) + (f" and {f['more']} more" if f["more"] else "")
            looked.append([d["device_name"], OK[f["ok"]],
                           f["text"] + (f" {names}" if names else "")])
        if not d["findings"] and d["detail"]:
            looked.append([d["device_name"], "", d["detail"]])
    if looked:
        parts.append(_section("How the devices are after it", _table(
            ["Device", "Result", "What was seen"], looked, (20, 12, 68))))
    own = [[d["device_name"], o["name"], SAID[o["before"]], SAID[o["after"]], o["said"]]
           for d in rows for o in d["own"]]
    if own:
        parts.append(_section("Your own checks", _table(
            ["Device", "Check", "Before", "After", "Said"], own, (20, 28, 13, 13, 26))))
    return facts, parts


def report_pdf(request, job, data):
    from api import object_report as rep
    from api.drawing_pdf import (
        RenderTimeout,
        deliver,
        detail,
        file_name,
        reader_now,
        reader_zone,
        render_guarded,
        run_with_deadline,
        stamp,
    )
    from api.reports.engine import ReportContext, document_html
    from api.reports.marking import marking_for

    zone, generated = reader_zone(request.user, job.tenant), reader_now(request.user, job.tenant)

    def at(when) -> str:
        if not when:
            return ""
        when = datetime.fromisoformat(when) if isinstance(when, str) else when
        return stamp(when.astimezone(zone))

    facts, parts = body(data, at)
    ctx = ReportContext(title=job.name, tenant=job.tenant.name, generated=generated,
                        paper="a4", orientation="portrait",
                        marking=marking_for(request, job.tenant, {}))
    html = document_html(ctx, rep._header_html(
        job.name, [*facts, ("Generated", stamp(generated))]) + "".join(parts))
    try:
        out = render_guarded(
            request, "", sanitize=lambda _t: b"",
            render=lambda _s: run_with_deadline(
                _render, b"", timeout=rep.RENDER_TIMEOUT, html=html))
    except RenderTimeout:
        return detail(rep._RENDER_STOPPED, 503)
    if isinstance(out, Response):
        return out
    return deliver(request, out, name=file_name(job.name, generated, "upgrade"),
                   key="", link=lambda _t: "", label="Software upgrade report")


def _render(_svg: bytes, *, html: str) -> bytes:
    from api.reports.engine import render

    return render(html)

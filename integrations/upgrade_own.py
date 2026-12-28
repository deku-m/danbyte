"""The operator's own checks of a device in a software upgrade (#395).

Per platform: a command that only shows something, and what its answer must be.
The runner asks the device right before the install and again after it, and prints
the outcome, with the ``id`` it was sent::

    danbyte-check: 1 before ok 4 lines
    danbyte-check: 1 after bad 3 lines

One that isn't good before means that nothing is installed. One that isn't good
after makes the device fail, and a retry has the runner look again. A runner that
doesn't say anything of a check is told of, and fails nothing: it may not know them.

They are only sent when Danbyte looks at the devices of an upgrade itself too.
"""
from __future__ import annotations

import re

from .upgrade_checks import _finding, _n

#: Of one platform.
MOST = 20
#: What a command may begin with. Danbyte's side of "it changes nothing": a runner
#: signs in with rights that nobody who writes a check needs to have.
READS = ("show", "display", "get", "dir", "info")
#: What may come after a pipe: other words write files, or run programs.
FILTERS = ("include", "exclude", "begin", "section", "match", "except", "grep", "egrep", "find",
           "count", "last", "no-more", "json", "i", "inc", "e", "exc", "b", "beg", "sec")
_BAD = re.compile(r"[;&<>`?\\\x00-\x1f\x7f]|\$[({]|\{\{|\{%|\{#")
_LINE = re.compile(
    r"danbyte-check: ([0-9]{1,3}) (before|after) (ok|bad|unknown)\b[ \t]*([^\r\n\x1b]{0,200})")
_COUNT = re.compile(r"[0-9]{1,7}")


def clean_command(value: str) -> str:
    """The command to keep. ValueError when it could do more than show."""
    value = (value or "").strip(" ")
    if _BAD.search(value):
        raise ValueError("Write one command, without ; & < > ` ? \\ $( or {{.")
    first, *pipes = (part.split() for part in value.split("|"))
    if not first or first[0].lower() not in READS:
        raise ValueError(f"A check only shows something: begin with {', '.join(READS[:-1])} "
                         f"or {READS[-1]}.")
    for part in pipes:
        if not part or part[0].lower() not in FILTERS:
            raise ValueError("After | only a filter can come, such as include, exclude, "
                             "match or count.")
    return value


def clean_text(value: str) -> str:
    value = (value or "").strip()
    if any(ord(c) < 32 for c in value) or any(mark in value for mark in ("{{", "{%", "{#")):
        raise ValueError("Write it on one line, without {{, {% or {#.")
    return value


def checks_of(job) -> list:
    from .models import UpgradeCheck

    if not job.check_devices or job.platform_id is None:
        return []
    return list(UpgradeCheck.objects.filter(
        tenant_id=job.tenant_id, platform_id=job.platform_id, enabled=True)
        .order_by("name", "pk")[:MOST])


def begin(job, old=(), again=False) -> list[dict]:
    """What a row keeps of the checks it is sent with. ``old``: of the last try,
    or of the upgrade it goes back from. The number of lines from before that
    install still counts. ``again``: nothing is installed this time, so how they
    went before it stays too."""
    lines = {o["check"]: o["lines"] for o in old if o.get("lines") is not None}
    before = {o["check"]: o["before"] for o in old} if again else {}
    return [{"id": str(i), "check": str(c.pk), "name": c.name, "command": c.command,
             "expect": c.expect, "text": c.text, "lines": lines.get(str(c.pk)),
             "before": before.get(str(c.pk)), "after": None, "said": ""}
            for i, c in enumerate(checks_of(job), 1)]


def carry(row) -> list[dict]:
    """For a device that goes back: what was counted, and nothing of how it went."""
    return [{**o, "before": None, "after": None, "said": ""} for o in row.own]


def payload(rows, before: bool, minutes: int) -> dict:
    """``before``: whether to look before the install too. ``minutes``: how long
    the device may take after it."""
    return {"before": before, "minutes": minutes, "list": [
        {k: r[k] for k in ("id", "name", "command", "expect", "text", "lines")} for r in rows]}


def read(row, text) -> bool:
    """Take over what ``text`` says into the row. True if that is new; the
    caller saves."""
    was = [dict(o) for o in row.own]
    by_id = {o["id"]: o for o in row.own}
    for number, moment, state, said in _LINE.findall(text) if by_id else ():
        if (o := by_id.get(number)) is None:
            continue
        # As a text in JSON, which is how Ansible prints it.
        said = said.strip().rstrip('",').strip()
        o[moment], o["said"] = {"ok": "good", "bad": "wrong"}.get(state, "unknown"), said
        if moment == "before" and o["expect"] == "lines" and (n := _COUNT.match(said)):
            o["lines"] = int(n[0])
    return row.own != was


def wrong_before(row) -> str:
    """Why nothing may be installed, once the runner said so."""
    bad = [o["name"] for o in row.own if o["before"] == "wrong"]
    if not bad or "install" in row.steps:
        return ""
    return ("Nothing was installed. " + ("Your own check" if len(bad) == 1 else "Your own checks")
            + f" didn't pass before the upgrade: {', '.join(bad)}.")


def wrong_after(row) -> bool:
    return any(o["after"] == "wrong" for o in row.own)


def findings(row) -> list[dict]:
    """As of :func:`upgrade_checks.compare`."""
    out = []
    bad = [o["name"] for o in row.own if o["after"] == "wrong"]
    good = sum(o["after"] == "good" for o in row.own)
    silent = [o["name"] for o in row.own if o["after"] in (None, "unknown")]
    if bad or good:
        out.append(_finding(
            "own", not bad,
            f"{_n(len(bad), 'own check', 'own checks')} didn't pass." if bad
            else f"{_n(good, 'own check', 'own checks')} passed.", bad))
    if silent:
        out.append(_finding(
            "own_silent", None,
            f"Your automation didn't say whether {_n(len(silent), 'own check', 'own checks')} passed.",
            silent))
    return out

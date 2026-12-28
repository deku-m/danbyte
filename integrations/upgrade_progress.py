"""How far the runner is with a device, and which file it installs (#395).

The runner says so in what it prints, one line per step::

    danbyte-step: copy
    danbyte-step: checksum 0123456789abcdef0123456789abcdef
    danbyte-step: save danbyte-0123456789ab-1.cfg
    danbyte-step: install
    danbyte-step: restart
    danbyte-step: restore

The text around it doesn't matter, so an Ansible ``debug`` will do. It gets here
as the output of the AWX job (``upgrades.poll_awx``), the log of a script run, or
the lines a webhook runner reports. The checksum is the one it measured on the
file: Danbyte compares it with the software image, and fails a device with
another one. ``save`` with a name: the configuration is in that file on the device, and
``restore``: it is being put back from there. A runner that says nothing still works, there is only less to see.
"""
from __future__ import annotations

import re

from django.utils import timezone

#: What a runner can report, in order.
RUNNER = ("copy", "checksum", "save", "install", "restart", "restore")
LABELS = {
    "backup": "Back up the config",
    "before": "Check before",
    "copy": "Copy the image",
    "checksum": "Compare the checksum",
    "save": "Save the config on the device",
    "install": "Install",
    "restart": "Restart",
    "restore": "Put the config back",
    "after": "Check after",
}
#: While it is busy with it.
DOING = {
    "backup": "Backing up the config",
    "before": "Checking before",
    "copy": "Copying the image",
    "checksum": "Comparing the checksum",
    "save": "Saving the config on the device",
    "install": "Installing",
    "restart": "Restarting",
    "restore": "Putting the config back",
    "after": "Checking after",
}

_LINE = re.compile(
    r"danbyte-step: (copy|checksum|save|install|restart|restore)\b(?:[ \t]+([0-9A-Za-z._-]+))?")
_CHECKSUM = re.compile(r"[0-9a-fA-F]{32,128}")


def config_file(row) -> str:
    """The name for the file on the device with the configuration from before
    this try. A new one each time: a retry doesn't overwrite the first."""
    return f"danbyte-{row.pk.hex[:12]}-{row.attempt}.cfg"


def text_of(run) -> str:
    """What the runner printed: the log of its script run, or of the deploy run."""
    if run is None:
        return ""
    return (run.script_run.log if run.script_run is not None else run.log) or ""


def read(row, text) -> bool:
    """Take over what ``text`` says into the row. True if that is new; the
    caller saves."""
    new, found = False, ""
    for key, value in _LINE.findall(text):
        # Only the file it was asked to make: the name goes into a command later.
        if key == "save" and value not in ("", config_file(row)):
            continue
        if key == "save" and value and value != row.saved_config:
            row.saved_config = value
            new = True
        if key not in row.steps:
            row.steps[key] = timezone.now().isoformat()
            new = True
        found = value.lower() if key == "checksum" and _CHECKSUM.fullmatch(value) else found
    if found and found != row.checksum_found:
        row.checksum_found = found
        new = True
    return new


def checksum_in(text) -> str:
    """The last checksum the runner says it measured, or ""."""
    return next((value.lower() for key, value in reversed(_LINE.findall(text))
                 if key == "checksum" and _CHECKSUM.fullmatch(value)), "")


def checksum_ok(row) -> bool | None:
    """Whether the runner has the right file; None when it didn't say, or
    measured another kind of checksum than the image has."""
    if not row.checksum_found or len(row.checksum_found) != len(row.image_checksum):
        return None
    return row.checksum_found == row.image_checksum


def not_restored(row) -> str:
    """Why a device that went back isn't as it was, as far as its runner says."""
    if not row.restore_config or "restore" in row.steps:
        return ""
    return ("The old version is installed, but the runner didn't say that it put the "
            "configuration back.")


def wrong_file(row) -> str:
    if checksum_ok(row) is not False:
        return ""
    return (f"The checksum of {row.image_file or 'the file'} is wrong, so it is not the file of "
            "the software image.")


def steps(row, checked: bool, backup: bool = False, back: bool = False) -> list[dict]:
    """``{key, label, state, at}`` per step, for a page. ``checked``: Danbyte
    looks at the devices before and after. ``backup``: it has their configuration
    backed up first. ``back``: it goes back to its old version. The states: ``done``, ``busy``,
    ``failed``, ``waiting``, ``skipped`` (the file was there already) and
    ``unknown`` (the runner didn't say)."""
    S = row.Status
    if not row.phase or row.status in (S.PENDING, S.SKIPPED):
        return []
    end = {S.RUNNING: "busy", S.FAILED: "failed", S.SUCCEEDED: "done"}[row.status]
    phase, out = row.phase, []

    def add(key, state, at=None):
        out.append({"key": key, "label": (DOING if state == "busy" else LABELS)[key],
                    "state": state, "at": at})

    backed = not backup or row.backup.get("state") == "done"
    if backup:
        add("backup", "done" if backed else end, row.backup.get("at") or row.started_at)
    # One that goes back is only looked at after it.
    if checked and not (back and row.before and phase != "before"):
        add("before", "done" if phase != "before" else end if backed else "waiting",
            row.started_at if backed else None)
    # Only one that goes back has a configuration to put back.
    runner = [key for key in RUNNER if key != "restore" or row.restore_config]
    said = [i for i, key in enumerate(runner) if key in row.steps]
    # Without a word from the runner, all there is to say is that it installs.
    last = said[-1] if said else runner.index("install")
    for i, key in enumerate(runner):
        at = row.steps.get(key)
        if phase == "before":
            state = "waiting"
        elif key == "checksum" and checksum_ok(row) is False:
            state = "failed"
        elif i == last and phase == "install":
            state = end
        elif at:
            state = "done"
        elif phase == "after" or row.status == S.SUCCEEDED or i < last:
            state = "skipped" if key == "copy" and said and i < last else "unknown"
            if key == "install" and phase == "after":
                state = "done"
        else:
            state = "waiting"
        add(key, state, at)
    if checked:
        add("after", end if phase == "after" else "waiting",
            row.installed_at if phase == "after" else None)
    return out


def doing(row) -> str:
    """What a running device is busy with, in a word or two."""
    if row.phase == "install":
        said = [key for key in RUNNER if key in row.steps]
        return DOING[said[-1] if said else "install"]
    if row.phase == "before" and row.backup and row.backup.get("state") != "done":
        return DOING["backup"]
    return DOING.get(row.phase, "")

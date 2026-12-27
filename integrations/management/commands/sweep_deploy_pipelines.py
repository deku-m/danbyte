"""Fail pipeline steps and upgrades that waited too long for their result, ask
AWX how upgrades went, and move their runs and jobs on. Runs on the scripts tick (core/schedule.py)."""
from __future__ import annotations

from django.core.management.base import BaseCommand

from integrations.pipelines import sweep_timeouts
from integrations.upgrades import tick


class Command(BaseCommand):
    help = (
        "Fail deploy steps whose result did not arrive in time, and continue "
        "software upgrades.")
    # Run by a timer: skip the URL import and checks (core.tests_timer_commands).
    requires_system_checks: list = []

    def handle(self, *args, **opts):
        n = sweep_timeouts()
        tick()
        self.stdout.write(f"timed out {n} step(s)" if n else "nothing timed out")

"""Software upgrade jobs over the API (#395): ``/api/upgrades/``.

CRUD plus ``approve``, ``start`` (also to go on with a paused one), ``pause``,
``cancel`` and ``retry``, and ``candidates/`` with the devices of a platform and
why each can or can't go to a version. The rules are in
:mod:`integrations.upgrades`; 404 while the integration is off.
"""
from __future__ import annotations

import uuid

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiParameter,
    extend_schema,
    extend_schema_field,
    inline_serializer,
)
from rest_framework import serializers
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response

from api.models import Device, Interface, IPAddress, Platform, SoftwareImage
from api.reports.kinds import upgrade as upgrade_report
from api.serializers import (
    NumIdModelSerializer,
    ObjectPermsSerializerMixin,
    TenantScopedPrimaryKeyRelatedField,
)
from api.viewsets import TenantScopedViewSet
from auth_api import rbac
from auth_api.people_scope import PersonName
from monitoring.models import MaintenanceEvent, MaintenanceEventKind, NotificationChannel

from . import (
    upgrade_back,
    upgrade_backup,
    upgrade_own,
    upgrade_pairs,
    upgrade_progress,
    upgrade_ready,
    upgrade_tell,
    upgrades,
)
from .models import AutomationTarget, UpgradeCheck, UpgradeDevice, UpgradeJob
from .toggles import IntegrationToggleMixin

MAX_DEVICES = 500
MAX_TIMEOUT_MINUTES = 24 * 60
#: What a person must be able to see to get the names in a finding.
NAMED = {"checks": "ipaddress", "ports": "interface", "loose": "interface",
         "neighbors": "interface", "bgp": "ipaddress", "ospf": "ipaddress"}


def _devices(user, tenant, verb):
    return rbac.restrict_queryset(
        Device.objects.filter(tenant=tenant), user, tenant, "device", verb)


def _nameable(user, tenant, rows) -> dict:
    """``{slug: device ids}``: of which devices the caller may view every port
    or address, so also the ones that a finding names."""
    ids = {r.device_id for r in rows if r.device_id and any(f["names"] for f in r.findings)}
    if not ids:
        return {}
    out = {}
    for slug, model, paths in (
        ("interface", Interface, ("device",)),
        ("ipaddress", IPAddress,
         ("assigned_device", "assigned_interface__device", "primary_for", "oob_for")),
    ):
        may = rbac.restrict_queryset(
            model.objects.filter(device__tenant=tenant) if slug == "interface"
            else model.objects.filter(tenant=tenant), user, tenant, slug, "view")
        hidden = set()
        for path in paths:
            hidden |= set(model.objects.filter(**{f"{path}__in": ids})
                          .exclude(pk__in=may.values("pk")).values_list(path, flat=True))
        out[slug] = ids - hidden
    return out


def _uuid(params, name):
    try:
        return uuid.UUID(params.get(name) or "")
    except ValueError:
        raise ValidationError({name: "A valid UUID."}) from None


def _partners(user, tenant, rows) -> dict:
    """``{device id: [{id, name}]}`` of what backs the devices up, as far as
    ``user`` can see it. ``rows``: devices, or devices of an upgrade."""
    found = upgrade_pairs.partners_of(tenant.pk, [
        pk for r in rows if (pk := r.device_id if isinstance(r, UpgradeDevice) else r.pk)])
    if not found:
        return {}
    names = dict(_devices(user, tenant, "view").filter(
        pk__in=set().union(*found.values())).values_list("pk", "name"))
    return {pk: sorted(({"id": str(p), "name": names[p] or str(p)} for p in pair if p in names),
                       key=lambda p: p["name"]) for pk, pair in found.items()}


class UpgradeDeviceSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    #: What the device reports now: the proof, next to what the runner said.
    current_version = serializers.CharField(
        source="device.software_version", read_only=True, default="")
    phase_display = serializers.SerializerMethodField()
    findings = serializers.SerializerMethodField()
    steps = serializers.SerializerMethodField()
    #: The devices that back it up, as far as the caller can see them.
    partners = serializers.SerializerMethodField()
    #: The operator's own checks, and how they went.
    own = serializers.SerializerMethodField()
    #: Whether the runner has the right file; null when it didn't say.
    checksum_ok = serializers.SerializerMethodField()

    class Meta:
        model = UpgradeDevice
        fields = ["id", "device", "device_name", "batch", "from_version", "current_version",
                  "status", "status_display", "phase", "phase_display", "detail", "findings",
                  "image_file", "image_checksum", "checksum_found", "checksum_ok", "steps",
                  "copy_state", "copy_detail", "went_back_to", "saved_config", "restore_config",
                  "ready_state", "ready", "ready_at", "partners",
                  "own", "attempt",
                  "started_at", "finished_at"]
        read_only_fields = fields

    def get_phase_display(self, obj) -> str:
        """What a running device is busy with, as far as the runner says."""
        return upgrade_progress.doing(obj) if obj.status == "running" else ""

    def get_steps(self, obj) -> list[dict]:
        """``{key, label, state, at}`` of each step."""
        return upgrade_progress.steps(
            obj, self.context.get("checked", True), self.context.get("backup", False),
            back=self.context.get("back", False))

    def get_partners(self, obj) -> list[dict]:
        """``{id, name}`` each."""
        return self.context.get("partners", {}).get(obj.device_id, [])

    def get_own(self, obj) -> list[dict]:
        """``{name, before, after, said}`` each: ``good``, ``wrong``, ``unknown``, or
        null while nothing was said."""
        return [{k: o[k] for k in ("name", "before", "after", "said")} for o in obj.own]

    def get_checksum_ok(self, obj) -> bool | None:
        return upgrade_progress.checksum_ok(obj)

    def get_findings(self, obj) -> list[dict]:
        """``{key, ok, text, names, more}`` each. The names of ports and checks
        are for who may see those."""
        may = self.context.get("may_name", {})
        return [f if f["key"].startswith("own") else
                {**f, "names": f["names"] if obj.device_id in may.get(NAMED.get(f["key"]), ())
                 else []}
                for f in obj.findings]


class UpgradeJobSerializer(ObjectPermsSerializerMixin, NumIdModelSerializer):
    platform = serializers.SerializerMethodField()
    platform_id = TenantScopedPrimaryKeyRelatedField(
        source="platform", queryset=Platform.objects.all(), write_only=True)
    target = serializers.SerializerMethodField()
    target_id = TenantScopedPrimaryKeyRelatedField(
        source="target", queryset=AutomationTarget.objects.all(), write_only=True)
    maintenance = serializers.SerializerMethodField()
    maintenance_id = TenantScopedPrimaryKeyRelatedField(
        source="maintenance", queryset=MaintenanceEvent.objects.all(),
        write_only=True, required=False, allow_null=True)
    device_ids = serializers.ListField(
        child=serializers.UUIDField(), write_only=True, allow_empty=False,
        max_length=MAX_DEVICES)
    notify_channels = serializers.SerializerMethodField()
    notify_channel_ids = TenantScopedPrimaryKeyRelatedField(
        source="notify_channels", queryset=NotificationChannel.objects.all(),
        write_only=True, required=False, many=True)
    first_devices = serializers.IntegerField(min_value=0, max_value=50, default=1)
    batch_size = serializers.IntegerField(min_value=1, max_value=100, default=5)
    max_failures = serializers.IntegerField(min_value=1, max_value=MAX_DEVICES, default=1)
    timeout_minutes = serializers.IntegerField(
        min_value=5, max_value=MAX_TIMEOUT_MINUTES, default=60)
    settle_minutes = serializers.IntegerField(min_value=1, max_value=240, default=15)
    ready_days = serializers.IntegerField(min_value=0, max_value=30, default=0)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    waits_for = serializers.SerializerMethodField()
    counts = serializers.SerializerMethodField()
    created_by_name = PersonName(source="created_by")
    approved_by_name = PersonName(source="approved_by")
    started_by_name = PersonName(source="started_by")

    class Meta:
        model = UpgradeJob
        fields = [
            "id", "name", "description", "platform", "platform_id", "version",
            "target", "target_id", "maintenance", "maintenance_id", "in_window",
            "start_at",
            "notify_channels", "notify_channel_ids",
            "copy_ahead", "backup_config",
            "keep_pairs", "ready_days", "ready_runner", "device_ids", "first_devices", "pause_after_first", "batch_size",
            "max_failures", "timeout_minutes", "check_devices", "settle_minutes", "status", "status_display", "detail",
            "waits_for", "counts", "created_by_name", "approved_by_name", "approved_at", "approved_until",
            "started_by_name", "started_at", "finished_at", "permissions",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "in_window", "status", "detail", "approved_at", "approved_until",
                            "started_at", "finished_at", "created_at", "updated_at"]

    @staticmethod
    def _ref(obj, name=""):
        if obj is None:
            return {"id": None, "name": name} if name else None
        return {"id": str(obj.pk), "name": obj.name}

    def get_platform(self, obj) -> dict | None:
        return self._ref(obj.platform, obj.platform_name)

    def get_target(self, obj) -> dict | None:
        return self._ref(obj.target, obj.target_name)

    def get_maintenance(self, obj) -> dict | None:
        event = obj.maintenance
        if event is None:
            return {"id": None, "name": "Deleted maintenance"} if obj.in_window else None
        found = event.window_at() if event.is_open else None
        return {**self._ref(event), "starts_at": found and found[0], "ends_at": found and found[1]}

    @extend_schema_field(inline_serializer("UpgradeChannel", {
        "id": serializers.UUIDField(), "name": serializers.CharField(),
    }, many=True))
    def get_notify_channels(self, obj):
        return [{"id": str(c.pk), "name": c.name} for c in obj.notify_channels.all()]

    def get_waits_for(self, obj) -> str:
        return upgrades.waits_for(obj)

    def get_counts(self, obj) -> dict:
        """How many devices are in each state, also the ones the caller can't see."""
        if hasattr(obj, "n_total"):
            out = {s: getattr(obj, f"n_{s}") for s in UpgradeDevice.Status.values}
        else:
            out = dict.fromkeys(UpgradeDevice.Status.values, 0)
            out.update(obj.devices.order_by().values_list("status").annotate(Count("pk")))
        out["total"] = sum(out.values())
        return out

    def validate_version(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("A version is required.")
        return value

    def validate_device_ids(self, value):
        ids = list(dict.fromkeys(value))
        request = self.context["request"]
        tenant = self.context["view"]._tenant_or_403()
        found = {d.pk: d for d in _devices(request.user, tenant, "change").filter(pk__in=ids)
                 .select_related("device_type")}
        if len(found) != len(ids):
            raise serializers.ValidationError(
                "Some of these devices don't exist, or you may not change them.")
        return [found[pk] for pk in ids]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        now = self.instance
        if now is not None and now.status not in now.EDITABLE:
            raise serializers.ValidationError("An upgrade that was started can't be changed.")
        user = self.context["request"].user
        if now is not None and "device_ids" not in attrs:
            if upgrades.hidden_devices(now, user, "change"):
                raise serializers.ValidationError(
                    {"device_ids": "It has devices that you may not change."})
            devices = [r.device for r in now.devices.select_related("device__device_type")
                       if r.device is not None]
        else:
            if now is not None and upgrades.hidden_devices(now, user, "view"):
                raise serializers.ValidationError(
                    {"device_ids": "It has devices that you can't see."})
            devices = attrs["device_ids"]
        platform = attrs.get("platform") or getattr(now, "platform", None)
        version = attrs.get("version") or getattr(now, "version", "")
        if platform is None:
            raise serializers.ValidationError({"platform_id": "Choose a platform."})
        images = upgrades.images_of(platform.pk, version)
        if not images:
            raise serializers.ValidationError(
                {"version": "There is no software image of this version. Add one first."})
        target = attrs.get("target") or getattr(now, "target", None)
        if target is None:
            raise serializers.ValidationError({"target_id": "Choose an automation target."})
        if why := upgrades.why_not_target(target):
            raise serializers.ValidationError({"target_id": why})
        if (event := attrs.get("maintenance")) is not None:
            if event.kind != MaintenanceEventKind.MAINTENANCE:
                raise serializers.ValidationError(
                    {"maintenance_id": "Choose a maintenance, not an outage."})
            if why := upgrades.window(UpgradeJob(in_window=True, maintenance=event))[1]:
                raise serializers.ValidationError({"maintenance_id": why})
        start = attrs.get("start_at")
        if start is not None and start != getattr(now, "start_at", None) and (
                start <= timezone.now()):
            raise serializers.ValidationError({"start_at": "Choose a time in the future."})
        start = attrs["start_at"] if "start_at" in attrs else getattr(now, "start_at", None)
        window = attrs["maintenance"] if "maintenance" in attrs else getattr(now, "maintenance", None)
        if attrs.get("copy_ahead", getattr(now, "copy_ahead", False)) and (
                window is None and start is None):
            raise serializers.ValidationError(
                {"copy_ahead": "Choose a start time or a maintenance: the image is copied while it "
                               "waits for that."})
        if window is not None and start is not None and upgrades.window(
                UpgradeJob(in_window=True, maintenance=window), start)[1]:
            raise serializers.ValidationError(
                {"start_at": f"The maintenance {window.name} is over by then."})
        busy = upgrades.busy_devices([d.pk for d in devices], but=now and now.pk)
        stack = upgrades.stacked(devices)
        wrong = [f"{d.name}: {why}" for d in devices if (why := upgrades.why_not_device(
            d, platform.pk, version, images, busy, stack))]
        if wrong:
            more = [f"And {len(wrong) - 10} more."] if len(wrong) > 10 else []
            raise serializers.ValidationError({"device_ids": wrong[:10] + more})
        if attrs.get("backup_config", getattr(now, "backup_config", False)):
            if why := upgrade_backup.why_no_devices(self.context["view"]._tenant_or_403(),
                                                    devices):
                raise serializers.ValidationError({"backup_config": why})
        attrs["device_ids"] = devices
        return attrs

    def _stamp(self, data) -> list:
        devices = data.pop("device_ids")
        for name in ("platform", "target"):
            if name in data:
                data[f"{name}_name"] = data[name].name
        if "maintenance" in data:
            data["in_window"] = data["maintenance"] is not None
        # Any change needs a new look.
        data.update(status=UpgradeJob.Status.WAITING, approved_by=None, approved_at=None,
                    approved_until=None, approved_images="", approved_back={}, late_told=False,
                    ready_by=None, ready_asked_at=None, ready_auto_at=None,
                    changed_by=self.context["request"].user)
        return devices

    @transaction.atomic
    def create(self, data):
        devices = self._stamp(data)
        if upgrades.solo(data["tenant"]):
            data["status"] = UpgradeJob.Status.READY
        job = super().create({**data, "created_by": self.context["request"].user})
        upgrades.lay_out(job, devices)
        self._ask(job)
        return job

    def _ask(self, job):
        if upgrades.needs_approval(job):
            upgrade_tell.tell(job, upgrade_tell.ASK, actor=self.context["request"].user)

    @transaction.atomic
    def update(self, job, data):
        # Somebody may have started it since it was checked.
        now = upgrades._locked(job.pk)
        if now is None or now.status not in now.EDITABLE:
            raise serializers.ValidationError("An upgrade that was started can't be changed.")
        devices = self._stamp(data)
        if upgrades.solo(job.tenant):
            data["status"] = UpgradeJob.Status.READY
        job = super().update(job, data)
        upgrades.lay_out(job, devices)
        self._ask(job)
        return job


class UpgradeJobDetailSerializer(UpgradeJobSerializer):
    """One job, with its devices and what the caller may do with it."""

    devices = serializers.SerializerMethodField()
    hidden_devices = serializers.SerializerMethodField()
    images = serializers.SerializerMethodField()
    #: What ``approve`` wants back: that this is what was looked at.
    revision = serializers.SerializerMethodField()
    needs_approval = serializers.SerializerMethodField()
    approval_ended = serializers.SerializerMethodField()
    why_not_approve = serializers.SerializerMethodField()
    why_not_run = serializers.SerializerMethodField()
    #: Why the caller can't have the devices checked for readiness now.
    why_not_ready = serializers.SerializerMethodField()
    back_of = serializers.SerializerMethodField()
    went_back = serializers.SerializerMethodField()
    back_versions = serializers.SerializerMethodField()
    go_back = serializers.SerializerMethodField()

    class Meta(UpgradeJobSerializer.Meta):
        fields = [*UpgradeJobSerializer.Meta.fields, "devices", "hidden_devices",
                  "images", "revision", "needs_approval", "approval_ended", "why_not_approve", "why_not_run",
                  "why_not_ready",
                  "back_of", "went_back", "back_versions", "go_back"]

    def _rows(self, obj):
        rows = getattr(obj, "_rows_seen", None)
        if rows is None:
            user = self.context["request"].user
            every = list(obj.devices.select_related("device"))
            seen = set(_devices(user, obj.tenant, "view").filter(
                pk__in=[r.device_id for r in every if r.device_id]).values_list("pk", flat=True))
            # A deleted device can't be checked, so its name is for who sees every device.
            all_seen = rbac.has_unscoped_action(user, obj.tenant, "device", "view")
            rows = obj._rows_seen = (
                [r for r in every if r.device_id in seen or (r.device_id is None and all_seen)],
                len(every))
        return rows

    def get_devices(self, obj) -> list[dict]:
        user = self.context["request"].user
        rows = self._rows(obj)[0]
        may = _nameable(user, obj.tenant, rows)
        return UpgradeDeviceSerializer(
            rows, many=True, context={
                **self.context, "partners": _partners(user, obj.tenant, rows), "may_name": may,
                "checked": obj.check_devices, "back": bool(obj.back_of_id),
                "backup": obj.backup_config}).data

    def get_images(self, obj) -> list[dict]:
        """``{id, file_name, checksum, source_url}`` of the images of this
        version that the caller may view."""
        if obj.platform_id is None:
            return []
        qs = rbac.restrict_queryset(
            SoftwareImage.objects.filter(
                tenant=obj.tenant, platform_id=obj.platform_id, version=obj.version),
            self.context["request"].user, obj.tenant, "softwareimage", "view")
        return [{"id": str(i.pk), "file_name": i.file_name, "checksum": i.checksum,
                 "source_url": i.source_url} for i in qs.order_by("file_name", "pk")]

    def get_revision(self, obj) -> str:
        return upgrades.revision(obj)

    def get_hidden_devices(self, obj) -> int:
        rows, total = self._rows(obj)
        return total - len(rows)

    def get_needs_approval(self, obj) -> bool:
        return upgrades.needs_approval(obj)

    def get_approval_ended(self, obj) -> bool:
        """Whether it needs an approval because the one it had has ended."""
        return upgrades.needs_approval(obj) and upgrades.approval_ended(obj)

    def get_why_not_approve(self, obj) -> str:
        return upgrades.why_not_approve(obj, self.context["request"].user)

    def get_why_not_run(self, obj) -> str:
        return upgrades.why_not_run(obj, self.context["request"].user)

    def get_why_not_ready(self, obj) -> str:
        return upgrade_ready.why_not(obj, self.context["request"].user)

    def get_back_of(self, obj) -> dict | None:
        """The upgrade whose devices this one puts back."""
        return self._ref(obj.back_of)

    def get_went_back(self, obj) -> list[dict]:
        """The upgrades that put devices of this one back."""
        return [self._ref(j) for j in obj.went_back.order_by("created_at")]

    def get_back_versions(self, obj) -> list[dict]:
        """``{version, possible}`` of the versions its devices came from: whether
        there is a software image to go back to."""
        have = upgrades.back_keys(obj)
        return [{"version": v, "possible": v in have}
                for v in sorted({r.from_version for r in self._rows(obj)[0]} - {"", obj.version})]

    def get_go_back(self, obj) -> dict:
        """``{failed, all, failed_no_config, all_no_config, versions, needs_approval,
        approval_ended, why_not}``: how many devices the caller can put back now, the failed ones and
        with those that succeeded, and how many of them have no saved configuration."""
        return upgrade_back.offer(obj, self.context["request"].user)


_CANDIDATES = inline_serializer("UpgradeCandidate", {
    "id": serializers.UUIDField(), "name": serializers.CharField(),
    "site": serializers.CharField(allow_null=True),
    "role": serializers.CharField(allow_null=True),
    "device_type": serializers.CharField(),
    "software_version": serializers.CharField(allow_blank=True),
    "software_target": serializers.CharField(allow_blank=True),
    "partners": serializers.ListField(child=serializers.CharField()),
    "why_not": serializers.CharField(allow_blank=True),
    "suggested": serializers.BooleanField(),
}, many=True)


class UpgradeJobViewSet(IntegrationToggleMixin, TenantScopedViewSet):
    integration_keys = ("upgrades",)
    queryset = (
        UpgradeJob.objects.select_related(
            "tenant", "platform", "target__script", "maintenance__status", "created_by",
            "approved_by", "started_by", "back_of")
        .prefetch_related("notify_channels")
        .annotate(n_total=Count("devices"), **{
            f"n_{s}": Count("devices", filter=Q(devices__status=s))
            for s in UpgradeDevice.Status.values})
        .order_by("-created_at")
    )
    serializer_class = UpgradeJobSerializer
    rbac_action_map = {"candidates": "view", "log": "view", "approve": "approve", "start": "run",
                       "ready": "run", "pause": "run", "cancel": "run", "retry": "run",
                       "go_back": "run", "report": "view",
                       "report_file": "view"}

    def get_serializer_class(self):
        # The list and what is written carry no devices.
        return UpgradeJobDetailSerializer if self.action == "retrieve" else UpgradeJobSerializer

    @extend_schema(parameters=[
        OpenApiParameter("status", OpenApiTypes.STR, OpenApiParameter.QUERY,
                         description=f"One of {', '.join(UpgradeJob.Status.values)}."),
        OpenApiParameter("platform", OpenApiTypes.UUID, OpenApiParameter.QUERY),
        OpenApiParameter("search", OpenApiTypes.STR, OpenApiParameter.QUERY),
    ])
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    def get_queryset(self):
        qs = super().get_queryset()
        if not self.request:
            return qs
        params = self.request.query_params
        if s := params.get("search", "").strip():
            qs = qs.filter(Q(name__icontains=s) | Q(version__icontains=s)
                           | Q(platform_name__icontains=s))
        if status := params.get("status"):
            if status not in UpgradeJob.Status.values:
                raise ValidationError(
                    {"status": f"One of {', '.join(UpgradeJob.Status.values)}."})
            qs = qs.filter(status=status)
        if params.get("platform") and self.action == "list":
            qs = qs.filter(platform_id=_uuid(params, "platform"))
        return qs

    @transaction.atomic
    def perform_destroy(self, instance):
        # Locked, so that it doesn't start in between.
        instance = upgrades._locked(instance.pk) or instance
        if instance.status in UpgradeJob.ACTIVE:
            raise ValidationError({"detail": "This upgrade is still going. Cancel it first."})
        if instance.devices.filter(Q(status="running") | Q(copy_state="running")).exists():
            raise ValidationError({"detail": "A device of this upgrade is still busy. Delete it "
                                             "when that is done."})
        # That one still needs to know what it goes back from.
        if instance.went_back.exclude(status__in=UpgradeJob.FINAL).exists():
            raise ValidationError({"detail": "Devices still go back from this upgrade. Finish or "
                                             "cancel that upgrade first."})
        super().perform_destroy(instance)

    def _act(self, request, when, check, do):
        """``do`` on the locked job. ``when``: the statuses it goes with."""
        pk = self.get_object().pk
        with transaction.atomic():
            job = upgrades._locked(pk)
            if job is None or job.status not in when:
                state = job.get_status_display().lower() if job else "deleted"
                raise ValidationError({"detail": f"This upgrade is {state}."})
            if why := check and check(job, request.user):
                raise PermissionDenied(why)
            do(job)
        job = self.get_queryset().filter(pk=pk).first()
        return Response(UpgradeJobDetailSerializer(
            job, context=self.get_serializer_context()).data)

    @extend_schema(
        request=inline_serializer("UpgradeApproval", {"revision": serializers.CharField()}),
        responses=UpgradeJobDetailSerializer)
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        """Approve it. ``revision`` is the one of the upgrade that was looked at."""

        def do(job):
            if request.data.get("revision") != upgrades.revision(job):
                raise ValidationError({"detail": "This upgrade or its software image was changed "
                                                 "after you opened it. Look at it again."})
            upgrades.approve(job, request.user)

        return self._act(request, (*UpgradeJob.EDITABLE, UpgradeJob.Status.PAUSED),
                         upgrades.why_not_approve, do)

    @extend_schema(request=None, responses=UpgradeJobDetailSerializer)
    @action(detail=True, methods=["post"])
    def ready(self, request, pk=None):
        """Look whether the devices that still wait are ready for their upgrade.
        Nothing is installed, so it needs no approval. The outcome comes in
        ``ready`` of each device."""
        return self._act(
            request, (*UpgradeJob.EDITABLE, *UpgradeJob.ACTIVE, UpgradeJob.Status.PAUSED),
            upgrade_ready.why_not, lambda job: upgrade_ready.begin(job, request.user))

    @extend_schema(request=None, responses=UpgradeJobDetailSerializer)
    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        """Start it, or go on with a paused one. With a maintenance the devices
        wait until it is on."""
        return self._act(request, (*UpgradeJob.EDITABLE, UpgradeJob.Status.PAUSED),
                         upgrades.why_not_run, lambda job: upgrades.start(job, request.user))

    @extend_schema(request=None, responses=UpgradeJobDetailSerializer)
    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None):
        """No more devices start. The ones that are busy finish."""
        return self._act(request, UpgradeJob.ACTIVE, None,
                         lambda job: upgrades.pause(job, request.user))

    @extend_schema(request=None, responses=UpgradeJobDetailSerializer)
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """End it for good. The devices that are busy finish."""
        when = [s for s in UpgradeJob.Status if s not in UpgradeJob.FINAL]
        return self._act(request, when, None,
                         lambda job: upgrades.cancel(job, request.user))

    @extend_schema(request=None, responses=UpgradeJobDetailSerializer)
    @action(detail=True, methods=["post"])
    def retry(self, request, pk=None):
        """The failed devices again, before what is left."""

        def do(job):
            if job.devices.filter(status="running").exists():
                raise ValidationError({"detail": "Wait until the busy devices are done."})
            if not upgrades.retry(job, request.user):
                raise ValidationError({"detail": "No device failed."})

        return self._act(request, (UpgradeJob.Status.PAUSED, UpgradeJob.Status.FAILED),
                         upgrades.why_not_run, do)

    @extend_schema(
        request=inline_serializer("UpgradeGoBack", {
            "which": serializers.ChoiceField(["failed", "all"], default="failed"),
            "config": serializers.BooleanField(default=True)}),
        responses=inline_serializer("UpgradeWentBack", {
            "upgrades": inline_serializer("UpgradeBack", {
                "id": serializers.UUIDField(), "name": serializers.CharField(),
                "status": serializers.CharField()}, many=True),
            "skipped": inline_serializer("UpgradeNotBack", {
                "device": serializers.CharField(), "why": serializers.CharField()}, many=True)}))
    @action(detail=True, methods=["post"], url_path="go-back")
    def go_back(self, request, pk=None):
        """Put devices back on the version they came from, in a new upgrade that
        starts right away. ``which``: the ``failed`` ones, or ``all`` that got the
        new version. ``config``: also have the configuration from before the upgrade
        put back; a device without a saved one is skipped then. It waits for approval when the image of the old version was
        changed after this one was approved, or when that approval has ended."""
        which = request.data.get("which", "failed")
        if which not in ("failed", "all"):
            raise ValidationError({"which": "One of failed, all."})
        config = request.data.get("config", True)
        if not isinstance(config, bool):
            raise ValidationError({"config": "True or false."})
        made, skipped = [], []

        def do(job):
            nonlocal made, skipped
            made, skipped = upgrade_back.go_back(
                job, request.user, which, config)
            if not made:
                raise ValidationError({"detail": " ".join(
                    [f"{s['device']}: {s['why']}" for s in skipped[:10]])
                    or "There is no device to put back."})

        self._act(request, upgrade_back.WHEN, upgrade_back.why_not, do)
        return Response({"upgrades": [
            {"id": str(j.pk), "name": j.name, "status": j.status} for j in made],
            "skipped": skipped}, status=201)

    @extend_schema(
        parameters=[OpenApiParameter("row", OpenApiTypes.UUID, OpenApiParameter.QUERY,
                                     required=True, description="The ``id`` in ``devices``."),
                    OpenApiParameter("of", OpenApiTypes.STR, OpenApiParameter.QUERY,
                                     description="``ready``: of its readiness check.")],
        responses=inline_serializer("UpgradeLog", {
            "log": serializers.CharField(allow_blank=True),
            "why_not": serializers.CharField(allow_blank=True)}))
    @action(detail=True, methods=["get"])
    def log(self, request, pk=None):
        """What the runner printed for one device, before it starts for copying its
        image ahead. For who may run or approve
        upgrades, and with a script for who may see that script."""
        job = self.get_object()
        row = (job.devices.select_related("device", "deploy_run__script_run__script__tenant",
                                          "ready_run__script_run__script__tenant",
                                          "copy_run__script_run__script__tenant")
               .filter(pk=_uuid(request.query_params, "row")).first())
        if row is None or not _devices(request.user, job.tenant, "view").filter(
                pk=row.device_id).exists():
            raise NotFound()
        why, run = "", (row.ready_run if request.query_params.get("of") == "ready"
                        else row.copy_run if row.status == "pending" and row.copy_run_id
                        else row.deploy_run)
        if not any(rbac.has_action(request.user, job.tenant, upgrades.SLUG, a)
                   for a in ("run", "approve")):
            why = "Only who may run or approve software upgrades can see the log."
        elif run is not None and run.script_run is not None:
            from scripting.visibility import can_see

            script = run.script_run.script
            if not (rbac.has_action(request.user, job.tenant, "script", "view")
                    and can_see(script, request.user)):
                why = "You can't see this script, so not its log either."
        return Response({"log": "" if why else upgrade_progress.text_of(run), "why_not": why})

    @extend_schema(methods=["GET"], summary="What an upgrade report can hold", request=None,
                   responses={200: OpenApiTypes.OBJECT})
    @extend_schema(methods=["POST"], summary="Make the report of an upgrade (PDF)",
                   request=upgrade_report.UpgradeReportRequestSerializer,
                   responses={(200, "application/pdf"): OpenApiTypes.BINARY,
                              200: OpenApiTypes.OBJECT})
    @action(detail=True, methods=["get", "post"])
    def report(self, request, pk=None):
        """The upgrade as a PDF, with what the caller sees of it. ``?estimate=1``
        says what it would cost, ``?print=1`` keeps it for a print link."""
        job = self.get_object()
        if request.method == "GET":
            return upgrade_report.describe()
        return upgrade_report.make(request, job, UpgradeJobDetailSerializer(
            job, context=self.get_serializer_context()).data)

    @extend_schema(summary="A kept upgrade report PDF",
                   responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    @action(detail=True, methods=["get"], url_path=r"report/(?P<token>[^/.]+)",
            url_name="report-file")
    def report_file(self, request, pk=None, token=""):
        return upgrade_report.kept(request, self.get_object(), token)

    @extend_schema(
        parameters=[
            OpenApiParameter("platform", OpenApiTypes.UUID, OpenApiParameter.QUERY, required=True),
            OpenApiParameter("version", OpenApiTypes.STR, OpenApiParameter.QUERY, required=True),
            OpenApiParameter("job", OpenApiTypes.UUID, OpenApiParameter.QUERY,
                             description="The job being changed: its own devices count as free."),
        ],
        responses=_CANDIDATES,
    )
    @action(detail=False, methods=["get"], pagination_class=None)
    def candidates(self, request):
        """The devices of a platform that the caller may change, and per device
        why it can't go to the version."""
        from api.natural import natural
        from api.software_target import Targets

        tenant = self._tenant_or_403()
        platform_id = _uuid(request.query_params, "platform")
        version = request.query_params.get("version", "").strip()
        if not version:
            raise ValidationError({"version": "A version is required."})
        job = _uuid(request.query_params, "job") if request.query_params.get("job") else None
        rows = list(
            _devices(request.user, tenant, "change")
            .filter(Q(platform_id=platform_id)
                    | Q(platform__isnull=True, device_type__platform_id=platform_id))
            .select_related("device_type__platform", "platform", "site", "role")
            .order_by(natural("name"), "pk"))
        images = upgrades.images_of(platform_id, version)
        busy = upgrades.busy_devices([d.pk for d in rows], but=job)
        stack = upgrades.stacked(rows)
        targets = Targets(tenant.pk)
        partners = _partners(request.user, tenant, rows)
        out = []
        for d in rows:
            why = upgrades.why_not_device(d, platform_id, version, images, busy, stack)
            goal = targets.of(d)[0]
            out.append({
                "id": str(d.pk), "name": d.name, "site": d.site.name if d.site else None,
                "role": d.role.name if d.role else None, "device_type": d.device_type.name,
                "software_version": d.software_version, "software_target": goal,
                "partners": [p["name"] for p in partners.get(d.pk, [])],
                "why_not": why, "suggested": not why and goal == version,
            })
        return Response(out)


class UpgradeCheckSerializer(ObjectPermsSerializerMixin, serializers.ModelSerializer):
    platform = serializers.SerializerMethodField()
    platform_id = TenantScopedPrimaryKeyRelatedField(
        source="platform", queryset=Platform.objects.all(), write_only=True)
    expect_display = serializers.CharField(source="get_expect_display", read_only=True)

    class Meta:
        model = UpgradeCheck
        fields = ["id", "platform", "platform_id", "name", "command", "expect",
                  "expect_display", "text", "enabled", "permissions", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]
        # The clash on the name is told in ``validate``.
        validators = []

    def get_platform(self, obj) -> dict:
        """``{id, name}``."""
        return {"id": str(obj.platform_id), "name": obj.platform.name}

    def _clean(self, clean, value):
        try:
            return clean(value)
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from None

    def validate_name(self, value):
        return self._clean(upgrade_own.clean_text, value)

    def validate_command(self, value):
        return self._clean(upgrade_own.clean_command, value)

    def validate_text(self, value):
        return self._clean(upgrade_own.clean_text, value)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        now = {k: attrs.get(k, getattr(self.instance, k, None))
               for k in ("platform", "name", "expect", "text")}
        if now["expect"] == UpgradeCheck.Expect.LINES:
            attrs["text"] = ""
        elif not now["text"]:
            raise serializers.ValidationError({"text": "Which text to look for?"})
        others = UpgradeCheck.objects.filter(platform=now["platform"])
        if self.instance is not None:
            others = others.exclude(pk=self.instance.pk)
        if others.filter(name=now["name"]).exists():
            raise serializers.ValidationError(
                {"name": "This platform already has a check with this name."})
        moved = self.instance is None or self.instance.platform_id != now["platform"].pk
        if moved and others.count() >= upgrade_own.MOST:
            raise serializers.ValidationError(
                f"A platform has at most {upgrade_own.MOST} checks of its own.")
        return attrs


class UpgradeCheckViewSet(IntegrationToggleMixin, TenantScopedViewSet):
    """The operator's own checks of the devices of a platform, before and after
    an upgrade (:mod:`integrations.upgrade_own`)."""

    integration_keys = ("upgrades",)
    queryset = UpgradeCheck.objects.select_related("platform").order_by("platform__name", "name")
    serializer_class = UpgradeCheckSerializer

    @extend_schema(parameters=[
        OpenApiParameter("platform", OpenApiTypes.UUID, OpenApiParameter.QUERY)])
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request and self.request.query_params.get("platform"):
            qs = qs.filter(platform_id=_uuid(self.request.query_params, "platform"))
        return qs

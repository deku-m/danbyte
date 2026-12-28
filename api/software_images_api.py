"""Software images and targets over the API (#395).

* ``/api/software-images/`` - CRUD, bulk edit and delete, ``?platform=``,
  ``?status=``, ``?version=``, ``?device_type=`` (the images that fit it) and
  ``?search=``. A row carries how many devices and VMs run its version.
* ``/api/software-targets/`` - the version some devices or VMs of a platform
  should run (:mod:`api.software_target`), ``?platform=`` and ``?site=``.

* ``/api/software-images/<id>/file/`` - attach the file itself, download or
  remove it, and ``/api/software-files/<link>/<name>`` for a device in an
  upgrade (:mod:`api.software_files`).

This changes nothing on a device. An image belongs where its platform does; a target for a
site is that site's, one without a site is the tenant's.
"""
from __future__ import annotations

import uuid

from django.db import transaction
from django.db.models import Count, Exists, F, OuterRef, Q
from django.db.models.functions import Coalesce
from django.http import Http404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiParameter,
    extend_schema,
    extend_schema_field,
    inline_serializer,
)
from rest_framework import serializers
from rest_framework.decorators import (
    action,
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from auth_api import rbac
from core.models import Tag
from core.stored_files import delete_unnamed
from core.tags import TAGS

from . import software_files, software_target
from .bulk_delete import SafeBulkDeleteMixin
from .bulk_edit import BulkEditMixin, BulkEditSpec
from .cf_search import cf_text_q
from .models import (
    DeviceRole,
    DeviceType,
    Platform,
    Site,
    SoftwareImage,
    SoftwareImageStatus,
    SoftwareTarget,
)
from .natural import natural
from .serializers import (
    CustomFieldsSerializerMixin,
    NumIdModelSerializer,
    ObjectPermsSerializerMixin,
    TaggableSerializerMixin,
    TagSerializer,
    TenantScopedPrimaryKeyRelatedField,
)
from .views import _get_active_tenant
from .viewsets import TenantScopedViewSet

_REF = inline_serializer("SoftwareRef", {
    "id": serializers.UUIDField(), "name": serializers.CharField(),
}, allow_null=True)


def _ref(obj):
    if obj is None:
        return None
    return {"id": str(obj.pk), "name": getattr(obj, "name", None) or str(obj)}


def _uuid(params, name):
    raw = params.get(name)
    if not raw:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        raise ValidationError({name: "A valid UUID."}) from None


def _version(value: str) -> str:
    value = (value or "").strip()
    if not value:
        raise serializers.ValidationError("A version is required.")
    return value


def _cleaned(clean, value):
    try:
        return clean(value)
    except ValueError as exc:
        raise serializers.ValidationError(str(exc)) from None


def _running(request, tenant) -> dict:
    """``{(platform id, version): {"devices": {device type id: n}, "virtual_machines":
    {None: n}}}`` of what the caller may view, by effective platform. Two grouped
    queries, however many images."""
    from .software_versions_api import _visible

    out: dict = {}
    if tenant is None:
        return out
    for key, qs in _visible(request, tenant):
        platform = (Coalesce("platform_id", "device_type__platform_id")
                    if key == "devices" else F("platform_id"))
        typed = ("device_type_id",) if key == "devices" else ()
        rows = (
            qs.exclude(software_version="").order_by().annotate(_plat=platform)
            .values("_plat", "software_version", *typed).annotate(n=Count("pk"))
        )
        for r in rows:
            counts = out.setdefault((r["_plat"], r["software_version"]), {})
            counts.setdefault(key, {})[r.get("device_type_id")] = r["n"]
    return out


class SoftwareImageSerializer(
    CustomFieldsSerializerMixin, TaggableSerializerMixin, ObjectPermsSerializerMixin,
    NumIdModelSerializer,
):
    cf_model = "softwareimage"

    platform = serializers.SerializerMethodField()
    platform_id = TenantScopedPrimaryKeyRelatedField(
        source="platform", queryset=Platform.objects.all(), write_only=True,
    )
    device_types = serializers.SerializerMethodField()
    device_type_ids = TenantScopedPrimaryKeyRelatedField(
        source="device_types", queryset=DeviceType.objects.all(),
        write_only=True, required=False, many=True,
    )
    checksum_type = serializers.SerializerMethodField()
    #: The file itself is attached.
    has_file = serializers.SerializerMethodField()
    device_count = serializers.SerializerMethodField()
    vm_count = serializers.SerializerMethodField()
    tags = TagSerializer(many=True, read_only=True)
    tag_ids = TenantScopedPrimaryKeyRelatedField(
        source="tags", queryset=Tag.objects.all(),
        write_only=True, required=False, many=True,
    )

    class Meta:
        model = SoftwareImage
        fields = [
            "id", "platform", "platform_id", "version", "status", "file_name",
            "size_bytes", "checksum", "checksum_type", "source_url", "has_file",
            "release_notes_url", "device_types", "device_type_ids", "device_count",
            "vm_count", "description", "tags", "tag_ids", "custom_fields",
            "permissions", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]
        # One field error below instead of DRF's unnamed one.
        validators = []

    @extend_schema_field(_REF)
    def get_platform(self, obj):
        return _ref(obj.platform)

    @extend_schema_field(inline_serializer("SoftwareImageDeviceType", {
        "id": serializers.UUIDField(), "name": serializers.CharField(),
    }, many=True))
    def get_device_types(self, obj):
        return [{"id": str(t.pk), "name": t.name} for t in obj.device_types.all()]

    def get_checksum_type(self, obj) -> str:
        return software_target.CHECKSUMS.get(len(obj.checksum), "")

    def get_has_file(self, obj) -> bool:
        return bool(obj.file)

    def _count(self, obj, key) -> int:
        """How many run the version, of the image's device types only. A VM has
        no device type, so an image limited to some is on none."""
        request = self.context.get("request")
        if request is None:
            return 0
        running = getattr(request, "_software_running", None)
        if running is None:
            running = request._software_running = _running(request, _get_active_tenant(request))
        by_type = running.get((obj.platform_id, obj.version), {}).get(key, {})
        types = {t.pk for t in obj.device_types.all()}
        return sum(n for pk, n in by_type.items() if not types or pk in types)

    def get_device_count(self, obj) -> int:
        return self._count(obj, "devices")

    def get_vm_count(self, obj) -> int:
        return self._count(obj, "virtual_machines")

    def validate_version(self, value):
        return _version(value)

    def validate_file_name(self, value):
        value = (value or "").strip()
        if "/" in value or "\\" in value:
            raise serializers.ValidationError("Only the name of the file, without a folder.")
        return value

    def validate_checksum(self, value):
        return _cleaned(software_target.clean_checksum, value)

    def validate_source_url(self, value):
        return _cleaned(software_target.clean_source_url, value)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        platform, version, file_name = (
            attrs.get(k, getattr(self.instance, k, "")) for k in ("platform", "version", "file_name")
        )
        if self.instance is not None and self.instance.file:
            for field in ("checksum", "size_bytes"):
                if field in attrs and attrs[field] != getattr(self.instance, field):
                    raise serializers.ValidationError({
                        field: "This was measured on the attached file. Attach another file, or "
                               "remove it first."})
        if platform:
            clash = SoftwareImage.objects.filter(
                platform=platform, version=version, file_name=file_name or "")
            if self.instance is not None:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                field = "file_name" if file_name else "version"
                raise serializers.ValidationError(
                    {field: "This platform already has that image."})
        return attrs


class SoftwareTargetSerializer(ObjectPermsSerializerMixin, NumIdModelSerializer):
    platform = serializers.SerializerMethodField()
    platform_id = TenantScopedPrimaryKeyRelatedField(
        source="platform", queryset=Platform.objects.all(), write_only=True,
    )
    device_type = serializers.SerializerMethodField()
    device_type_id = TenantScopedPrimaryKeyRelatedField(
        source="device_type", queryset=DeviceType.objects.all(),
        write_only=True, required=False, allow_null=True,
    )
    role = serializers.SerializerMethodField()
    role_id = TenantScopedPrimaryKeyRelatedField(
        source="role", queryset=DeviceRole.objects.all(),
        write_only=True, required=False, allow_null=True,
    )
    site = serializers.SerializerMethodField()
    site_id = TenantScopedPrimaryKeyRelatedField(
        source="site", queryset=Site.objects.all(),
        write_only=True, required=False, allow_null=True,
    )

    class Meta:
        model = SoftwareTarget
        fields = [
            "id", "platform", "platform_id", "device_type", "device_type_id",
            "role", "role_id", "site", "site_id", "version", "description",
            "permissions", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]
        validators = []

    @extend_schema_field(_REF)
    def get_platform(self, obj):
        return _ref(obj.platform)

    @extend_schema_field(_REF)
    def get_device_type(self, obj):
        t = obj.device_type
        return {"id": str(t.pk), "name": t.name} if t else None

    @extend_schema_field(inline_serializer("SoftwareTargetRole", {
        "id": serializers.UUIDField(), "name": serializers.CharField(),
        "color": serializers.CharField(),
    }, allow_null=True))
    def get_role(self, obj):
        r = obj.role
        return {"id": str(r.pk), "name": r.name, "color": r.color} if r else None

    @extend_schema_field(_REF)
    def get_site(self, obj):
        return _ref(obj.site)

    def validate_version(self, value):
        return _version(value)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        now = {k: attrs.get(k, getattr(self.instance, k, None))
               for k in ("platform", "version", *software_target.WEIGHTS)}
        scope = {f: now[f] for f in software_target.WEIGHTS}
        if not any(scope.values()):
            raise serializers.ValidationError(
                "Choose a device type, a role or a site. For every device, set the target "
                "version on the platform.")
        clash = SoftwareTarget.objects.filter(platform=now["platform"], **{
            (f if v else f"{f}__isnull"): (v or True) for f, v in scope.items()})
        if self.instance is not None:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError("This platform already has a target for these.")
        changed = self.instance is None or any(
            getattr(self.instance, k) != now[k] for k in ("platform", "version", "device_type"))
        if changed and (why := software_target.why_not_target(
                now["platform"], now["version"], now["device_type"])):
            raise serializers.ValidationError({"version": why})
        return attrs


class SoftwareImageViewSet(BulkEditMixin, TenantScopedViewSet):
    queryset = (
        SoftwareImage.objects.select_related("platform")
        .prefetch_related(TAGS, "device_types")
        .order_by(natural("platform__name"), natural("version").desc(), "file_name", "pk")
    )
    serializer_class = SoftwareImageSerializer
    bulk_edit = BulkEditSpec(fields=("status", "description"), custom_fields=True)
    rbac_action_map = {**BulkEditMixin.rbac_action_map, "file": "view",
                       "attach": "change", "detach": "change",
                       "files": "view", "remove_files": "change"}

    @extend_schema(parameters=[
        OpenApiParameter("platform", OpenApiTypes.UUID, OpenApiParameter.QUERY),
        OpenApiParameter("device_type", OpenApiTypes.UUID, OpenApiParameter.QUERY,
                         description="Images for this device type, or for every type."),
        OpenApiParameter("status", OpenApiTypes.STR, OpenApiParameter.QUERY,
                         description=f"One of {', '.join(SoftwareImageStatus.values)}."),
        OpenApiParameter("version", OpenApiTypes.STR, OpenApiParameter.QUERY),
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
            qs = qs.filter(
                Q(version__icontains=s) | Q(file_name__icontains=s)
                | Q(platform__name__icontains=s) | Q(description__icontains=s)
                | Q(checksum__istartswith=s) | cf_text_q(qs.model, s))
        if pid := _uuid(params, "platform"):
            qs = qs.filter(platform_id=pid)
        if tid := _uuid(params, "device_type"):
            limits = SoftwareImage.device_types.through.objects.filter(
                softwareimage_id=OuterRef("pk"))
            qs = qs.filter(~Exists(limits) | Exists(limits.filter(devicetype_id=tid)))
        if version := params.get("version"):
            qs = qs.filter(version=version)
        if status := params.get("status"):
            if status not in SoftwareImageStatus.values:
                raise ValidationError(
                    {"status": f"One of {', '.join(SoftwareImageStatus.values)}."})
            qs = qs.filter(status=status)
        return qs


    @extend_schema(responses=inline_serializer("SoftwareFiles", {
        "count": serializers.IntegerField(),
        "bytes": serializers.IntegerField(),
        "free_bytes": serializers.IntegerField(allow_null=True),
        "files": inline_serializer("SoftwareFile", {
            "id": serializers.UUIDField(), "version": serializers.CharField(),
            "file_name": serializers.CharField(), "platform": serializers.CharField(),
            "bytes": serializers.IntegerField(), "needed": serializers.CharField(
                allow_blank=True, help_text="Why it is still needed; empty when nothing needs it."),
            "removable": serializers.BooleanField()}, many=True)}))
    @action(detail=False, methods=["get"], pagination_class=None)
    def files(self, request):
        """The attached files that the caller can see: how much of the disk they
        take, how much is free, and which ones nothing needs any more."""
        from .software_cleanup import summary

        tenant = self._tenant_or_403()
        may = rbac.restrict_queryset(
            SoftwareImage.objects.filter(tenant=tenant), request.user, tenant,
            "softwareimage", "change")
        return Response(summary(tenant, self.get_queryset(), may))

    @extend_schema(
        request=inline_serializer("SoftwareFilesRemove", {
            "ids": serializers.ListField(child=serializers.UUIDField(), max_length=500)}),
        responses=inline_serializer("SoftwareFilesRemoved", {
            "removed": serializers.IntegerField(), "bytes": serializers.IntegerField(),
            "kept": inline_serializer("SoftwareFileKept", {
                "name": serializers.CharField(), "why": serializers.CharField()}, many=True)}))
    @action(detail=False, methods=["post"], url_path="remove-files")
    def remove_files(self, request):
        """Remove the attached files of these images. The images stay, with the
        size and checksum. A file that an unfinished upgrade needs is kept."""
        from .software_cleanup import in_upgrade

        ids = serializers.ListField(child=serializers.UUIDField(), max_length=500,
                                    allow_empty=False)
        try:
            wanted = ids.run_validation(request.data.get("ids"))
        except ValidationError as exc:
            raise ValidationError({"ids": exc.detail}) from None
        rows = [i for i in self.get_queryset().filter(pk__in=wanted) if i.file]
        busy = in_upgrade(self._tenant_or_403())
        removed, size, kept = 0, 0, []
        for image in rows:
            if (image.platform_id, image.version) in busy:
                kept.append({"name": str(image), "why": "An upgrade that isn't finished needs it."})
                continue
            self._keep(image, "")
            removed, size = removed + 1, size + (image.size_bytes or 0)
        return Response({"removed": removed, "bytes": size, "kept": kept})

    @extend_schema(responses={200: OpenApiTypes.BINARY})
    @action(detail=True, methods=["get"], url_path="file", parser_classes=[MultiPartParser])
    def file(self, request, pk=None):
        """The attached file."""
        image = self.get_object()
        if not image.file:
            raise Http404
        return software_files.response(image)

    @extend_schema(
        request={"multipart/form-data": inline_serializer("SoftwareImageFile", {
            "file": serializers.FileField(),
            "checksum": serializers.CharField(required=False, help_text=(
                "What the vendor says it is. Another file is refused.")),
        })},
        responses=SoftwareImageSerializer)
    @file.mapping.post
    def attach(self, request, pk=None):
        """Attach the file, in place of the last one. Danbyte measures its size and
        checksum. The name of an image that has none is that of the file."""
        image = self.get_object()
        upload = request.FILES.get("file")
        if upload is None:
            raise ValidationError({"file": "Choose a file."})
        if why := software_files.too_big(upload.size):
            raise ValidationError({"file": why})
        try:
            name = software_files.clean_name(upload.name)
        except ValueError as exc:
            raise ValidationError({"file": str(exc)}) from None
        try:
            expected = software_target.clean_checksum(request.data.get("checksum") or "")
            checksum = software_files.measure(upload, expected)
        except ValueError as exc:
            raise ValidationError({"checksum": str(exc)}) from None
        self._keep(image, upload, checksum=checksum, size_bytes=upload.size,
                   file_name=image.file_name or name)
        return Response(self.get_serializer(self.get_object()).data)

    @extend_schema(request=None, responses=SoftwareImageSerializer)
    @file.mapping.delete
    def detach(self, request, pk=None):
        """Remove the attached file. What is known of it stays."""
        self._keep(self.get_object(), "")
        return Response(self.get_serializer(self.get_object()).data)

    def _keep(self, image, upload, **values) -> None:
        stored = ""
        try:
            with transaction.atomic():
                row = self.get_queryset().model.objects.select_for_update().get(pk=image.pk)
                old = row.file.name if row.file else ""
                for field, value in values.items():
                    setattr(row, field, value)
                if row.file_name != image.file_name and SoftwareImage.objects.filter(
                        platform=row.platform_id, version=row.version,
                        file_name=row.file_name).exclude(pk=row.pk).exists():
                    raise ValidationError({"file": "This platform already has that image."})
                if upload:
                    upload.seek(0)
                    row.file.save(upload.name, upload, save=False)
                    stored = row.file.name
                else:
                    row.file = ""
                row.save()
                transaction.on_commit(lambda: delete_unnamed([old]))
        except Exception:
            if stored:
                delete_unnamed([stored])
            raise


@extend_schema(responses={200: OpenApiTypes.BINARY})
@api_view(["GET", "HEAD"])
@authentication_classes([])
# A device can't sign in: the link is signed, for one file and not for long.
@permission_classes([AllowAny])
def software_file(request, token, name):
    """The attached file of an image, for a device in a software upgrade."""
    image = software_files.image_of(token)
    if image is None or name != (image.file_name or "image"):
        raise Http404
    return software_files.response(image, request.method)


class SoftwareTargetViewSet(SafeBulkDeleteMixin, TenantScopedViewSet):
    rbac_action_map = {"bulk_delete": "delete"}
    queryset = (
        SoftwareTarget.objects.select_related("platform", "device_type", "role", "site")
        .order_by(natural("platform__name"), natural("site__name"), natural("role__name"),
                  natural("device_type__name"), "pk")
    )
    serializer_class = SoftwareTargetSerializer

    @extend_schema(parameters=[
        OpenApiParameter("platform", OpenApiTypes.UUID, OpenApiParameter.QUERY),
        OpenApiParameter("site", OpenApiTypes.UUID, OpenApiParameter.QUERY),
    ])
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request:
            for name in ("platform", "site"):
                if value := _uuid(self.request.query_params, name):
                    qs = qs.filter(**{f"{name}_id": value})
        return qs

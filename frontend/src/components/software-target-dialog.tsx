import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"

import type {
  DeviceRole,
  SoftwareImage,
  SoftwareTarget,
  SoftwareTargetWritePayload,
} from "@/lib/api"
import { useSiteOptions } from "@/lib/use-site-options"
import { apiAll } from "@/lib/api-all"
import { useSaveObject } from "@/lib/save-object"
import { DeviceTypePicker } from "@/components/device-type-picker"
import {
  FormCombobox,
  FormFooter,
  FormText,
  useFieldErrors,
} from "@/components/forms"
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

/** A platform's images, and their versions that may be a target. */
export function useTargetVersions(platformId?: string) {
  const q = useQuery({
    queryKey: ["software-images", "platform", platformId],
    queryFn: () =>
      apiAll<SoftwareImage>(`/api/software-images/?platform=${platformId}`),
    enabled: !!platformId,
    // Only an aid: without the right to see images the field is free text.
    retry: false,
  })
  const images = q.data?.results ?? []
  const versions = [
    ...new Set(
      images.filter((i) => i.status !== "blocked").map((i) => i.version)
    ),
  ]
  return { query: q, images, versions }
}

/** Every list that shows a target or what follows from one. */
export function invalidateSoftwareTargets(
  qc: ReturnType<typeof useQueryClient>
) {
  for (const key of [
    "software-targets",
    "devices",
    "device",
    "virtual-machines",
    "virtual-machine",
    "lifecycle-versions",
  ])
    qc.invalidateQueries({ queryKey: [key] })
}

/** Add or edit the version some devices of a platform should run (#395). */
export function SoftwareTargetDialog({
  platform,
  target,
  open,
  onOpenChange,
}: {
  platform: { id: string; name: string }
  target: SoftwareTarget | null
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>
            {target ? "Edit target" : `Add target for ${platform.name}`}
          </DialogTitle>
        </DialogHeader>
        {open && (
          <TargetForm
            key={target?.id ?? "new"}
            platformId={platform.id}
            target={target}
            onDone={() => onOpenChange(false)}
          />
        )}
      </DialogContent>
    </Dialog>
  )
}

function TargetForm({
  platformId,
  target,
  onDone,
}: {
  platformId: string
  target: SoftwareTarget | null
  onDone: () => void
}) {
  const qc = useQueryClient()
  const saveObject = useSaveObject()
  const { fieldErrors, handleApiError } = useFieldErrors()
  const [version, setVersion] = useState(target?.version ?? "")
  const [siteId, setSiteId] = useState(target?.site?.id ?? null)
  const [roleId, setRoleId] = useState(target?.role?.id ?? null)
  const [typeId, setTypeId] = useState(target?.device_type?.id ?? null)
  const [description, setDescription] = useState(target?.description ?? "")

  const { versions } = useTargetVersions(platformId)
  const sites = useSiteOptions()
  const roles = useQuery({
    queryKey: ["device-roles-picker"],
    queryFn: () =>
      apiAll<Pick<DeviceRole, "id" | "name" | "color">>(
        "/api/device-roles/?picker=1"
      ),
    staleTime: 10 * 60_000,
  })

  const save = useMutation({
    mutationFn: () => {
      const payload: SoftwareTargetWritePayload = {
        platform_id: platformId,
        site_id: siteId,
        role_id: roleId,
        device_type_id: typeId,
        version: version.trim(),
        description: description.trim(),
      }
      return saveObject<SoftwareTarget>({
        objectType: "api.softwaretarget",
        endpoint: "/api/software-targets/",
        id: target?.id,
        base: target ?? undefined,
        payload,
      })
    },
    onSuccess: () => {
      invalidateSoftwareTargets(qc)
      toast.success(target ? "Updated target" : "Added target")
      onDone()
    },
    onError: (err) => {
      const msg = handleApiError(err)
      if (msg) toast.error(msg)
    },
  })

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate()
      }}
      className="@container grid gap-4"
    >
      <FormText
        label="Version"
        required
        autoFocus
        mono
        value={version}
        onChange={setVersion}
        suggestions={versions}
        placeholder="17.9.5"
        error={fieldErrors.version}
      />
      <FormCombobox
        label="Site"
        value={siteId}
        onChange={setSiteId}
        options={sites.options.map((s) => ({
          value: s.id,
          label: s.name,
        }))}
        noneLabel="Any site"
        placeholder="Any site"
        searchPlaceholder="Search sites…"
        emptyText="No sites."
        error={fieldErrors.site_id}
      />
      <FormCombobox
        label="Role"
        value={roleId}
        onChange={setRoleId}
        options={(roles.data?.results ?? []).map((r) => ({
          value: r.id,
          label: r.name,
          color: r.color,
        }))}
        noneLabel="Any role"
        placeholder="Any role"
        searchPlaceholder="Search roles…"
        emptyText="No device roles."
        error={fieldErrors.role_id}
      />
      <DeviceTypePicker
        value={typeId}
        onChange={setTypeId}
        noneLabel="Any device type"
        placeholder="Any device type"
        info="A target with a device type is for devices only, not for virtual machines."
        error={fieldErrors.device_type_id}
      />
      <FormText
        label="Description"
        value={description}
        onChange={setDescription}
        error={fieldErrors.description}
      />
      <FormFooter
        onCancel={onDone}
        submitting={save.isPending}
        submitLabel={target ? "Save changes" : "Add target"}
        disabled={!version.trim() || !(siteId || roleId || typeId)}
      />
    </form>
  )
}

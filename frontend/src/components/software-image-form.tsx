import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { X } from "lucide-react"
import { toast } from "sonner"

import { ApiError, api, apiUpload, formatBytes } from "@/lib/api"
import type {
  Platform,
  SoftwareImage,
  SoftwareImageStatus,
  SoftwareImageWritePayload,
} from "@/lib/api"
import { apiAll } from "@/lib/api-all"
import { useSaveObject } from "@/lib/save-object"
import { SOFTWARE_IMAGE_STATUSES } from "@/components/cells/software-image-status"
import { CustomFieldInputs } from "@/components/custom-field-inputs"
import { SoftwareFileField } from "@/components/software-file-field"
import { DeviceTypePicker } from "@/components/device-type-picker"
import {
  FormColumn,
  FormColumns,
  FormCombobox,
  FormFooter,
  FormSection,
  FormSelect,
  FormTags,
  FormText,
  FormTextarea,
  useFieldErrors,
} from "@/components/forms"
import { Badge } from "@/components/ui/badge"

/** Software image create/edit (#395). */
export function SoftwareImageForm({
  image,
  platformId: initialPlatform,
  onSaved,
  onCancel,
}: {
  image?: SoftwareImage
  /** Preselected on a new image. */
  platformId?: string
  onSaved: (v: SoftwareImage) => void
  onCancel: () => void
}) {
  const qc = useQueryClient()
  const { fieldErrors, handleApiError } = useFieldErrors()
  // Made, but its file wasn't sent: saving again goes on with this one.
  const [made, setMade] = useState<SoftwareImage | null>(null)
  const [file, setFile] = useState<File | null>(null)
  const [attached, setAttached] = useState(image?.has_file ?? false)
  const [sent, setSent] = useState<number | null>(null)
  const saveObject = useSaveObject()

  const [platformId, setPlatformId] = useState<string | null>(
    image?.platform.id ?? initialPlatform ?? null
  )
  const [version, setVersion] = useState(image?.version ?? "")
  const [status, setStatus] = useState<string>(image?.status ?? "allowed")
  const [types, setTypes] = useState<{ id: string; label: string }[]>(
    image?.device_types.map((t) => ({ id: t.id, label: t.name })) ?? []
  )
  const [fileName, setFileName] = useState(image?.file_name ?? "")
  const [size, setSize] = useState(
    image?.size_bytes != null ? String(image.size_bytes) : ""
  )
  const [checksum, setChecksum] = useState(image?.checksum ?? "")
  const [sourceUrl, setSourceUrl] = useState(image?.source_url ?? "")
  const [notesUrl, setNotesUrl] = useState(image?.release_notes_url ?? "")
  const [description, setDescription] = useState(image?.description ?? "")
  const [tagIds, setTagIds] = useState<number[]>(
    image?.tags.map((t) => t.id) ?? []
  )
  const [customFields, setCustomFields] = useState<Record<string, unknown>>(
    image?.custom_fields ?? {}
  )

  const platforms = useQuery({
    queryKey: ["platforms-picker"],
    queryFn: () =>
      apiAll<Pick<Platform, "id" | "name">>("/api/platforms/?picker=1"),
    staleTime: 10 * 60_000,
  })

  const save = useMutation({
    mutationFn: async () => {
      let now = made ?? image
      // Removed: then the size and checksum can be changed again.
      if (now?.has_file && !attached && !file) {
        now = await api<SoftwareImage>(`/api/software-images/${now.id}/file/`, {
          method: "DELETE",
        })
        setMade(now)
      }
      const measured = !!file || (attached && !!now)
      const payload: SoftwareImageWritePayload = {
        platform_id: platformId ?? "",
        version: version.trim(),
        status: status as SoftwareImageStatus,
        device_type_ids: types.map((t) => t.id),
        file_name: fileName.trim(),
        // Danbyte measures these on an attached file.
        ...(measured
          ? {}
          : {
              size_bytes: size.trim() === "" ? null : Number(size),
              checksum: checksum.trim(),
            }),
        source_url: sourceUrl.trim(),
        release_notes_url: notesUrl.trim(),
        description: description.trim(),
        tag_ids: tagIds,
        custom_fields: customFields,
      }
      const saved = await saveObject<SoftwareImage>({
        objectType: "api.softwareimage",
        endpoint: "/api/software-images/",
        id: now?.id,
        base: now,
        payload,
      })
      if (!file) return saved
      setMade(saved)
      const body = new FormData()
      if (checksum.trim()) body.set("checksum", checksum.trim())
      body.set("file", file, file.name)
      setSent(0)
      return apiUpload<SoftwareImage>(
        `/api/software-images/${saved.id}/file/`,
        body,
        setSent
      ).finally(() => setSent(null))
    },
    onSuccess: (saved) => {
      qc.invalidateQueries({ queryKey: ["software-images"] })
      qc.invalidateQueries({ queryKey: ["software-image", saved.id] })
      toast.success(
        image ? `Updated ${saved.version}` : `Created ${saved.version}`
      )
      onSaved(saved)
    },
    onError: (err) => {
      if (err instanceof ApiError && err.status === 413) {
        toast.error(
          "The web server in front of Danbyte refuses a file this large. The page Software images in the docs says what to change."
        )
        return
      }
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
      className="grid gap-4"
    >
      <FormColumns>
        <FormColumn>
          <FormSection title="Image" card>
            <FormCombobox
              label="Platform"
              required
              value={platformId}
              onChange={setPlatformId}
              options={(platforms.data?.results ?? []).map((p) => ({
                value: p.id,
                label: p.name,
              }))}
              placeholder="Select a platform…"
              searchPlaceholder="Search platforms…"
              emptyText="No platforms."
              error={fieldErrors.platform_id}
            />
            <FormText
              label="Version"
              required
              mono
              value={version}
              onChange={setVersion}
              placeholder="17.9.5"
              info="Write it the way devices report it, so that Danbyte can compare them."
              error={fieldErrors.version}
            />
            <FormSelect
              label="Status"
              value={status}
              onChange={(v) => setStatus(v ?? "allowed")}
              options={SOFTWARE_IMAGE_STATUSES.map((s) => ({
                value: s.value,
                label: <Badge variant={s.variant}>{s.label}</Badge>,
              }))}
              info="A blocked version can't be chosen as a target."
              error={fieldErrors.status}
            />
            <div className="grid gap-2">
              <DeviceTypePicker
                label="Device types"
                value={null}
                onChange={() => undefined}
                placeholder={types.length ? "Add device types" : "All"}
                info="Only for these. Leave empty when it fits every device type of the platform."
                excludeIds={types.map((t) => t.id)}
                onPickMany={(items) =>
                  setTypes((prev) => [
                    ...prev,
                    ...items.filter((i) => !prev.some((p) => p.id === i.id)),
                  ])
                }
                error={fieldErrors.device_type_ids}
              />
              {types.length > 0 && (
                <div className="flex flex-wrap gap-1">
                  {types.map((t) => (
                    <Badge key={t.id} variant="secondary" className="gap-1">
                      {t.label}
                      <button
                        type="button"
                        aria-label={`Remove ${t.label}`}
                        onClick={() =>
                          setTypes((prev) => prev.filter((x) => x.id !== t.id))
                        }
                      >
                        <X className="h-3 w-3" />
                      </button>
                    </Badge>
                  ))}
                </div>
              )}
            </div>
          </FormSection>
        </FormColumn>
        <FormColumn>
          <FormSection title="File" card>
            <SoftwareFileField
              file={file}
              attached={
                attached ? (made ?? image)?.file_name || "the file" : null
              }
              sent={sent}
              onPick={(f) => {
                setFile(f)
                if (!f) return
                setFileName(f.name)
                // Of the last file, so it says nothing of this one.
                if (attached) setChecksum("")
              }}
              onRemove={() => setAttached(false)}
              error={fieldErrors.file}
            />
            <FormText
              label="File name"
              mono
              value={fileName}
              onChange={setFileName}
              placeholder="cat9k_iosxe.17.09.05.SPA.bin"
              error={fieldErrors.file_name}
            />
            {!file && (
              <FormText
                label="Size in bytes"
                type="number"
                inputMode="numeric"
                min={0}
                value={size}
                onChange={setSize}
                disabled={attached}
                hint={formatBytes(Number(size)) || undefined}
                error={fieldErrors.size_bytes}
              />
            )}
            <FormText
              label="Checksum"
              mono
              value={checksum}
              onChange={setChecksum}
              disabled={attached && !file}
              hint={
                file
                  ? "Paste the one of the vendor, and Danbyte refuses another file. Empty: Danbyte measures it"
                  : undefined
              }
              info="MD5, SHA-1, SHA-256, SHA-384 or SHA-512. Danbyte sees which one it is."
              error={fieldErrors.checksum}
            />
            <FormText
              label="Where it is kept"
              mono
              value={sourceUrl}
              onChange={setSourceUrl}
              placeholder="https://files.example.com/cat9k.bin"
              info="The address in your own file store, without a password. When it is filled in, devices fetch the file there, also when a file is attached here."
              error={fieldErrors.source_url}
            />
            <FormText
              label="Release notes"
              type="url"
              value={notesUrl}
              onChange={setNotesUrl}
              placeholder="https://"
              error={fieldErrors.release_notes_url}
            />
            <FormTextarea
              label="Description"
              value={description}
              onChange={setDescription}
              rows={3}
              error={fieldErrors.description}
            />
          </FormSection>
        </FormColumn>
      </FormColumns>
      <FormTags
        label="Tags"
        value={tagIds}
        onChange={setTagIds}
        error={fieldErrors.tag_ids}
      />
      <CustomFieldInputs
        model="softwareimage"
        value={customFields}
        onChange={setCustomFields}
      />
      <FormFooter
        writes={
          file
            ? "POST /api/software-images/{}/file/"
            : image?.has_file && !attached
              ? "DELETE /api/software-images/{}/file/"
              : undefined
        }
        onCancel={onCancel}
        submitting={save.isPending}
        submitLabel={image ? "Save changes" : "Create image"}
        disabled={!platformId || !version.trim()}
      />
    </form>
  )
}

import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Link } from "@tanstack/react-router"
import { toast } from "sonner"

import type {
  AutomationTarget,
  MaintenanceEvent,
  NotificationChannel,
  Platform,
  SoftwareImage,
  UpgradeJob,
  UpgradeJobDetail,
  UpgradeJobWritePayload,
} from "@/lib/api"
import { api } from "@/lib/api"
import { apiAll } from "@/lib/api-all"
import { useSaveObject } from "@/lib/save-object"
import { useMe } from "@/lib/use-me"
import { softwareImageStatusLabel } from "@/components/cells/software-image-status"
import {
  CheckList,
  Field,
  FormCheckbox,
  FormColumn,
  FormColumns,
  FormCombobox,
  FormDateTime,
  FormFooter,
  FormSection,
  FormText,
  FormTextarea,
  useFieldErrors,
} from "@/components/forms"
import { UpgradeDevicePicker } from "@/components/upgrade-device-picker"

/** Plan or change a software upgrade (#395). */
export function UpgradeForm({
  job,
  platformId: initialPlatform,
  version: initialVersion,
  onSaved,
  onCancel,
}: {
  job?: UpgradeJobDetail
  platformId?: string
  version?: string
  onSaved: (j: UpgradeJob) => void
  onCancel: () => void
}) {
  const qc = useQueryClient()
  const { canDo } = useMe()
  const { fieldErrors, handleApiError } = useFieldErrors()
  const saveObject = useSaveObject()

  const [name, setName] = useState(job?.name ?? "")
  const [description, setDescription] = useState(job?.description ?? "")
  const [platformId, setPlatformId] = useState<string | null>(
    job?.platform.id ?? initialPlatform ?? null
  )
  const [version, setVersion] = useState<string | null>(
    job?.version ?? initialVersion ?? null
  )
  const [targetId, setTargetId] = useState<string | null>(
    job?.target.id ?? null
  )
  const [maintenanceId, setMaintenanceId] = useState<string | null>(
    job?.maintenance?.id ?? null
  )
  const [devices, setDevices] = useState<Set<string>>(
    () => new Set(job?.devices.flatMap((d) => (d.device ? [d.device] : [])))
  )
  const [first, setFirst] = useState(String(job?.first_devices ?? 1))
  const [pause, setPause] = useState(job?.pause_after_first ?? true)
  const [batch, setBatch] = useState(String(job?.batch_size ?? 5))
  const [failures, setFailures] = useState(String(job?.max_failures ?? 1))
  const [timeout, setTimeout_] = useState(String(job?.timeout_minutes ?? 60))

  const [check, setCheck] = useState(job?.check_devices ?? true)
  const [settle, setSettle] = useState(String(job?.settle_minutes ?? 15))

  const [startAt, setStartAt] = useState(job?.start_at ?? "")
  const [backup, setBackup] = useState(job?.backup_config ?? false)
  const [copyAhead, setCopyAhead] = useState(job?.copy_ahead ?? false)
  const [pairs, setPairs] = useState(job?.keep_pairs ?? true)
  const [readyDays, setReadyDays] = useState(String(job?.ready_days ?? 3))
  const [readyRunner, setReadyRunner] = useState(job?.ready_runner ?? false)
  const [channels, setChannels] = useState<string[]>(
    job?.notify_channels.map((c) => c.id) ?? []
  )

  const platforms = useQuery({
    queryKey: ["platforms-picker"],
    queryFn: () =>
      apiAll<Pick<Platform, "id" | "name">>("/api/platforms/?picker=1"),
    staleTime: 10 * 60_000,
  })
  const images = useQuery({
    queryKey: ["software-images", "platform", platformId],
    queryFn: () =>
      apiAll<SoftwareImage>(`/api/software-images/?platform=${platformId}`),
    enabled: !!platformId,
  })
  const targets = useQuery({
    queryKey: ["automation-targets", "upgrades"],
    queryFn: () => apiAll<AutomationTarget>("/api/automation-targets/"),
  })
  const events = useQuery({
    queryKey: ["maintenance-events", "upgrades"],
    queryFn: () =>
      apiAll<MaintenanceEvent>(
        "/api/monitoring/maintenance-events/?open=1&kind=maintenance"
      ),
    enabled: canDo("maintenanceevent", "view"),
  })

  const seesChannels = canDo("notificationchannel", "view")
  const channelList = useQuery({
    queryKey: ["monitoring-channels"],
    queryFn: () => apiAll<NotificationChannel>("/api/monitoring/channels/"),
    enabled: seesChannels,
  })

  const integrations = useQuery({
    queryKey: ["integrations-enabled"],
    queryFn: () => api<Record<string, boolean>>("/api/integrations/enabled/"),
    staleTime: 60_000,
  })

  // One row per version: an image per device type is one choice here.
  const versions = new Map<string, SoftwareImage>()
  for (const i of images.data?.results ?? [])
    if (i.status !== "blocked" && !versions.has(i.version))
      versions.set(i.version, i)
  const usable = (targets.data?.results ?? []).filter(
    (t) => t.upgrades && t.enabled
  )

  const save = useMutation({
    mutationFn: () => {
      const payload: UpgradeJobWritePayload = {
        name: name.trim(),
        description: description.trim(),
        platform_id: platformId ?? "",
        version: version ?? "",
        target_id: targetId ?? "",
        maintenance_id: maintenanceId,
        start_at: startAt || null,
        device_ids: [...devices],
        first_devices: Number(first),
        pause_after_first: pause,
        batch_size: Number(batch),
        max_failures: Number(failures),
        timeout_minutes: Number(timeout),
        check_devices: check,
        settle_minutes: Number(settle),
        backup_config: backup,
        copy_ahead: copyAhead && (!!maintenanceId || !!startAt),
        keep_pairs: pairs,
        ready_days: maintenanceId || startAt ? Number(readyDays) : 0,
        ready_runner: readyRunner,
        // Left as they are by somebody who can't see them.
        ...(seesChannels ? { notify_channel_ids: channels } : {}),
      }
      return saveObject<UpgradeJob>({
        objectType: "integrations.upgradejob",
        endpoint: "/api/upgrades/",
        id: job?.id,
        base: job,
        payload,
      })
    },
    onSuccess: (saved) => {
      qc.invalidateQueries({ queryKey: ["upgrades"] })
      qc.invalidateQueries({ queryKey: ["upgrade", saved.id] })
      qc.invalidateQueries({ queryKey: ["upgrade-candidates"] })
      toast.success(job ? `Updated ${saved.name}` : `Created ${saved.name}`)
      onSaved(saved)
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
      className="grid gap-4"
    >
      <FormColumns>
        <FormColumn>
          <FormSection title="Upgrade" card>
            <FormText
              label="Name"
              required
              value={name}
              onChange={setName}
              placeholder="Access switches to 17.9.5"
              error={fieldErrors.name}
            />
            <FormCombobox
              label="Platform"
              required
              value={platformId}
              onChange={(v) => {
                setPlatformId(v)
                setVersion(null)
                setDevices(new Set())
              }}
              options={(platforms.data?.results ?? []).map((p) => ({
                value: p.id,
                label: p.name,
              }))}
              placeholder="Select a platform…"
              searchPlaceholder="Search platforms…"
              emptyText="No platforms."
              error={fieldErrors.platform_id}
            />
            <FormCombobox
              label="Version"
              required
              value={version}
              onChange={(v) => {
                setVersion(v)
                setDevices(new Set())
              }}
              options={[...versions.values()].map((i) => ({
                value: i.version,
                label: `${i.version} (${softwareImageStatusLabel(i.status).toLowerCase()})`,
              }))}
              placeholder={
                platformId ? "Select a version…" : "Choose a platform first"
              }
              searchPlaceholder="Search versions…"
              emptyText="No software images of this platform."
              info="From the software images of the platform. A blocked one is not offered."
              error={fieldErrors.version}
            />
            <FormCombobox
              label="Automation target"
              required
              value={targetId}
              onChange={setTargetId}
              options={usable.map((t) => ({
                value: t.id,
                label: `${t.name} (${t.kind_display})`,
              }))}
              placeholder="Select a target…"
              searchPlaceholder="Search targets…"
              emptyText="No target is marked for software upgrades."
              info="What installs the image: your own AWX job, webhook or script. Mark it with Use for software upgrades."
              error={fieldErrors.target_id}
            />
            {targets.data && usable.length === 0 && (
              <p className="text-xs text-muted-foreground">
                No target is marked for software upgrades yet. Turn on Use for
                software upgrades on one of the{" "}
                <Link to="/automation-targets" className="link">
                  automation targets
                </Link>
                .
              </p>
            )}
            <FormTextarea
              label="Description"
              value={description}
              onChange={setDescription}
              rows={2}
              error={fieldErrors.description}
            />
          </FormSection>
        </FormColumn>
        <FormColumn>
          <FormSection title="How it goes" card>
            <FormDateTime
              label="Start at"
              value={startAt}
              onChange={setStartAt}
              clearable
              info="Somebody presses Schedule before that. Empty: it starts when you press Start, or with the maintenance."
              error={fieldErrors.start_at}
            />
            <FormCombobox
              label="Maintenance"
              value={maintenanceId}
              onChange={setMaintenanceId}
              options={(events.data?.results ?? []).map((e) => ({
                value: e.id,
                label: e.recurrence_summary
                  ? `${e.name} (${e.recurrence_summary})`
                  : e.name,
              }))}
              placeholder="None"
              searchPlaceholder="Search maintenance…"
              emptyText="No open maintenance."
              info="Devices start only while it is on. A device that is busy when it ends still finishes."
              error={fieldErrors.maintenance_id}
            />
            {(maintenanceId || startAt) && (
              <FormCheckbox
                label="Copy the image ahead"
                checked={copyAhead}
                onChange={setCopyAhead}
                hint="Begins when you press Schedule. Your automation must know how to only copy"
              />
            )}
            <FormText
              label="Devices that go first"
              type="number"
              inputMode="numeric"
              min={0}
              max={50}
              value={first}
              onChange={setFirst}
              hint="When one of these fails, the upgrade stops"
              error={fieldErrors.first_devices}
            />
            <FormCheckbox
              label="Wait for me after the first"
              checked={pause}
              onChange={setPause}
              hint={
                startAt || maintenanceId
                  ? "The rest waits until somebody presses Continue, also at night"
                  : "Somebody presses Continue before the rest starts"
              }
            />
            <FormText
              label="Devices at the same time after that"
              type="number"
              inputMode="numeric"
              min={1}
              max={100}
              value={batch}
              onChange={setBatch}
              error={fieldErrors.batch_size}
            />
            <FormCheckbox
              label="Never two redundant devices at the same time"
              checked={pairs}
              onChange={setPairs}
              hint="One waits until the device that backs it up is done, and isn't upgraded while that is down"
            />
            <FormText
              label="Stop after failed devices"
              type="number"
              inputMode="numeric"
              min={1}
              max={500}
              value={failures}
              onChange={setFailures}
              error={fieldErrors.max_failures}
            />
            <FormText
              label="Minutes per device"
              type="number"
              inputMode="numeric"
              min={5}
              max={1440}
              value={timeout}
              onChange={setTimeout_}
              info="Without a result by then, the device counts as failed. The job in AWX is not stopped."
              error={fieldErrors.timeout_minutes}
            />
            {(integrations.data?.oxidized || backup) && (
              <FormCheckbox
                label="Back up the config before the install"
                checked={backup}
                onChange={setBackup}
                hint="By Oxidized. Without a new backup nothing is installed"
              />
            )}
            {fieldErrors.backup_config && (
              <p className="text-xs text-destructive">
                {fieldErrors.backup_config}
              </p>
            )}
            <FormCheckbox
              label="Check each device before and after"
              checked={check}
              onChange={setCheck}
              hint="Its version, monitoring, ports and neighbours, as far as Danbyte reads them"
            />
            {check && (
              <FormText
                label="Minutes to be as it was"
                type="number"
                inputMode="numeric"
                min={1}
                max={240}
                value={settle}
                onChange={setSettle}
                info="After your automation is done. What isn't back by then makes the device fail."
                error={fieldErrors.settle_minutes}
              />
            )}
          </FormSection>
          <FormSection title="Readiness check" card>
            {(maintenanceId || startAt) && (
              <FormText
                label="Days before it starts"
                type="number"
                inputMode="numeric"
                min={0}
                max={30}
                value={readyDays}
                onChange={setReadyDays}
                info="Who works on it gets a message when a device isn't ready. With 0 it is only done when somebody presses Check readiness."
                error={fieldErrors.ready_days}
              />
            )}
            <FormCheckbox
              label="Have the automation look too"
              checked={readyRunner}
              onChange={setReadyRunner}
              hint="It signs in and looks at the free space and the image server. Your automation must know how to only look"
            />
          </FormSection>
          {seesChannels && (
            <FormSection title="Messages" card>
              <Field
                label="Channels"
                info="Told when it waits for approval, is approved, isn't ready, pauses by itself, or is done. Who works on it or can approve it hears that anyway."
                error={fieldErrors.notify_channel_ids}
              >
                <CheckList
                  options={(channelList.data?.results ?? []).map((c) => ({
                    value: c.id,
                    label: c.name,
                    hint: c.kind,
                  }))}
                  value={channels}
                  onChange={setChannels}
                  className="max-h-32"
                  empty="No notification channels yet."
                />
              </Field>
            </FormSection>
          )}
        </FormColumn>
      </FormColumns>
      <FormSection title="Devices" card>
        {platformId && version ? (
          <UpgradeDevicePicker
            platformId={platformId}
            version={version}
            jobId={job?.id}
            value={devices}
            onChange={setDevices}
            error={fieldErrors.device_ids}
          />
        ) : (
          <p className="text-sm text-muted-foreground">
            Choose a platform and a version to see its devices.
          </p>
        )}
      </FormSection>
      <FormFooter
        onCancel={onCancel}
        submitting={save.isPending}
        submitLabel={job ? "Save changes" : "Create upgrade"}
        disabled={
          !name.trim() ||
          !platformId ||
          !version ||
          !targetId ||
          devices.size === 0
        }
      />
    </form>
  )
}

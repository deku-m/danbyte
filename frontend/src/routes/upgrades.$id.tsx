import { createFileRoute, Link, useNavigate } from "@tanstack/react-router"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  Check,
  ClipboardCheck,
  Pause,
  Play,
  RotateCcw,
  Square,
} from "lucide-react"
import { useCallback, useMemo, useState } from "react"

import { api } from "@/lib/api"
import type { UpgradeJob, UpgradeJobDetail } from "@/lib/api"
import { apiErrorToast } from "@/lib/api-toast"
import { useDateFormat } from "@/lib/datetime"
import { useMe } from "@/lib/use-me"
import { useUrlTab } from "@/lib/use-url-tab"
import { DeleteButton, EditButton } from "@/components/action-ribbon"
import { ChangeLogPanel } from "@/components/audit/change-log-panel"
import { JournalPanel } from "@/components/audit/journal-panel"
import { TimeCell } from "@/components/cells/time-ago"
import {
  UpgradeStatusBadge,
  isUpgradeActive,
  isUpgradeOver,
} from "@/components/cells/upgrade-status"
import {
  UpgradeProgress,
  buildUpgradeDeviceColumns,
} from "@/components/columns/upgrade-columns"
import { ConfirmDialog } from "@/components/confirm-dialog"
import { DataTable } from "@/components/data-table"
import { DetailHero, DetailShell, DetailTab } from "@/components/detail-shell"
import { KvCard, dash, mono } from "@/components/kv-card"
import type { KvRow } from "@/components/kv-card"
import { Loading } from "@/components/loading"
import { QueryError } from "@/components/query-error"
import { Button } from "@/components/ui/button"
import { Section } from "@/components/ui/section"
import { UpgradeGoBack } from "@/components/upgrade-go-back"
import { UpgradeBar } from "@/components/upgrade-progress"
import { UpgradeDeleteDialog } from "@/components/upgrade-delete-dialog"
import { UpgradeReportButton } from "@/components/upgrade-report-dialog"

export const Route = createFileRoute("/upgrades/$id")({
  component: UpgradePage,
})

type Act = "approve" | "start" | "pause" | "cancel" | "retry" | "ready"

function UpgradePage() {
  const { id } = Route.useParams()
  const q = useQuery({
    queryKey: ["upgrade", id],
    queryFn: () => api<UpgradeJobDetail>(`/api/upgrades/${id}/`),
    // One that waits is approved, or started, by somebody else.
    refetchInterval: (s) =>
      !s.state.data
        ? false
        : isUpgradeActive(s.state.data) || isChecking(s.state.data)
          ? 5000
          : isUpgradeOver(s.state.data)
            ? false
            : 15_000,
  })
  if (q.isLoading) return <Loading />
  if (q.isError)
    return (
      <div className="p-6">
        <QueryError error={q.error} />
      </div>
    )
  if (!q.data) return null
  return <Body job={q.data} />
}

/** Whether its devices are being checked for readiness now. */
const isChecking = (j: UpgradeJobDetail) =>
  j.devices.some((d) => d.ready_state && d.ready_state !== "done")

/** Whether its start time is still to come. */
const isPlanned = (j: UpgradeJobDetail) =>
  !!j.start_at && new Date(j.start_at).getTime() > Date.now()

const plural = (n: number) => (n === 1 ? "1 device" : `${n} devices`)

/** What pressing the button does, before it does it. */
function confirmText(
  act: Act,
  j: UpgradeJobDetail,
  at: (iso: string | null) => string
) {
  const left = j.counts.pending
  const during = j.maintenance
    ? ` while the maintenance ${j.maintenance.name} is on`
    : ""
  const planned = isPlanned(j)
  const when = planned
    ? `Starts at ${at(j.start_at)}${during}.`
    : during
      ? `Starts${during}.`
      : "This starts right away."
  if (act === "cancel")
    return {
      title: `Cancel ${j.name}?`,
      description: `${plural(left)} will not be upgraded, and this can't be started again. Devices that are busy finish.`,
      label: "Cancel upgrade",
      pending: "Cancelling…",
    }
  if (act === "retry")
    return {
      title: `Retry ${plural(j.counts.failed)}?`,
      description: `${when} The failed ones go first${left ? `, then the ${plural(left)} that are left` : ""}. A device may restart.`,
      label: "Retry failed",
      pending: "Starting…",
    }
  const go = j.status === "paused"
  const verb = planned ? "Schedule" : "Start"
  return {
    title: go ? `Continue ${j.name}?` : `${verb} ${j.name}?`,
    description: `${plural(left)} go${left === 1 ? "es" : ""} to ${j.version} with ${j.target.name}. ${when} A device may restart.${j.copy_ahead ? " Until then, the image is copied ahead." : ""}`,
    label: go ? "Continue" : verb,
    pending: planned ? "Scheduling…" : "Starting…",
  }
}

/** The one thing to know now: why it waits or stopped, or what to do. */
function note(j: UpgradeJobDetail, at: (iso: string | null) => string): string {
  if (j.waits_for && isPlanned(j))
    return `It starts at ${at(j.start_at)}${j.maintenance ? `, with the maintenance ${j.maintenance.name}` : ""}.`
  if (j.waits_for) return j.waits_for
  if (j.approval_ended)
    return `The approval ended on ${at(j.approved_until)}. ${j.why_not_approve || "Approve it again to go on."}`
  if (j.detail) return j.detail
  if (j.status !== "waiting" && j.status !== "ready") return ""
  if (j.needs_approval)
    return j.why_not_approve || "It waits for your approval."
  return j.why_not_run
}

function Body({ job: j }: { job: UpgradeJobDetail }) {
  const [tab, setTab] = useUrlTab<"overview" | "journal" | "history">(
    "overview"
  )
  const nav = useNavigate()
  const qc = useQueryClient()
  const { canDo } = useMe()
  const { formatDateTime } = useDateFormat()
  const [asking, setAsking] = useState<Act | null>(null)
  const [deleting, setDeleting] = useState<UpgradeJob | null>(null)
  const goBack = useCallback(() => nav({ to: "/upgrades" }), [nav])

  const act = useMutation({
    mutationFn: (what: Act) =>
      api<UpgradeJobDetail>(`/api/upgrades/${j.id}/${what}/`, {
        method: "POST",
        // That this is what was looked at: a later change needs a new look.
        ...(what === "approve"
          ? { body: JSON.stringify({ revision: j.revision }) }
          : {}),
      }),
    onSuccess: (r) => {
      qc.setQueryData(["upgrade", j.id], r)
      qc.invalidateQueries({ queryKey: ["upgrades"] })
      setAsking(null)
    },
    onError: (e) => {
      apiErrorToast(e)
      setAsking(null)
      qc.invalidateQueries({ queryKey: ["upgrade", j.id] })
    },
  })

  const editable = j.status === "waiting" || j.status === "ready"
  const final = ["succeeded", "failed", "cancelled"].includes(j.status)
  const canRun = canDo("upgradejob", "run")
  const mayStart = canRun && !j.why_not_run
  const active = j.status === "running" || j.status === "scheduled"
  const message = note(j, formatDateTime)
  const hasReady = j.devices.some((d) => d.ready_state)
  const hasPartners = j.devices.some((d) => d.partners.length)
  const columns = useMemo(
    () =>
      buildUpgradeDeviceColumns(j.version, j.id, {
        ready: hasReady,
        partners: hasPartners,
      }),
    [j.version, j.id, hasReady, hasPartners]
  )
  const text = confirmText(asking ?? "start", j, formatDateTime)

  const what: KvRow[] = [
    {
      label: "Platform",
      value: j.platform.id ? (
        <Link
          to="/platforms/$id"
          params={{ id: j.platform.id }}
          className="link"
        >
          {j.platform.name}
        </Link>
      ) : (
        j.platform.name
      ),
    },
    { label: "Version", value: mono(j.version), copy: j.version },
    {
      label: j.images.length > 1 ? "Images" : "Image",
      value: j.images.length ? (
        <span className="grid min-w-0 gap-1.5 whitespace-normal">
          {j.images.map((i) => (
            <span key={i.id} className="grid min-w-0">
              <Link
                to="/software-images/$id"
                params={{ id: i.id }}
                className="link font-mono text-[13px] break-all"
              >
                {i.file_name || j.version}
              </Link>
              {i.source_url && (
                <span className="text-xs break-all text-muted-foreground">
                  {i.source_url}
                </span>
              )}
            </span>
          ))}
        </span>
      ) : (
        dash
      ),
    },
    {
      label: "Automation target",
      value: j.target.id ? (
        <Link
          to="/automation-targets/$id"
          params={{ id: j.target.id }}
          className="link"
        >
          {j.target.name}
        </Link>
      ) : (
        j.target.name
      ),
    },
    {
      label: "Start at",
      value: j.start_at ? formatDateTime(j.start_at) : dash,
    },
    {
      label: "Maintenance",
      value: j.maintenance?.id ? (
        <Link
          to="/maintenance/$id/edit"
          params={{ id: j.maintenance.id }}
          className="link"
        >
          {j.maintenance.name}
        </Link>
      ) : (
        (j.maintenance?.name ?? "None")
      ),
    },
    ...(j.maintenance || j.start_at
      ? [
          {
            label: "Image copy",
            value: j.copy_ahead ? "Ahead of the upgrade" : "During the upgrade",
          },
        ]
      : []),
    {
      label: "Order",
      value: (
        <span className="whitespace-normal">
          {[
            j.first_devices ? `${plural(j.first_devices)} first` : null,
            j.first_devices && j.pause_after_first
              ? "then wait for a person"
              : null,
            `${j.batch_size} at the same time`,
          ]
            .filter(Boolean)
            .join(", ")}
        </span>
      ),
    },
    {
      label: "Redundant devices",
      value: j.keep_pairs ? "Never at the same time" : "Not looked at",
    },
    {
      label: "Readiness check",
      value: (
        <span className="whitespace-normal">
          {(j.ready_days
            ? `${j.ready_days === 1 ? "1 day" : `${j.ready_days} days`} before it starts`
            : "When a person asks") +
            (j.ready_runner ? ", with the automation" : ", by Danbyte only")}
        </span>
      ),
    },
    ...(j.back_of?.id
      ? [
          {
            label: "Goes back from",
            value: (
              <Link
                to="/upgrades/$id"
                params={{ id: j.back_of.id }}
                className="link"
              >
                {j.back_of.name}
              </Link>
            ),
          },
        ]
      : []),
    ...(j.back_versions.length
      ? [
          {
            label: "Can go back to",
            value: (
              <span className="grid gap-1 whitespace-normal">
                {j.back_versions.map((v) => (
                  <span key={v.version}>
                    <span className="font-mono text-[13px]">{v.version}</span>
                    {!v.possible && ", but it has no software image"}
                  </span>
                ))}
              </span>
            ),
          },
        ]
      : []),
    ...(j.went_back.length
      ? [
          {
            label: "Went back in",
            value: (
              <span className="grid gap-1 whitespace-normal">
                {j.went_back.map((b) => (
                  <Link
                    key={b.id}
                    to="/upgrades/$id"
                    params={{ id: b.id }}
                    className="link"
                  >
                    {b.name}
                  </Link>
                ))}
              </span>
            ),
          },
        ]
      : []),
    { label: "Stops after", value: `${plural(j.max_failures)} failed` },
    { label: "Time per device", value: `${j.timeout_minutes} minutes` },
    {
      label: "Config backup",
      value: j.backup_config ? "By Oxidized, before the install" : "None",
    },
    {
      label: "Checks",
      value: j.check_devices ? (
        <span className="whitespace-normal">
          {`Before and after, ${j.settle_minutes === 1 ? "1 minute" : `${j.settle_minutes} minutes`} to be as it was`}
        </span>
      ) : (
        "None"
      ),
    },
    {
      label: "Messages to",
      value: (
        <span className="whitespace-normal">
          {["Who works on it", ...j.notify_channels.map((c) => c.name)].join(
            ", "
          )}
        </span>
      ),
    },
    {
      label: "Description",
      value: j.description ? (
        <span className="whitespace-normal">{j.description}</span>
      ) : (
        dash
      ),
    },
  ]
  const who: KvRow[] = [
    { label: "Devices done", value: <UpgradeProgress counts={j.counts} /> },
    {
      label: "Made",
      value: <Who name={j.created_by_name} at={j.created_at} />,
    },
    {
      label: "Approved",
      value: <Who name={j.approved_by_name} at={j.approved_at} />,
    },
    ...(j.approved_until
      ? [
          {
            label: "Approved until",
            value: <Who name={null} at={j.approved_until} />,
          },
        ]
      : []),
    {
      label: "Started",
      value: <Who name={j.started_by_name} at={j.started_at} />,
    },
    { label: "Finished", value: <Who name={null} at={j.finished_at} /> },
  ]

  return (
    <DetailShell
      backTo="/upgrades"
      backLabel="Software upgrades"
      title={j.name}
      presence={{ type: "upgradejob", id: j.id }}
      actions={
        <>
          {(j.started_at || final) && <UpgradeReportButton upgrade={j} />}
          {canRun && !final && !j.why_not_ready && (
            <Button
              writes="POST /api/upgrades/{}/ready/"
              size="sm"
              variant="outline"
              onClick={() => act.mutate("ready")}
              disabled={act.isPending}
            >
              <ClipboardCheck className="h-3.5 w-3.5" /> Check readiness
            </Button>
          )}
          {canRun && active && (
            <Button
              writes="POST /api/upgrades/{}/pause/"
              size="sm"
              variant="outline"
              onClick={() => act.mutate("pause")}
              disabled={act.isPending}
            >
              <Pause className="h-3.5 w-3.5" /> Pause
            </Button>
          )}
          {canRun && !final && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => setAsking("cancel")}
              disabled={act.isPending}
            >
              <Square className="h-3.5 w-3.5" /> Cancel upgrade
            </Button>
          )}
          {mayStart &&
            j.counts.failed > 0 &&
            j.counts.running === 0 &&
            (j.status === "paused" || j.status === "failed") && (
              <Button
                size="sm"
                variant="outline"
                onClick={() => setAsking("retry")}
                disabled={act.isPending}
              >
                <RotateCcw className="h-3.5 w-3.5" /> Retry failed
              </Button>
            )}
          {canRun && j.go_back.all > 0 && <UpgradeGoBack job={j} />}
          {j.needs_approval && !j.why_not_approve && (
            <Button
              writes="POST /api/upgrades/{}/approve/"
              size="sm"
              onClick={() => act.mutate("approve")}
              disabled={act.isPending}
            >
              <Check className="h-3.5 w-3.5" /> Approve
            </Button>
          )}
          {mayStart && (editable || j.status === "paused") && (
            <Button
              size="sm"
              onClick={() => setAsking("start")}
              disabled={act.isPending}
            >
              <Play className="h-3.5 w-3.5" />
              {j.status === "paused"
                ? "Continue"
                : isPlanned(j)
                  ? "Schedule"
                  : "Start"}
            </Button>
          )}
        </>
      }
      edit={
        editable &&
        (j.permissions?.change ?? canDo("upgradejob", "change")) && (
          <EditButton to="/upgrades/$id/edit" params={{ id: j.id }} />
        )
      }
      remove={
        !isUpgradeActive(j) &&
        (j.permissions?.delete ?? canDo("upgradejob", "delete")) && (
          <DeleteButton onClick={() => setDeleting(j)} />
        )
      }
      hero={
        <DetailHero
          title={j.name}
          badges={<UpgradeStatusBadge status={j.status} />}
          subtitle={message || undefined}
        />
      }
      tabs={[
        { value: "overview", label: "Overview" },
        { value: "journal", label: "Journal" },
        { value: "history", label: "Change log" },
      ]}
      tab={tab}
      onTabChange={(v) => setTab(v)}
    >
      <DetailTab value="overview">
        <div className="grid grid-cols-1 gap-6">
          {j.started_at && <UpgradeBar counts={j.counts} />}
          <div className="grid grid-cols-1 gap-6 xl:grid-cols-2">
            <KvCard title="Upgrade" rows={what} />
            <KvCard title="Progress" rows={who} />
          </div>
          <Section title="Devices" count={j.counts.total}>
            <DataTable
              data={j.devices}
              columns={columns}
              tableId="upgrade-devices"
              flexColumn="detail"
              embedded
              searchable={j.devices.length > 10}
            />
            {j.hidden_devices > 0 && (
              <p className="mt-2 text-xs text-muted-foreground">
                {plural(j.hidden_devices)} in it that you can't see.
              </p>
            )}
          </Section>
        </div>
      </DetailTab>
      <DetailTab value="journal">
        <JournalPanel objectType="integrations.upgradejob" objectId={j.id} />
      </DetailTab>
      <DetailTab value="history">
        <ChangeLogPanel objectType="integrations.upgradejob" objectId={j.id} />
      </DetailTab>
      <ConfirmDialog
        open={!!asking}
        onOpenChange={(o) => !o && setAsking(null)}
        title={text.title}
        description={text.description}
        confirmLabel={text.label}
        pendingLabel={text.pending}
        destructive={asking === "cancel"}
        pending={act.isPending}
        writes="POST /api/upgrades/{}/{}/"
        onConfirm={() => asking && act.mutate(asking)}
      />
      <UpgradeDeleteDialog
        job={deleting}
        onOpenChange={(o) => !o && setDeleting(null)}
        onDeleted={goBack}
      />
    </DetailShell>
  )
}

function Who({ name, at }: { name: string | null; at: string | null }) {
  if (!at) return dash
  return (
    <span className="flex flex-wrap items-center gap-x-2">
      {name && <span>{name}</span>}
      <TimeCell iso={at} />
    </span>
  )
}

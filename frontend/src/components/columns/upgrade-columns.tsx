import type { ColumnDef } from "@tanstack/react-table"
import { Link } from "@tanstack/react-router"

import type {
  UpgradeDevice,
  UpgradeDeviceStatus,
  UpgradeJob,
  UpgradeJobStatus,
} from "@/lib/api"
import { SortHeader } from "@/components/data-table"
import { dash } from "@/components/cells/dash"
import { platformColumn } from "@/components/cells/platform-cell"
import { timeAgoColumn } from "@/components/cells/time-ago"
import {
  UpgradeDeviceStatusBadge,
  UpgradeStatusBadge,
  upgradeDeviceStatusLabel,
  upgradeStatusLabel,
} from "@/components/cells/upgrade-status"
import { UpgradeCheck, upgradeCheckLabel } from "@/components/upgrade-check"
import { UpgradeReady, upgradeReadyLabel } from "@/components/upgrade-ready"
import { UpgradeSteps, upgradeStepLabel } from "@/components/upgrade-progress"
import { useDateFormat } from "@/lib/datetime"
import { actionsColumn } from "@/components/columns/actions-column"
import type { ActionsColumnOpts } from "@/components/columns/actions-column"
import { Badge } from "@/components/ui/badge"

/** The moment itself: it is often still to come, so "ago" doesn't fit. */
function StartAt({ iso }: { iso: string | null }) {
  const { formatDateTime } = useDateFormat()
  if (!iso) return dash
  return (
    <span className="text-xs whitespace-nowrap">{formatDateTime(iso)}</span>
  )
}

/** "5 of 12", with the failed ones apart. */
export function UpgradeProgress({ counts }: { counts: UpgradeJob["counts"] }) {
  return (
    <span className="flex items-center gap-2 text-xs whitespace-nowrap">
      <span className="num">
        {counts.succeeded} of {counts.total}
      </span>
      {counts.failed > 0 && (
        <Badge variant="destructive" className="num text-[10px]">
          {counts.failed} failed
        </Badge>
      )}
    </span>
  )
}

/** The one source of truth for a table of software upgrades (#395). */
export function buildUpgradeColumns(
  actions?: ActionsColumnOpts<UpgradeJob>
): ColumnDef<UpgradeJob, unknown>[] {
  const cols: ColumnDef<UpgradeJob, unknown>[] = [
    {
      id: "name",
      accessorKey: "name",
      header: ({ column }) => <SortHeader column={column} label="Name" />,
      cell: ({ row }) => (
        <Link
          to="/upgrades/$id"
          params={{ id: row.original.id }}
          className="link font-medium"
        >
          {row.original.name}
        </Link>
      ),
    },
    {
      id: "status",
      accessorKey: "status",
      header: ({ column }) => <SortHeader column={column} label="Status" />,
      cell: ({ row }) => <UpgradeStatusBadge status={row.original.status} />,
      meta: {
        facet: {
          kind: "enum",
          label: "Status",
          get: (r: UpgradeJob) => r.status,
          formatValue: (v: string) => ({
            label: upgradeStatusLabel(v as UpgradeJobStatus),
          }),
        },
      },
    },
    platformColumn<UpgradeJob>({
      get: (r) =>
        r.platform.id ? { id: r.platform.id, name: r.platform.name } : null,
    }),
    {
      id: "version",
      accessorKey: "version",
      header: ({ column }) => <SortHeader column={column} label="Version" />,
      cell: ({ row }) => (
        <span className="font-mono text-xs">{row.original.version}</span>
      ),
    },
    {
      id: "devices",
      accessorFn: (r) => r.counts.total,
      header: ({ column }) => (
        <SortHeader column={column} label="Devices done" />
      ),
      cell: ({ row }) => <UpgradeProgress counts={row.original.counts} />,
    },
    {
      id: "start_at",
      accessorFn: (r) => r.start_at ?? "",
      header: "Start at",
      enableSorting: false,
      cell: ({ row }) => <StartAt iso={row.original.start_at} />,
    },
    {
      id: "maintenance",
      accessorFn: (r) => r.maintenance?.name ?? "",
      header: "Maintenance",
      enableSorting: false,
      cell: ({ row }) => {
        const m = row.original.maintenance
        if (!m) return dash
        return m.id ? (
          <Link
            to="/maintenance/$id/edit"
            params={{ id: m.id }}
            className="link"
          >
            {m.name}
          </Link>
        ) : (
          <span className="text-muted-foreground">{m.name}</span>
        )
      },
    },
    {
      id: "created_by",
      accessorFn: (r) => r.created_by_name ?? "",
      header: "Made by",
      enableSorting: false,
      cell: ({ row }) => row.original.created_by_name || dash,
    },
    timeAgoColumn<UpgradeJob>({
      id: "created",
      header: "Created",
      get: (r) => r.created_at,
      align: "right",
    }),
  ]
  if (actions) cols.push(actionsColumn<UpgradeJob>(actions))
  return cols
}

/** The devices of one upgrade and how each went. */
export function buildUpgradeDeviceColumns(
  version: string,
  jobId = "",
  /** Only what there is something to show in. */
  has: { ready?: boolean; partners?: boolean } = {}
): ColumnDef<UpgradeDevice, unknown>[] {
  const ready: ColumnDef<UpgradeDevice, unknown> = {
    id: "ready",
    accessorFn: (r) => upgradeReadyLabel(r),
    header: ({ column }) => <SortHeader column={column} label="Readiness" />,
    cell: ({ row }) => <UpgradeReady device={row.original} jobId={jobId} />,
  }
  const partners: ColumnDef<UpgradeDevice, unknown> = {
    id: "partners",
    accessorFn: (r) => r.partners.map((p) => p.name).join(", "),
    header: "Backed up by",
    enableSorting: false,
    cell: ({ row }) =>
      row.original.partners.length ? (
        <span className="flex min-w-24 flex-wrap gap-x-2">
          {row.original.partners.map((p) => (
            <Link
              key={p.id}
              to="/devices/$id"
              params={{ id: p.id }}
              className="link"
            >
              {p.name}
            </Link>
          ))}
        </span>
      ) : (
        dash
      ),
  }
  return [
    {
      id: "device",
      accessorKey: "device_name",
      header: ({ column }) => <SortHeader column={column} label="Device" />,
      cell: ({ row }) =>
        row.original.device ? (
          <Link
            to="/devices/$id"
            params={{ id: row.original.device }}
            className="link font-medium"
          >
            {row.original.device_name}
          </Link>
        ) : (
          row.original.device_name
        ),
    },
    {
      id: "batch",
      accessorKey: "batch",
      header: ({ column }) => <SortHeader column={column} label="Batch" />,
      cell: ({ row }) =>
        row.original.batch === 0 ? (
          "First"
        ) : (
          <span className="num">{row.original.batch}</span>
        ),
    },
    {
      id: "status",
      accessorKey: "status",
      header: ({ column }) => <SortHeader column={column} label="Result" />,
      cell: ({ row }) => <UpgradeDeviceStatusBadge device={row.original} />,
      meta: {
        facet: {
          kind: "enum",
          label: "Result",
          get: (r: UpgradeDevice) => r.status,
          formatValue: (v: string) => ({
            label: upgradeDeviceStatusLabel(v as UpgradeDeviceStatus),
          }),
        },
      },
    },
    ...(has.ready ? [ready] : []),
    {
      id: "progress",
      accessorFn: (r) => upgradeStepLabel(r.steps),
      header: "Progress",
      enableSorting: false,
      cell: ({ row }) => <UpgradeSteps device={row.original} jobId={jobId} />,
    },
    {
      id: "check",
      accessorFn: (r) => upgradeCheckLabel(r),
      header: ({ column }) => <SortHeader column={column} label="Check" />,
      cell: ({ row }) => <UpgradeCheck device={row.original} />,
    },
    ...(has.partners ? [partners] : []),
    {
      id: "from",
      accessorKey: "from_version",
      header: "From",
      enableSorting: false,
      cell: ({ row }) =>
        row.original.from_version ? (
          <span className="font-mono text-xs">{row.original.from_version}</span>
        ) : (
          dash
        ),
    },
    {
      id: "current",
      accessorKey: "current_version",
      header: "Reports now",
      enableSorting: false,
      cell: ({ row }) => {
        const now = row.original.current_version
        if (!now) return dash
        return now === version ? (
          <Badge variant="success" className="font-mono">
            {now}
          </Badge>
        ) : (
          <span className="font-mono text-xs">{now}</span>
        )
      },
    },
    {
      id: "detail",
      accessorKey: "detail",
      header: "Detail",
      enableSorting: false,
      cell: ({ row }) => (
        <span className="line-clamp-3 min-w-48 text-xs whitespace-normal text-muted-foreground">
          {row.original.detail ||
            (row.original.status === "pending" && row.original.copy_detail) ||
            "-"}
          {row.original.went_back_to &&
            ` Sent back to ${row.original.went_back_to}.`}
        </span>
      ),
    },
    timeAgoColumn<UpgradeDevice>({
      id: "started",
      header: "Started",
      get: (r) => r.started_at,
    }),
    timeAgoColumn<UpgradeDevice>({
      id: "finished",
      header: "Finished",
      get: (r) => r.finished_at,
    }),
  ]
}

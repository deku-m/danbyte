import type { ColumnDef } from "@tanstack/react-table"
import { Link } from "@tanstack/react-router"

import { formatBytes } from "@/lib/api"
import type { SoftwareImage } from "@/lib/api"
import { SortHeader, selectionColumn } from "@/components/data-table"
import { dash } from "@/components/cells/dash"
import { platformColumn } from "@/components/cells/platform-cell"
import {
  SoftwareImageStatusBadge,
  softwareImageStatusLabel,
} from "@/components/cells/software-image-status"
import { TagList } from "@/components/cells/tag-list"
import { timeAgoColumn } from "@/components/cells/time-ago"
import { actionsColumn } from "@/components/columns/actions-column"
import type { ActionsColumnOpts } from "@/components/columns/actions-column"

// The one source of truth for "a table of software images" (#395): the
// Software images page and a platform's Software tab build here.

export type SoftwareImageColumnId =
  | "version"
  | "platform"
  | "status"
  | "file_name"
  | "size"
  | "device_types"
  | "devices"
  | "virtual_machines"
  | "description"
  | "tags"
  | "updated"

const CANONICAL_ORDER: SoftwareImageColumnId[] = [
  "version",
  "platform",
  "status",
  "file_name",
  "size",
  "device_types",
  "devices",
  "virtual_machines",
  "description",
  "tags",
  "updated",
]

export interface SoftwareImageColumnOpts {
  omit?: SoftwareImageColumnId[]
  /** Leading checkbox column for bulk selection. */
  selection?: boolean
  /** Trailing RowActions column. */
  actions?: ActionsColumnOpts<SoftwareImage>
}

/** How many run an image's version, linking to the list filtered to them. */
export function RunningCount({
  image,
  kind,
}: {
  image: SoftwareImage
  kind: "devices" | "virtual-machines"
}) {
  const n = kind === "devices" ? image.device_count : image.vm_count
  if (!n) return <span className="num text-xs text-muted-foreground">0</span>
  return (
    <Link
      to={`/${kind}`}
      search={
        {
          platform: image.platform.id,
          software_version: image.version,
          ...(kind === "devices" && image.device_types.length
            ? { type: image.device_types.map((t) => t.id).join(",") }
            : {}),
        } as never
      }
      className="num link text-xs"
    >
      {n}
    </Link>
  )
}

export function buildSoftwareImageColumns(
  opts: SoftwareImageColumnOpts = {}
): ColumnDef<SoftwareImage, unknown>[] {
  const omit = new Set(opts.omit ?? [])
  const byId: Record<
    SoftwareImageColumnId,
    () => ColumnDef<SoftwareImage, unknown>
  > = {
    version: () => ({
      id: "version",
      accessorKey: "version",
      header: ({ column }) => <SortHeader column={column} label="Version" />,
      cell: ({ row }) => (
        <Link
          to="/software-images/$id"
          params={{ id: row.original.id }}
          className="link font-mono text-xs font-medium"
        >
          {row.original.version}
        </Link>
      ),
    }),
    platform: () => platformColumn<SoftwareImage>({ get: (r) => r.platform }),
    status: () => ({
      id: "status",
      accessorKey: "status",
      header: ({ column }) => <SortHeader column={column} label="Status" />,
      cell: ({ row }) => (
        <SoftwareImageStatusBadge status={row.original.status} />
      ),
      meta: {
        facet: {
          kind: "enum",
          label: "Status",
          get: (r: SoftwareImage) => r.status,
          formatValue: (v: string) => ({ label: softwareImageStatusLabel(v) }),
        },
      },
    }),
    file_name: () => ({
      id: "file_name",
      accessorKey: "file_name",
      header: ({ column }) => <SortHeader column={column} label="File" />,
      cell: ({ row }) =>
        row.original.file_name ? (
          <span className="font-mono text-xs">{row.original.file_name}</span>
        ) : (
          dash
        ),
    }),
    size: () => ({
      id: "size",
      accessorFn: (r) => r.size_bytes ?? 0,
      header: ({ column }) => <SortHeader column={column} label="Size" />,
      cell: ({ row }) => (
        <span className="num text-xs whitespace-nowrap">
          {formatBytes(row.original.size_bytes) || dash}
        </span>
      ),
    }),
    device_types: () => ({
      id: "device_types",
      accessorFn: (r) => r.device_types.map((t) => t.name).join(", "),
      header: "Device types",
      enableSorting: false,
      cell: ({ row }) => {
        const types = row.original.device_types
        if (!types.length)
          return <span className="text-xs text-muted-foreground">All</span>
        return (
          <span className="line-clamp-1 text-xs">
            {types.map((t, i) => (
              <span key={t.id}>
                {i > 0 && ", "}
                <Link
                  to="/device-types/$id"
                  params={{ id: t.id }}
                  className="link"
                >
                  {t.name}
                </Link>
              </span>
            ))}
          </span>
        )
      },
    }),
    devices: () => ({
      id: "devices",
      accessorKey: "device_count",
      header: ({ column }) => <SortHeader column={column} label="Devices" />,
      cell: ({ row }) => <RunningCount image={row.original} kind="devices" />,
      meta: {
        facet: {
          kind: "enum",
          label: "Running",
          get: (r: SoftwareImage) =>
            r.device_count + r.vm_count > 0 ? "yes" : "no",
          formatValue: (v: string) => ({
            label: v === "yes" ? "In use" : "Not in use",
          }),
        },
      },
    }),
    virtual_machines: () => ({
      id: "virtual_machines",
      accessorKey: "vm_count",
      header: ({ column }) => <SortHeader column={column} label="VMs" />,
      cell: ({ row }) => (
        <RunningCount image={row.original} kind="virtual-machines" />
      ),
    }),
    description: () => ({
      id: "description",
      accessorKey: "description",
      header: "Description",
      enableSorting: false,
      cell: ({ row }) => (
        <span className="line-clamp-1 block text-muted-foreground">
          {row.original.description || "-"}
        </span>
      ),
    }),
    tags: () => ({
      id: "tags",
      accessorFn: (r) => r.tags.map((t) => t.name).join(", "),
      header: "Tags",
      enableSorting: false,
      cell: ({ row }) => <TagList tags={row.original.tags} />,
    }),
    updated: () =>
      timeAgoColumn<SoftwareImage>({
        id: "updated",
        header: "Updated",
        get: (r) => r.updated_at,
        align: "right",
      }),
  }

  const cols: ColumnDef<SoftwareImage, unknown>[] = []
  if (opts.selection) cols.push(selectionColumn<SoftwareImage>())
  for (const id of CANONICAL_ORDER) if (!omit.has(id)) cols.push(byId[id]())
  if (opts.actions) cols.push(actionsColumn<SoftwareImage>(opts.actions))
  return cols
}

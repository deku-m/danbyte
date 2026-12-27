import type { ColumnDef } from "@tanstack/react-table"
import { Link } from "@tanstack/react-router"

import type { SoftwareTarget } from "@/lib/api"
import { SortHeader } from "@/components/data-table"
import { ColorBadge } from "@/components/cells/color-badge"
import { siteColumn } from "@/components/cells/site-cell"
import { actionsColumn } from "@/components/columns/actions-column"
import type { ActionsColumnOpts } from "@/components/columns/actions-column"

// The one source of truth for "a table of software targets" (#395): the
// version some devices of a platform should run.

const any = <span className="text-xs text-muted-foreground">Any</span>

export function buildSoftwareTargetColumns(
  opts: { actions?: ActionsColumnOpts<SoftwareTarget> } = {}
): ColumnDef<SoftwareTarget, unknown>[] {
  const site = siteColumn<SoftwareTarget>({ get: (r) => r.site })
  const cols: ColumnDef<SoftwareTarget, unknown>[] = [
    {
      id: "version",
      accessorKey: "version",
      header: ({ column }) => <SortHeader column={column} label="Version" />,
      cell: ({ row }) => (
        <span className="font-mono text-xs font-medium">
          {row.original.version}
        </span>
      ),
    },
    {
      ...site,
      cell: (ctx) =>
        ctx.row.original.site && typeof site.cell === "function"
          ? site.cell(ctx)
          : any,
    },
    {
      id: "role",
      accessorFn: (r) => r.role?.name ?? "",
      header: ({ column }) => <SortHeader column={column} label="Role" />,
      cell: ({ row }) => {
        const role = row.original.role
        return role ? <ColorBadge name={role.name} color={role.color} /> : any
      },
    },
    {
      id: "device_type",
      accessorFn: (r) => r.device_type?.name ?? "",
      header: ({ column }) => (
        <SortHeader column={column} label="Device type" />
      ),
      cell: ({ row }) => {
        const t = row.original.device_type
        return t ? (
          <Link to="/device-types/$id" params={{ id: t.id }} className="link">
            {t.name}
          </Link>
        ) : (
          any
        )
      },
    },
    {
      id: "description",
      accessorKey: "description",
      header: "Description",
      enableSorting: false,
      cell: ({ row }) => (
        <span className="line-clamp-1 block text-muted-foreground">
          {row.original.description || "-"}
        </span>
      ),
    },
  ]
  if (opts.actions) cols.push(actionsColumn<SoftwareTarget>(opts.actions))
  return cols
}

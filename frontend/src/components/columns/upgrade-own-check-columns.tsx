import type { ColumnDef } from "@tanstack/react-table"

import type { UpgradeOwnCheck } from "@/lib/api"
import { SortHeader } from "@/components/data-table"
import { actionsColumn } from "@/components/columns/actions-column"
import type { ActionsColumnOpts } from "@/components/columns/actions-column"
import { Badge } from "@/components/ui/badge"

/** What the answer of a check must be, in words. */
export const ownCheckRule = (c: Pick<UpgradeOwnCheck, "expect" | "text">) =>
  c.expect === "lines"
    ? "At least as many lines as before"
    : `${c.expect === "contains" ? "Contains" : "Doesn't contain"} ${c.text}`

// The one source of truth for "a table of own upgrade checks" (#395).
export function buildUpgradeOwnCheckColumns(
  opts: { actions?: ActionsColumnOpts<UpgradeOwnCheck> } = {}
): ColumnDef<UpgradeOwnCheck, unknown>[] {
  const cols: ColumnDef<UpgradeOwnCheck, unknown>[] = [
    {
      id: "name",
      accessorKey: "name",
      header: ({ column }) => <SortHeader column={column} label="Name" />,
      cell: ({ row }) => (
        <span className="flex items-center gap-2 font-medium">
          {row.original.name}
          {!row.original.enabled && <Badge variant="secondary">Off</Badge>}
        </span>
      ),
    },
    {
      id: "command",
      accessorKey: "command",
      header: "Command",
      enableSorting: false,
      cell: ({ row }) => (
        <span className="font-mono text-xs">{row.original.command}</span>
      ),
    },
    {
      id: "expect",
      accessorFn: ownCheckRule,
      header: "The answer",
      enableSorting: false,
      cell: ({ row }) => (
        <span className="line-clamp-1 text-muted-foreground">
          {ownCheckRule(row.original)}
        </span>
      ),
    },
  ]
  if (opts.actions) cols.push(actionsColumn<UpgradeOwnCheck>(opts.actions))
  return cols
}

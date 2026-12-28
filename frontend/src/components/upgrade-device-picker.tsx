import { useMemo } from "react"
import { useQuery } from "@tanstack/react-query"
import type { ColumnDef } from "@tanstack/react-table"

import { api } from "@/lib/api"
import type { UpgradeCandidate } from "@/lib/api"
import { dash } from "@/components/cells/dash"
import { DataTable, SortHeader } from "@/components/data-table"
import { EmptyState } from "@/components/empty-state"
import { Loading } from "@/components/loading"
import { QueryError } from "@/components/query-error"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"

const text = (
  id: keyof UpgradeCandidate,
  label: string,
  mono = false
): ColumnDef<UpgradeCandidate, unknown> => ({
  id,
  accessorKey: id,
  header: ({ column }) => <SortHeader column={column} label={label} />,
  cell: ({ row }) => {
    const v = row.original[id] as string | null
    if (!v) return dash
    return mono ? <span className="font-mono text-xs">{v}</span> : v
  },
})

/** The devices of a platform to bring to a version, with why one can't. */
export function UpgradeDevicePicker({
  platformId,
  version,
  jobId,
  value,
  onChange,
  error,
}: {
  platformId: string
  version: string
  /** The upgrade being changed: its own devices are free to pick. */
  jobId?: string
  value: ReadonlySet<string>
  onChange: (v: Set<string>) => void
  error?: string
}) {
  const q = useQuery({
    queryKey: ["upgrade-candidates", platformId, version, jobId ?? ""],
    queryFn: () =>
      api<UpgradeCandidate[]>(
        `/api/upgrades/candidates/?${new URLSearchParams({
          platform: platformId,
          version,
          ...(jobId ? { job: jobId } : {}),
        }).toString()}`
      ),
  })
  const rows = useMemo(() => q.data ?? [], [q.data])
  const suggested = rows.filter((r) => r.suggested)
  const free = rows.filter((r) => !r.why_not)

  const columns = useMemo<ColumnDef<UpgradeCandidate, unknown>[]>(
    () => [
      {
        id: "pick",
        header: "",
        enableSorting: false,
        enableHiding: false,
        cell: ({ row }) => {
          const r = row.original
          return (
            <Checkbox
              aria-label={`Upgrade ${r.name}`}
              checked={value.has(r.id)}
              disabled={!!r.why_not && !value.has(r.id)}
              onCheckedChange={(on) => {
                const next = new Set(value)
                if (on) next.add(r.id)
                else next.delete(r.id)
                onChange(next)
              }}
            />
          )
        },
      },
      text("name", "Device"),
      text("software_version", "Runs", true),
      text("software_target", "Should run", true),
      text("site", "Site"),
      text("role", "Role"),
      text("device_type", "Type"),
      ...(rows.some((r) => r.partners.length)
        ? [
            {
              id: "partners",
              accessorFn: (r: UpgradeCandidate) => r.partners.join(", "),
              header: "Backed up by",
              enableSorting: false,
              cell: ({ row }: { row: { original: UpgradeCandidate } }) =>
                row.original.partners.join(", ") || dash,
            },
          ]
        : []),
      {
        id: "why_not",
        accessorKey: "why_not",
        header: "Why not",
        enableSorting: false,
        cell: ({ row }) => (
          <span className="block min-w-40 text-xs whitespace-normal text-muted-foreground">
            {row.original.why_not}
          </span>
        ),
      },
    ],
    [value, onChange, rows]
  )

  if (q.isLoading) return <Loading />
  if (q.isError) return <QueryError error={q.error} />
  if (!rows.length)
    return (
      <EmptyState title="No devices">
        There is no device on this platform that you may change.
      </EmptyState>
    )
  return (
    <div className="grid min-w-0 gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="num mr-auto text-sm">{value.size} selected</span>
        {suggested.length > 0 && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => onChange(new Set(suggested.map((r) => r.id)))}
          >
            Select the {suggested.length} that should run it
          </Button>
        )}
        {/* With targets, all would take in devices that should run another one. */}
        {suggested.length === 0 && free.length > 0 && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => onChange(new Set(free.map((r) => r.id)))}
          >
            Select all {free.length}
          </Button>
        )}
        {value.size > 0 && (
          <Button
            type="button"
            size="sm"
            variant="ghost"
            onClick={() => onChange(new Set())}
          >
            Clear
          </Button>
        )}
      </div>
      {error && (
        <p
          role="alert"
          className="text-xs whitespace-pre-line text-destructive"
        >
          {error}
        </p>
      )}
      <DataTable
        data={rows}
        columns={columns}
        tableId="upgrade-candidates"
        flexColumn="why_not"
        embedded
        searchable
        searchPlaceholder="Filter by device, site, role…"
      />
    </div>
  )
}

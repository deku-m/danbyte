import { createFileRoute, Link } from "@tanstack/react-router"
import { useQuery } from "@tanstack/react-query"
import { useMemo, useState } from "react"

import type { UpgradeJob } from "@/lib/api"
import { apiAll } from "@/lib/api-all"
import { useUrlSearch } from "@/lib/url-filters"
import { useMe } from "@/lib/use-me"
import { isUpgradeActive } from "@/components/cells/upgrade-status"
import { buildUpgradeColumns } from "@/components/columns/upgrade-columns"
import { DataTable } from "@/components/data-table"
import { ListPageShell } from "@/components/list-page-shell"
import { useUrlTableFilters } from "@/components/table-filters"
import { Button } from "@/components/ui/button"
import { UpgradeDeleteDialog } from "@/components/upgrade-delete-dialog"

export const Route = createFileRoute("/upgrades/")({
  component: UpgradesPage,
})

/** Software upgrades: devices brought to a version in batches (#395). */
function UpgradesPage() {
  const { canDo } = useMe()
  const canEdit = canDo("upgradejob", "change")
  const canDelete = canDo("upgradejob", "delete")
  const [q, setQ] = useUrlSearch()
  const [deleting, setDeleting] = useState<UpgradeJob | null>(null)
  const query = useQuery({
    queryKey: ["upgrades", q],
    queryFn: () =>
      apiAll<UpgradeJob>(
        `/api/upgrades/?${new URLSearchParams({ search: q }).toString()}`
      ),
    refetchInterval: (s) =>
      s.state.data?.results.some(isUpgradeActive) ? 10_000 : false,
  })
  const rows = query.data?.results ?? []
  const columns = useMemo(
    () =>
      buildUpgradeColumns({
        editTo: "/upgrades/$id/edit",
        editParams: (j) => ({ id: j.id }),
        canEdit: (j) =>
          (j.permissions?.change ?? canEdit) &&
          (j.status === "waiting" || j.status === "ready"),
        onDelete: setDeleting,
        canDelete: (j) =>
          (j.permissions?.delete ?? canDelete) && !isUpgradeActive(j),
      }),
    [canEdit, canDelete]
  )
  const {
    rail,
    filteredRows,
    snapshot,
    restore,
    activeCount,
    columns: wired,
  } = useUrlTableFilters(columns, rows)

  return (
    <ListPageShell
      title="Software upgrades"
      count={query.data ? filteredRows.length : undefined}
      rail={rail}
      savedViews={{
        objectType: "upgradejob",
        filters: { snapshot, restore, activeCount },
      }}
      search={{
        value: q,
        onChange: setQ,
        placeholder: "Filter by name, version, platform…",
      }}
      add={
        canDo("upgradejob", "add") && (
          <Button size="sm" asChild>
            <Link to="/upgrades/new">Plan upgrade</Link>
          </Button>
        )
      }
      query={query}
      page={query.data}
    >
      <DataTable
        data={filteredRows}
        columns={wired}
        flexColumn="name"
        tableId="upgrades"
      />
      <UpgradeDeleteDialog
        job={deleting}
        onOpenChange={(o) => !o && setDeleting(null)}
      />
    </ListPageShell>
  )
}

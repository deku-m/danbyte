import { createFileRoute, Link } from "@tanstack/react-router"
import { useQuery } from "@tanstack/react-query"
import { useMemo, useState } from "react"

import type { SoftwareImage } from "@/lib/api"
import { apiAll } from "@/lib/api-all"
import { useUrlSearch } from "@/lib/url-filters"
import { useMe } from "@/lib/use-me"
import { buildSoftwareImageColumns } from "@/components/columns/software-image-columns"
import { DataTable } from "@/components/data-table"
import { ListPageShell } from "@/components/list-page-shell"
import { SafeBulkEditBar } from "@/components/safe-bulk-edit-bar"
import { SoftwareFilesSummary } from "@/components/software-files-summary"
import { SoftwareImageDeleteDialog } from "@/components/software-image-delete-dialog"
import { TableActions } from "@/components/table-actions"
import { useUrlTableFilters } from "@/components/table-filters"
import { Button } from "@/components/ui/button"

export const Route = createFileRoute("/software-images/")({
  component: SoftwareImagesPage,
})

/** The software versions in use and the files they come from (#395). */
function SoftwareImagesPage() {
  const { canDo } = useMe()
  const canEdit = canDo("softwareimage", "change")
  const canDelete = canDo("softwareimage", "delete")
  const selectable = canEdit || canDelete
  const [q, setQ] = useUrlSearch()
  const [deleting, setDeleting] = useState<SoftwareImage | null>(null)
  const [selected, setSelected] = useState<SoftwareImage[]>([])

  const query = useQuery({
    queryKey: ["software-images", q],
    queryFn: () =>
      apiAll<SoftwareImage>(
        `/api/software-images/?${new URLSearchParams({ search: q }).toString()}`
      ),
  })
  const rows = query.data?.results ?? []

  const columns = useMemo(
    () =>
      buildSoftwareImageColumns({
        selection: selectable,
        actions: {
          editTo: "/software-images/$id/edit",
          editParams: (i) => ({ id: i.id }),
          canEdit: (i) => i.permissions?.change ?? canEdit,
          onDelete: setDeleting,
          canDelete: (i) => i.permissions?.delete ?? canDelete,
        },
      }),
    [selectable, canEdit, canDelete]
  )
  const {
    rail,
    filteredRows,
    snapshot,
    restore,
    activeCount,
    columns: wiredColumns,
  } = useUrlTableFilters(columns, rows)

  return (
    <ListPageShell
      title="Software images"
      count={query.data ? filteredRows.length : undefined}
      rail={rail}
      savedViews={{
        objectType: "softwareimage",
        filters: { snapshot, restore, activeCount },
      }}
      search={{
        value: q,
        onChange: setQ,
        placeholder: "Filter by version, file, platform…",
      }}
      add={
        canDo("softwareimage", "add") && (
          <Button size="sm" asChild>
            <Link to="/software-images/new">Add image</Link>
          </Button>
        )
      }
      actions={<TableActions ioType="softwareimage" />}
      query={query}
      page={query.data}
      summary={<SoftwareFilesSummary />}
    >
      <DataTable
        data={filteredRows}
        columns={wiredColumns}
        flexColumn="description"
        tableId="software-images"
        onSelectedRowsChange={selectable ? setSelected : undefined}
        selectedRows={selectable ? selected : undefined}
      />
      <SafeBulkEditBar
        selected={selected}
        endpoint="/api/software-images/"
        noun={["image", "images"]}
        invalidate={[["software-images"]]}
        onCleared={() => setSelected([])}
        canEdit={canEdit}
        canDelete={canDelete}
        ioType="softwareimage"
      />
      <SoftwareImageDeleteDialog
        image={deleting}
        onOpenChange={(o) => !o && setDeleting(null)}
      />
    </ListPageShell>
  )
}

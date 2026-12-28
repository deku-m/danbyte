import { useMemo, useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import type { ColumnDef } from "@tanstack/react-table"
import { toast } from "sonner"

import { api, formatBytes } from "@/lib/api"
import type { SoftwareFile, SoftwareFiles } from "@/lib/api"
import { apiErrorToast } from "@/lib/api-toast"
import { DataTable, SortHeader } from "@/components/data-table"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

const files = (n: number) => (n === 1 ? "1 file" : `${n} files`)
const total = (rows: SoftwareFile[]) => rows.reduce((n, f) => n + f.bytes, 0)

const COLUMNS: ColumnDef<SoftwareFile, unknown>[] = [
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
    id: "needed",
    accessorKey: "needed",
    header: "Needed",
    enableSorting: false,
    cell: ({ row }) =>
      row.original.needed ? (
        <span className="text-xs whitespace-normal text-muted-foreground">
          {row.original.needed}
        </span>
      ) : (
        <Badge variant="warning">Not needed</Badge>
      ),
  },
  {
    id: "platform",
    accessorKey: "platform",
    header: ({ column }) => <SortHeader column={column} label="Platform" />,
  },
  {
    id: "file_name",
    accessorKey: "file_name",
    header: ({ column }) => <SortHeader column={column} label="File" />,
    cell: ({ row }) => (
      <span className="font-mono text-xs break-all">
        {row.original.file_name || "-"}
      </span>
    ),
  },
  {
    id: "size",
    accessorKey: "bytes",
    header: ({ column }) => <SortHeader column={column} label="Size" />,
    cell: ({ row }) => (
      <span className="num text-xs whitespace-nowrap">
        {formatBytes(row.original.bytes)}
      </span>
    ),
  },
]

/** What the attached files take on the disk, and a way to remove old ones. */
export function SoftwareFilesSummary() {
  const [open, setOpen] = useState(false)
  const q = useQuery({
    queryKey: ["software-images", "files"],
    queryFn: () => api<SoftwareFiles>("/api/software-images/files/"),
  })
  const data = q.data
  // Only an aid: without it, the list below is still right.
  if (!data?.count) return null
  const old = data.files.filter((f) => f.removable && !f.needed)
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 text-sm">
      <p className="text-muted-foreground">
        {files(data.count)} attached, {formatBytes(data.bytes)}.
        {data.free_bytes !== null &&
          ` ${formatBytes(data.free_bytes)} is free on the server.`}
        {old.length > 0 &&
          ` Nothing needs ${files(old.length)} of ${formatBytes(total(old))} any more.`}
      </p>
      {data.files.some((f) => f.removable) && (
        <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
          Clean up files…
        </Button>
      )}
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent size="3xl">
          <DialogHeader>
            <DialogTitle>Clean up attached files</DialogTitle>
            <DialogDescription>
              Only the files are removed. The images stay, with their checksum,
              and you can attach a file again.
            </DialogDescription>
          </DialogHeader>
          {open && (
            <CleanUp
              rows={data.files.filter((f) => f.removable)}
              onDone={() => setOpen(false)}
            />
          )}
        </DialogContent>
      </Dialog>
    </div>
  )
}

function CleanUp({
  rows,
  onDone,
}: {
  rows: SoftwareFile[]
  onDone: () => void
}) {
  const qc = useQueryClient()
  const sorted = useMemo(
    () => [...rows].sort((a, b) => +!!a.needed - +!!b.needed),
    [rows]
  )
  const [ticked, setTicked] = useState(
    () => new Set(rows.filter((f) => !f.needed).map((f) => f.id))
  )
  const selected = sorted.filter((f) => ticked.has(f.id))
  // Its own boxes: those of the table can't begin ticked.
  const columns = useMemo<ColumnDef<SoftwareFile, unknown>[]>(
    () => [
      {
        id: "remove",
        header: () => <span className="sr-only">Remove</span>,
        enableSorting: false,
        enableHiding: false,
        cell: ({ row: { original: f } }) => (
          <Checkbox
            aria-label={`Remove ${f.file_name || f.version}`}
            checked={ticked.has(f.id)}
            onCheckedChange={(on) =>
              setTicked((old) => {
                const now = new Set(old)
                if (on) now.add(f.id)
                else now.delete(f.id)
                return now
              })
            }
          />
        ),
      },
      ...COLUMNS,
    ],
    [ticked]
  )
  const remove = useMutation({
    mutationFn: () =>
      api<{
        removed: number
        bytes: number
        kept: { name: string; why: string }[]
      }>("/api/software-images/remove-files/", {
        method: "POST",
        body: JSON.stringify({ ids: selected.map((f) => f.id) }),
      }),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["software-images"] })
      qc.invalidateQueries({ queryKey: ["software-image"] })
      if (r.removed)
        toast.success(`Removed ${files(r.removed)}, ${formatBytes(r.bytes)}`)
      for (const k of r.kept) toast.error(`Kept ${k.name}: ${k.why}`)
      onDone()
    },
    onError: (e) => apiErrorToast(e),
  })
  return (
    <>
      <div className="max-h-[55vh] min-w-0 overflow-y-auto">
        <DataTable
          data={sorted}
          columns={columns}
          tableId="software-files"
          flexColumn="needed"
          embedded
        />
      </div>
      <DialogFooter>
        <Button variant="outline" size="sm" onClick={onDone}>
          Cancel
        </Button>
        <Button
          writes="POST /api/software-images/remove-files/"
          variant="destructive"
          size="sm"
          disabled={!selected.length || remove.isPending}
          onClick={() => remove.mutate()}
        >
          {remove.isPending
            ? "Removing…"
            : selected.length
              ? `Remove ${files(selected.length)}, ${formatBytes(total(selected))}`
              : "Remove files"}
        </Button>
      </DialogFooter>
    </>
  )
}

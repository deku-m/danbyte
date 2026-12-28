import { useMemo, useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { Link } from "@tanstack/react-router"
import { toast } from "sonner"

import { api } from "@/lib/api"
import type { Platform, SoftwareImage, SoftwareTarget } from "@/lib/api"
import { apiAll } from "@/lib/api-all"
import { apiErrorToast } from "@/lib/api-toast"
import { useMe } from "@/lib/use-me"
import { buildSoftwareImageColumns } from "@/components/columns/software-image-columns"
import { buildSoftwareTargetColumns } from "@/components/columns/software-target-columns"
import { ConfirmDialog } from "@/components/confirm-dialog"
import { DataTable } from "@/components/data-table"
import { EmptyState } from "@/components/empty-state"
import { Loading } from "@/components/loading"
import { QueryError } from "@/components/query-error"
import { SoftwareImageDeleteDialog } from "@/components/software-image-delete-dialog"
import {
  SoftwareTargetDialog,
  invalidateSoftwareTargets,
} from "@/components/software-target-dialog"
import { Button } from "@/components/ui/button"
import { UpgradeOwnChecks } from "@/components/upgrade-own-checks"
import { PlanUpgradeButton } from "@/components/plan-upgrade-button"

/** A platform's Software tab (#395): what its devices should run, and the
 * images there are of it. */
export function PlatformSoftwareTab({ platform }: { platform: Platform }) {
  const { canDo } = useMe()
  return (
    <div className="space-y-8">
      {canDo("softwaretarget", "view") && <Targets platform={platform} />}
      {canDo("softwareimage", "view") && <Images platform={platform} />}
      <UpgradeOwnChecks platform={platform} />
    </div>
  )
}

function Head({
  title,
  children,
}: {
  title: string
  children?: React.ReactNode
}) {
  return (
    <div className="flex min-h-8 items-center justify-between gap-2">
      <h2 className="text-sm font-medium">{title}</h2>
      {children}
    </div>
  )
}

function Targets({ platform }: { platform: Platform }) {
  const { canDo } = useMe()
  const qc = useQueryClient()
  const [editing, setEditing] = useState<SoftwareTarget | null>(null)
  const [open, setOpen] = useState(false)
  const [deleting, setDeleting] = useState<SoftwareTarget | null>(null)
  const canEdit = canDo("softwaretarget", "change")
  const canDelete = canDo("softwaretarget", "delete")

  const q = useQuery({
    queryKey: ["software-targets", platform.id],
    queryFn: () =>
      apiAll<SoftwareTarget>(`/api/software-targets/?platform=${platform.id}`),
  })
  const remove = useMutation({
    mutationFn: () =>
      api<void>(`/api/software-targets/${deleting!.id}/`, { method: "DELETE" }),
    onSuccess: () => {
      toast.success("Deleted target")
      invalidateSoftwareTargets(qc)
      setDeleting(null)
    },
    onError: (err) => apiErrorToast(err),
  })
  const columns = useMemo(
    () =>
      buildSoftwareTargetColumns({
        actions: {
          onEdit: (t) => {
            setEditing(t)
            setOpen(true)
          },
          canEdit: (t) => t.permissions?.change ?? canEdit,
          onDelete: setDeleting,
          canDelete: (t) => t.permissions?.delete ?? canDelete,
        },
      }),
    [canEdit, canDelete]
  )
  const rows = q.data?.results ?? []

  return (
    <section className="space-y-2">
      <Head title="Targets">
        {canDo("softwaretarget", "add") && (
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              setEditing(null)
              setOpen(true)
            }}
          >
            Add target
          </Button>
        )}
      </Head>
      <p className="text-sm text-muted-foreground">
        {platform.target_version ? (
          <>
            Everything on this platform should run{" "}
            <span className="font-mono text-foreground">
              {platform.target_version}
            </span>
            {rows.length > 0 && ", except:"}
          </>
        ) : rows.length > 0 ? (
          "The platform has no target version of its own. Only these have one:"
        ) : (
          "The platform has no target version. Set one with Edit, or add one for a site, a role or a device type."
        )}
      </p>
      {q.isLoading ? (
        <Loading />
      ) : q.isError ? (
        <QueryError error={q.error} />
      ) : rows.length > 0 ? (
        <DataTable
          data={rows}
          columns={columns}
          tableId="platform-software-targets"
          flexColumn="description"
          embedded
        />
      ) : null}
      {rows.length > 1 && (
        <p className="text-xs text-muted-foreground">
          When several fit a device, one for its site counts first, then one for
          its role, then one for its device type.
        </p>
      )}
      <SoftwareTargetDialog
        platform={platform}
        target={editing}
        open={open}
        onOpenChange={setOpen}
      />
      <ConfirmDialog
        open={!!deleting}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={`Delete the target ${deleting?.version ?? ""}?`}
        description="What it was for follows the next target that fits, or the platform's."
        pending={remove.isPending}
        writes="DELETE /api/software-targets/"
        onConfirm={() => remove.mutate()}
      />
    </section>
  )
}

function Images({ platform }: { platform: Platform }) {
  const { canDo } = useMe()
  const [deleting, setDeleting] = useState<SoftwareImage | null>(null)
  const canEdit = canDo("softwareimage", "change")
  const canDelete = canDo("softwareimage", "delete")
  const q = useQuery({
    queryKey: ["software-images", "platform", platform.id],
    queryFn: () =>
      apiAll<SoftwareImage>(`/api/software-images/?platform=${platform.id}`),
  })
  const columns = useMemo(
    () =>
      buildSoftwareImageColumns({
        omit: ["platform", "tags", "updated"],
        actions: {
          editTo: "/software-images/$id/edit",
          editParams: (i) => ({ id: i.id }),
          canEdit: (i) => i.permissions?.change ?? canEdit,
          onDelete: setDeleting,
          canDelete: (i) => i.permissions?.delete ?? canDelete,
        },
      }),
    [canEdit, canDelete]
  )
  const rows = q.data?.results ?? []
  return (
    <section className="space-y-2">
      <Head title="Images">
        <span className="flex flex-wrap items-center gap-2">
          <PlanUpgradeButton platformId={platform.id} />
          {canDo("softwareimage", "add") && (
            <Button size="sm" variant="outline" asChild>
              <Link
                to="/software-images/new"
                search={{ platform: platform.id }}
              >
                Add image
              </Link>
            </Button>
          )}
        </span>
      </Head>
      {q.isLoading ? (
        <Loading />
      ) : q.isError ? (
        <QueryError error={q.error} />
      ) : rows.length ? (
        <DataTable
          data={rows}
          columns={columns}
          tableId="platform-software-images"
          flexColumn="description"
          embedded
        />
      ) : (
        <EmptyState title="No software images">
          Add the versions you use, with their file, checksum and status.
        </EmptyState>
      )}
      <SoftwareImageDeleteDialog
        image={deleting}
        onOpenChange={(o) => !o && setDeleting(null)}
      />
    </section>
  )
}

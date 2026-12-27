import { useMutation, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"

import { api } from "@/lib/api"
import type { UpgradeJob } from "@/lib/api"
import { apiErrorToast } from "@/lib/api-toast"
import { ConfirmDialog } from "@/components/confirm-dialog"

export function UpgradeDeleteDialog({
  job,
  onOpenChange,
  onDeleted,
}: {
  job: UpgradeJob | null
  onOpenChange: (open: boolean) => void
  onDeleted?: () => void
}) {
  const qc = useQueryClient()
  const m = useMutation({
    mutationFn: () =>
      api<void>(`/api/upgrades/${job!.id}/`, { method: "DELETE" }),
    onSuccess: () => {
      toast.success(`Deleted ${job!.name}`)
      qc.invalidateQueries({ queryKey: ["upgrades"] })
      onOpenChange(false)
      onDeleted?.()
    },
    onError: (err) => apiErrorToast(err),
  })
  return (
    <ConfirmDialog
      open={!!job}
      onOpenChange={onOpenChange}
      title={`Delete ${job?.name ?? ""}?`}
      description="This removes the upgrade and its results per device. Nothing changes on the devices."
      pending={m.isPending}
      writes="DELETE /api/upgrades/{}/"
      onConfirm={() => m.mutate()}
    />
  )
}

import { useMutation, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"

import { api } from "@/lib/api"
import type { SoftwareImage } from "@/lib/api"
import { apiErrorToast } from "@/lib/api-toast"
import { ConfirmDialog } from "@/components/confirm-dialog"

/** Delete a software image from the list; the file itself is not Danbyte's. */
export function SoftwareImageDeleteDialog({
  image,
  onOpenChange,
  onDeleted,
}: {
  image: SoftwareImage | null
  onOpenChange: (open: boolean) => void
  onDeleted?: () => void
}) {
  const qc = useQueryClient()
  const m = useMutation({
    mutationFn: () =>
      api<void>(`/api/software-images/${image!.id}/`, { method: "DELETE" }),
    onSuccess: () => {
      toast.success(`Deleted ${image!.version}`)
      qc.invalidateQueries({ queryKey: ["software-images"] })
      onOpenChange(false)
      onDeleted?.()
    },
    onError: (err) => apiErrorToast(err),
  })
  return (
    <ConfirmDialog
      open={!!image}
      onOpenChange={onOpenChange}
      title={`Delete ${image?.version ?? ""}?`}
      description="This removes it from Danbyte. The file in your own store stays."
      pending={m.isPending}
      writes="DELETE /api/software-images/"
      onConfirm={() => m.mutate()}
    />
  )
}

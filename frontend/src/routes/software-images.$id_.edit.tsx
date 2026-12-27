import { createFileRoute, useNavigate } from "@tanstack/react-router"
import { useQuery } from "@tanstack/react-query"

import { api } from "@/lib/api"
import type { SoftwareImage } from "@/lib/api"
import { EditPageShell } from "@/components/edit-page-shell"
import { Loading } from "@/components/loading"
import { QueryError } from "@/components/query-error"
import { SoftwareImageForm } from "@/components/software-image-form"

export const Route = createFileRoute("/software-images/$id_/edit")({
  component: EditSoftwareImagePage,
})

function EditSoftwareImagePage() {
  const { id } = Route.useParams()
  const nav = useNavigate()
  const q = useQuery({
    queryKey: ["software-image", id],
    queryFn: () => api<SoftwareImage>(`/api/software-images/${id}/`),
  })
  const back = () => nav({ to: "/software-images/$id", params: { id } })
  return (
    <EditPageShell
      crumbs={[
        { label: "Software images", to: "/software-images" },
        q.data
          ? {
              label: q.data.version,
              to: "/software-images/$id",
              params: { id },
            }
          : { label: "…" },
        { label: "Edit" },
      ]}
      title={q.data ? `Edit ${q.data.version}` : "Edit software image"}
    >
      {q.isLoading && <Loading />}
      {q.isError && <QueryError error={q.error} />}
      {q.data && (
        <SoftwareImageForm image={q.data} onSaved={back} onCancel={back} />
      )}
    </EditPageShell>
  )
}

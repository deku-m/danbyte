import { createFileRoute, useNavigate } from "@tanstack/react-router"
import { useQuery } from "@tanstack/react-query"

import { api } from "@/lib/api"
import type { UpgradeJobDetail } from "@/lib/api"
import { EditPageShell } from "@/components/edit-page-shell"
import { Loading } from "@/components/loading"
import { QueryError } from "@/components/query-error"
import { UpgradeForm } from "@/components/upgrade-form"

export const Route = createFileRoute("/upgrades/$id_/edit")({
  component: EditUpgradePage,
})

function EditUpgradePage() {
  const { id } = Route.useParams()
  const nav = useNavigate()
  const q = useQuery({
    queryKey: ["upgrade", id],
    queryFn: () => api<UpgradeJobDetail>(`/api/upgrades/${id}/`),
  })
  const back = () => nav({ to: "/upgrades/$id", params: { id } })
  return (
    <EditPageShell
      wide
      crumbs={[
        { label: "Software upgrades", to: "/upgrades" },
        q.data
          ? { label: q.data.name, to: "/upgrades/$id", params: { id } }
          : { label: "…" },
        { label: "Edit" },
      ]}
      title={q.data ? `Edit ${q.data.name}` : "Edit software upgrade"}
      subtitle={
        q.data?.approved_at ? "A change needs a new approval." : undefined
      }
    >
      {q.isLoading && <Loading />}
      {q.isError && <QueryError error={q.error} />}
      {q.data && <UpgradeForm job={q.data} onSaved={back} onCancel={back} />}
    </EditPageShell>
  )
}

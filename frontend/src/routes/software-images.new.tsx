import { createFileRoute, useNavigate } from "@tanstack/react-router"

import { EditPageShell } from "@/components/edit-page-shell"
import { SoftwareImageForm } from "@/components/software-image-form"

export const Route = createFileRoute("/software-images/new")({
  validateSearch: (s: Record<string, unknown>): { platform?: string } =>
    typeof s.platform === "string" ? { platform: s.platform } : {},
  component: NewSoftwareImagePage,
})

function NewSoftwareImagePage() {
  const nav = useNavigate()
  const { platform } = Route.useSearch()
  return (
    <EditPageShell
      crumbs={[
        { label: "Software images", to: "/software-images" },
        { label: "Add" },
      ]}
      title="Add software image"
    >
      <SoftwareImageForm
        platformId={platform}
        onSaved={(i) =>
          nav({ to: "/software-images/$id", params: { id: i.id } })
        }
        onCancel={() =>
          platform
            ? nav({ to: "/platforms/$id", params: { id: platform } })
            : nav({ to: "/software-images" })
        }
      />
    </EditPageShell>
  )
}

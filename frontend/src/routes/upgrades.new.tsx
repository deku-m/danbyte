import { createFileRoute, useNavigate } from "@tanstack/react-router"

import { EditPageShell } from "@/components/edit-page-shell"
import { UpgradeForm } from "@/components/upgrade-form"

export const Route = createFileRoute("/upgrades/new")({
  validateSearch: (
    s: Record<string, unknown>
  ): { platform?: string; version?: string } => ({
    ...(typeof s.platform === "string" ? { platform: s.platform } : {}),
    // The router reads ?version=17 as a number.
    ...(typeof s.version === "string" || typeof s.version === "number"
      ? { version: String(s.version) }
      : {}),
  }),
  component: NewUpgradePage,
})

function NewUpgradePage() {
  const nav = useNavigate()
  const { platform, version } = Route.useSearch()
  return (
    <EditPageShell
      wide
      crumbs={[
        { label: "Software upgrades", to: "/upgrades" },
        { label: "Plan" },
      ]}
      title="Plan software upgrade"
    >
      <UpgradeForm
        platformId={platform}
        version={version}
        onSaved={(j) => nav({ to: "/upgrades/$id", params: { id: j.id } })}
        onCancel={() => nav({ to: "/upgrades" })}
      />
    </EditPageShell>
  )
}

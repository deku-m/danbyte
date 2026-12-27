import { useQuery } from "@tanstack/react-query"
import { Link } from "@tanstack/react-router"

import { api } from "@/lib/api"
import { useMe } from "@/lib/use-me"
import { Button } from "@/components/ui/button"

/** To a new software upgrade of a platform, while upgrades are on. */
export function PlanUpgradeButton({
  platformId,
  version,
}: {
  platformId: string
  version?: string
}) {
  const { canDo } = useMe()
  const on = useQuery({
    // Shared with the sidebar, which already holds it.
    queryKey: ["integrations-enabled"],
    queryFn: () => api<Record<string, boolean>>("/api/integrations/enabled/"),
    staleTime: 5 * 60_000,
  })
  if (!on.data?.upgrades || !canDo("upgradejob", "add")) return null
  return (
    <Button size="sm" variant="outline" asChild>
      <Link to="/upgrades/new" search={{ platform: platformId, version }}>
        Plan upgrade
      </Link>
    </Button>
  )
}

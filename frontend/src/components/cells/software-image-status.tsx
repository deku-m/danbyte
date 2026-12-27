import type { SoftwareImageStatus } from "@/lib/api"
import { Badge } from "@/components/ui/badge"

// Whether a software image may be used (#395).
//
//   <SoftwareImageStatusBadge status="recommended" />

export const SOFTWARE_IMAGE_STATUSES: {
  value: SoftwareImageStatus
  label: string
  variant: "success" | "secondary" | "warning" | "destructive"
}[] = [
  { value: "recommended", label: "Recommended", variant: "success" },
  { value: "allowed", label: "Allowed", variant: "secondary" },
  { value: "deprecated", label: "Deprecated", variant: "warning" },
  { value: "blocked", label: "Blocked", variant: "destructive" },
]

export function softwareImageStatusLabel(value: string): string {
  return SOFTWARE_IMAGE_STATUSES.find((s) => s.value === value)?.label ?? value
}

export function SoftwareImageStatusBadge({
  status,
}: {
  status: SoftwareImageStatus
}) {
  const s = SOFTWARE_IMAGE_STATUSES.find((x) => x.value === status)
  return <Badge variant={s?.variant ?? "secondary"}>{s?.label ?? status}</Badge>
}

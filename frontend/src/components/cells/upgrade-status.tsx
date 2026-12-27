import type { UpgradeDeviceStatus, UpgradeJobStatus } from "@/lib/api"
import { Badge } from "@/components/ui/badge"

type Variant = "secondary" | "info" | "success" | "warning" | "destructive"

const JOB: Record<UpgradeJobStatus, { label: string; variant: Variant }> = {
  waiting: { label: "Waiting for approval", variant: "warning" },
  ready: { label: "Ready", variant: "info" },
  scheduled: { label: "Scheduled", variant: "info" },
  running: { label: "Running", variant: "info" },
  paused: { label: "Paused", variant: "warning" },
  succeeded: { label: "Succeeded", variant: "success" },
  failed: { label: "Failed", variant: "destructive" },
  cancelled: { label: "Cancelled", variant: "secondary" },
}

const DEVICE: Record<UpgradeDeviceStatus, { label: string; variant: Variant }> =
  {
    pending: { label: "Waiting", variant: "secondary" },
    running: { label: "Running", variant: "info" },
    succeeded: { label: "Succeeded", variant: "success" },
    failed: { label: "Failed", variant: "destructive" },
    skipped: { label: "Not done", variant: "secondary" },
  }

export const upgradeStatusLabel = (s: UpgradeJobStatus) => JOB[s].label
export const upgradeDeviceStatusLabel = (s: UpgradeDeviceStatus) =>
  DEVICE[s].label

/** Devices may start or end by themselves, so the page keeps looking. */
export function isUpgradeActive(j: {
  status: UpgradeJobStatus
  counts: { running: number }
}): boolean {
  return (
    j.status === "running" || j.status === "scheduled" || j.counts.running > 0
  )
}

export function UpgradeStatusBadge({ status }: { status: UpgradeJobStatus }) {
  return <Badge variant={JOB[status].variant}>{JOB[status].label}</Badge>
}

export function UpgradeDeviceStatusBadge({
  status,
}: {
  status: UpgradeDeviceStatus
}) {
  return <Badge variant={DEVICE[status].variant}>{DEVICE[status].label}</Badge>
}

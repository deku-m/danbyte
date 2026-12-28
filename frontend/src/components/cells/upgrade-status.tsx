import type {
  UpgradeDevice,
  UpgradeDeviceStatus,
  UpgradeJobStatus,
} from "@/lib/api"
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

/** Only somebody who retries it can still change it. */
export function isUpgradeOver(j: { status: UpgradeJobStatus }): boolean {
  return ["succeeded", "failed", "cancelled"].includes(j.status)
}

export function UpgradeStatusBadge({ status }: { status: UpgradeJobStatus }) {
  return <Badge variant={JOB[status].variant}>{JOB[status].label}</Badge>
}

/** With what a running device is doing: checking before, installing, checking after. */
export function UpgradeDeviceStatusBadge({
  device: { status, phase, phase_display },
}: {
  device: Pick<UpgradeDevice, "status" | "phase" | "phase_display">
}) {
  return (
    <Badge variant={DEVICE[status].variant}>
      {status === "running" && phase ? phase_display : DEVICE[status].label}
    </Badge>
  )
}

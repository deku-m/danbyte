import { useState } from "react"

import type { UpgradeDevice } from "@/lib/api"
import { dash } from "@/components/cells/dash"
import { TimeCell } from "@/components/cells/time-ago"
import { FindingBadge } from "@/components/upgrade-check"
import { UpgradeLog } from "@/components/upgrade-progress"
import { Badge } from "@/components/ui/badge"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

type Looked = Pick<UpgradeDevice, "ready_state" | "ready">

/** What the look before the upgrade came to, "" when there was none. */
export function upgradeReadyLabel({ ready_state, ready }: Looked): string {
  if (!ready_state) return ""
  if (ready_state !== "done") return "Checking"
  return ready.some((f) => f.ok === false) ? "Not ready" : "Ready"
}

const VARIANT = {
  Checking: "info",
  Ready: "success",
  "Not ready": "destructive",
} as const

/** The readiness check as one badge; what was found is behind it. */
export function UpgradeReady({
  device: d,
  jobId,
}: {
  device: UpgradeDevice
  jobId: string
}) {
  const [open, setOpen] = useState(false)
  const label = upgradeReadyLabel(d)
  if (!label) return dash
  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-label={`${label}: what was found on ${d.device_name}`}
        className="cursor-pointer rounded-md"
      >
        <Badge variant={VARIANT[label as keyof typeof VARIANT]}>{label}</Badge>
      </button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent size="3xl">
          <DialogHeader>
            <DialogTitle>{d.device_name}</DialogTitle>
            <DialogDescription>
              Whether it is ready for the upgrade. Nothing was installed.
            </DialogDescription>
          </DialogHeader>
          <div className="grid min-w-0 gap-5 text-sm">
            {d.ready.length > 0 && (
              <ul className="grid gap-2">
                {d.ready.map((f, i) => (
                  <li key={i} className="flex items-start gap-2">
                    <span className="flex w-16 shrink-0">
                      <FindingBadge ok={f.ok} />
                    </span>
                    <span className="min-w-0 break-words">{f.text}</span>
                  </li>
                ))}
              </ul>
            )}
            {d.ready_state !== "done" && (
              <p className="text-muted-foreground">
                {d.ready_state === "sent"
                  ? "Your automation looks at it now."
                  : d.ready_state === "queued"
                    ? "It waits for your automation."
                    : "Danbyte looks at it now."}
              </p>
            )}
            {d.ready_at && (
              <p className="flex items-center gap-1 text-xs text-muted-foreground">
                Checked <TimeCell iso={d.ready_at} />
              </p>
            )}
            {(d.ready_state === "sent" ||
              d.ready.some((f) => f.key === "runner")) && (
              <UpgradeLog device={d} jobId={jobId} of="ready" />
            )}
          </div>
        </DialogContent>
      </Dialog>
    </>
  )
}

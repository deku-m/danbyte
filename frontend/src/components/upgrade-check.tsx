import { useState } from "react"

import type { UpgradeDevice, UpgradeFinding } from "@/lib/api"
import { dash } from "@/components/cells/dash"
import { Badge } from "@/components/ui/badge"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

const ABOUT: Record<UpgradeFinding["key"], string> = {
  version: "Version",
  checks: "Monitoring",
  ports: "Cabled ports",
  loose: "Other ports",
  neighbors: "Neighbours",
  bgp: "BGP neighbours",
  ospf: "OSPF neighbours",
}

type Device = Pick<UpgradeDevice, "status" | "findings">

/** What the look after the upgrade came to, "" when there was none. */
export function upgradeCheckLabel({ status, findings }: Device): string {
  if (findings.length === 0) return ""
  if (findings.some((f) => f.ok === false))
    return status === "running" ? "Not yet" : "Not as before"
  return findings.some((f) => f.ok) ? "As before" : "Not checked"
}

const VARIANT = {
  "Not yet": "info",
  "Not as before": "destructive",
  "As before": "success",
  "Not checked": "secondary",
} as const

export function FindingBadge({ ok }: { ok: boolean | null }) {
  if (ok === null) return <Badge variant="secondary">Note</Badge>
  return ok ? (
    <Badge variant="success">Good</Badge>
  ) : (
    <Badge variant="destructive">Wrong</Badge>
  )
}

/** The check after an upgrade as one badge; what was found is behind it. */
export function UpgradeCheck({
  device,
}: {
  device: Device & Pick<UpgradeDevice, "device_name">
}) {
  const [open, setOpen] = useState(false)
  const label = upgradeCheckLabel(device)
  if (!label) return dash
  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-label={`${label}: what was checked on ${device.device_name}`}
        className="cursor-pointer rounded-md"
      >
        <Badge variant={VARIANT[label as keyof typeof VARIANT]}>{label}</Badge>
      </button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{device.device_name}</DialogTitle>
            <DialogDescription>
              How it is after the upgrade, against how it was before.
            </DialogDescription>
          </DialogHeader>
          <ul className="grid max-h-[60vh] gap-3 overflow-y-auto text-sm">
            {device.findings.map((f) => (
              <li key={f.key} className="grid gap-1">
                <span className="flex items-center gap-2">
                  <span className="font-medium">{ABOUT[f.key]}</span>
                  <FindingBadge ok={f.ok} />
                </span>
                <span className="text-muted-foreground">{f.text}</span>
                {f.names.length > 0 && (
                  <span className="font-mono text-xs break-words">
                    {f.names.join(", ")}
                    {f.more > 0 && ` and ${f.more} more`}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </DialogContent>
      </Dialog>
    </>
  )
}

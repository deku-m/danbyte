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
  own: "Your own checks",
  own_silent: "Your own checks",
}

type Device = Pick<UpgradeDevice, "status" | "findings">

const OWN = { good: true, wrong: false, unknown: null } as const

/** How the operator's own checks went, before and after. */
function OwnChecks({ own }: Pick<UpgradeDevice, "own">) {
  if (!own.length) return null
  const cell = (s: (typeof own)[number]["before"]) =>
    s ? <FindingBadge ok={OWN[s]} /> : dash
  return (
    <ul className="grid gap-2">
      {own.map((o) => (
        <li
          key={o.name}
          className="flex flex-wrap items-center gap-x-3 gap-y-1"
        >
          <span className="min-w-0 flex-1 basis-40 break-words">
            {o.name}
            {o.said && (
              <span className="block text-xs text-muted-foreground">
                {o.said}
              </span>
            )}
          </span>
          <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
            Before {cell(o.before)}
          </span>
          <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
            After {cell(o.after)}
          </span>
        </li>
      ))}
    </ul>
  )
}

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
  device: Device & Pick<UpgradeDevice, "device_name" | "own">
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
          <div className="grid max-h-[60vh] gap-4 overflow-y-auto text-sm">
            <ul className="grid gap-3">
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
            <OwnChecks own={device.own} />
          </div>
        </DialogContent>
      </Dialog>
    </>
  )
}

import { useQuery } from "@tanstack/react-query"
import { useState } from "react"

import { api } from "@/lib/api"
import type { UpgradeDevice, UpgradeJob, UpgradeDeviceStep } from "@/lib/api"
import { cn } from "@/lib/utils"
import { dash } from "@/components/cells/dash"
import { TimeCell } from "@/components/cells/time-ago"
import { FileViewer } from "@/components/file-viewer/file-viewer"
import { Loading } from "@/components/loading"
import { QueryError } from "@/components/query-error"
import { Badge } from "@/components/ui/badge"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

const STATE: Record<
  UpgradeDeviceStep["state"],
  {
    label: string
    variant: "success" | "info" | "destructive" | "secondary"
    bar: string
  }
> = {
  done: { label: "Done", variant: "success", bar: "bg-emerald-500" },
  busy: { label: "Busy", variant: "info", bar: "bg-sky-500" },
  failed: { label: "Failed", variant: "destructive", bar: "bg-destructive" },
  waiting: { label: "Waiting", variant: "secondary", bar: "bg-muted" },
  skipped: { label: "Not needed", variant: "secondary", bar: "bg-emerald-500" },
  unknown: { label: "Not reported", variant: "secondary", bar: "bg-border" },
}

/** Where a device is: "3 of 6" for the step it is at, "" before it starts. */
export function upgradeStepLabel(steps: readonly UpgradeDeviceStep[]): string {
  if (!steps.length) return ""
  const at = steps.findIndex((s) => s.state === "busy" || s.state === "failed")
  return `${at < 0 ? steps.length : at + 1} of ${steps.length}`
}

/** How many devices of an upgrade are done, failed and busy, as one bar. */
export function UpgradeBar({ counts }: { counts: UpgradeJob["counts"] }) {
  const { total, succeeded, failed, running } = counts
  const ended = total - counts.pending - running
  const words = [
    `${succeeded} of ${total} done`,
    failed ? `${failed} failed` : "",
    running ? `${running} busy` : "",
    counts.pending ? `${counts.pending} waiting` : "",
  ].filter(Boolean)
  return (
    <div className="grid gap-2">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 text-sm">
        <span className="num">{words.join(", ")}</span>
        <span className="num text-muted-foreground">
          {total ? Math.round((ended / total) * 100) : 0}%
        </span>
      </div>
      <div
        role="progressbar"
        aria-label="Devices done"
        aria-valuemin={0}
        aria-valuemax={total}
        aria-valuenow={ended}
        aria-valuetext={words.join(", ")}
        className="flex h-2 overflow-hidden rounded-md bg-muted"
      >
        {(
          [
            [succeeded, "bg-emerald-500"],
            [failed, "bg-destructive"],
            [running, "bg-sky-500"],
          ] as const
        ).map(([n, color]) => (
          <span
            key={color}
            className={cn("transition-[width]", color)}
            style={{ width: `${total ? (n / total) * 100 : 0}%` }}
          />
        ))}
      </div>
    </div>
  )
}

const COPIED = {
  running: { label: "Copying the image", variant: "info" },
  done: { label: "Image copied", variant: "success" },
  failed: { label: "Not copied yet", variant: "warning" },
} as const

/** The steps of one device as a small bar; the steps and the log are behind it. */
export function UpgradeSteps({
  device: d,
  jobId,
}: {
  device: UpgradeDevice
  jobId: string
}) {
  const [open, setOpen] = useState(false)
  // Before it starts there is only its image, when that is copied ahead.
  const copied =
    d.copy_state && !d.steps.length && d.status === "pending"
      ? COPIED[d.copy_state]
      : null
  if (!d.steps.length && !copied) return dash
  const label = upgradeStepLabel(d.steps)
  return (
    <>
      {copied ? (
        <button
          type="button"
          onClick={() => setOpen(true)}
          aria-label={`${copied.label}: the log of ${d.device_name}`}
          className="cursor-pointer rounded-md"
        >
          <Badge variant={copied.variant}>{copied.label}</Badge>
        </button>
      ) : (
        <button
          type="button"
          onClick={() => setOpen(true)}
          aria-label={`Step ${label}: the progress of ${d.device_name}`}
          className="flex cursor-pointer items-center gap-2 rounded-md py-1 text-xs hover:underline"
        >
          <span className="flex w-20 gap-0.5" aria-hidden>
            {d.steps.map((s) => (
              <span
                key={s.key}
                className={cn("h-1.5 flex-1 rounded-xs", STATE[s.state].bar)}
              />
            ))}
          </span>
          <span className="num whitespace-nowrap">{label}</span>
        </button>
      )}
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent size="3xl">
          <DialogHeader>
            <DialogTitle>{d.device_name}</DialogTitle>
            <DialogDescription>
              {(copied && d.copy_detail) ||
                d.detail ||
                d.phase_display ||
                d.status_display}
            </DialogDescription>
          </DialogHeader>
          <div className="grid min-w-0 gap-5">
            {!copied && (
              <ol className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
                {d.steps.map((s, i) => (
                  <li
                    key={s.key}
                    aria-current={s.state === "busy" ? "step" : undefined}
                    className="flex min-h-6 items-center gap-2"
                  >
                    <span className="num w-4 text-muted-foreground">
                      {i + 1}
                    </span>
                    <span className="mr-auto">{s.label}</span>
                    {s.at && (
                      <span className="text-xs text-muted-foreground">
                        <TimeCell iso={s.at} />
                      </span>
                    )}
                    <Badge variant={STATE[s.state].variant}>
                      {s.state === "waiting" && d.status !== "running"
                        ? "Not done"
                        : STATE[s.state].label}
                    </Badge>
                  </li>
                ))}
              </ol>
            )}
            <Checksum device={d} />
            <UpgradeLog device={d} jobId={jobId} />
          </div>
        </DialogContent>
      </Dialog>
    </>
  )
}

/** The checksum the runner measured, against the one of the software image. */
function Checksum({ device: d }: { device: UpgradeDevice }) {
  if (!d.image_checksum) return null
  return (
    <section className="grid gap-1.5 text-sm">
      <h3 className="flex flex-wrap items-center gap-2 font-medium">
        Checksum of {d.image_file || "the image"}
        {d.checksum_ok === null ? (
          <Badge variant="secondary">
            {d.status === "running" && d.phase !== "after"
              ? "Not known yet"
              : "Not reported"}
          </Badge>
        ) : (
          <Badge variant={d.checksum_ok ? "success" : "destructive"}>
            {d.checksum_ok ? "The same" : "Wrong file"}
          </Badge>
        )}
      </h3>
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
        <dt className="text-muted-foreground">Should be</dt>
        <dd className="font-mono break-all">{d.image_checksum}</dd>
        <dt className="text-muted-foreground">Found</dt>
        <dd className="font-mono break-all">{d.checksum_found || "-"}</dd>
      </dl>
    </section>
  )
}

/** What the runner printed: of the upgrade, or `of` its readiness check. */
export function UpgradeLog({
  device: d,
  jobId,
  of,
}: {
  device: UpgradeDevice
  jobId: string
  of?: "ready"
}) {
  const busy = of
    ? d.ready_state === "sent"
    : d.status === "running" || d.copy_state === "running"
  const q = useQuery({
    queryKey: ["upgrade-log", jobId, d.id, d.attempt, d.copy_state, of, busy],
    queryFn: () =>
      api<{ log: string; why_not: string }>(
        `/api/upgrades/${jobId}/log/?row=${d.id}${of ? `&of=${of}` : ""}`
      ),
    refetchInterval: busy ? 5000 : false,
    placeholderData: (old) => old,
  })
  if (q.isLoading) return <Loading />
  if (q.isError) return <QueryError error={q.error} />
  return (
    <FileViewer
      text={(q.data?.log ?? "").replace(/\n$/, "")}
      filename={`${d.device_name}.log`}
      language="log"
      height="fit"
      storageKey="upgrade-log"
      defaultWrap
      label={`Log of ${d.device_name}`}
      emptyText={
        q.data?.why_not ||
        (busy ? "Nothing printed yet." : "Your job printed nothing.")
      }
    />
  )
}

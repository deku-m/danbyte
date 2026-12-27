import { useState } from "react"
import { useQuery } from "@tanstack/react-query"
import {
  AlertTriangle,
  Check,
  CircleCheck,
  History,
  Hourglass,
  Mail,
} from "lucide-react"

import { api } from "@/lib/api"
import type { MonitoringAlert } from "@/lib/api"
import { useDateFormat } from "@/lib/datetime"
import { QueryError } from "@/components/query-error"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Skeleton } from "@/components/ui/skeleton"

type Reason =
  | ""
  | "on"
  | "next"
  | "nobody"
  | "off"
  | "no_email"
  | "told"
  | "second"
  | "last"
  | "start"
  | "listed"

export interface AlertEvent {
  at: string
  what: "opened" | "emailed" | "waiting" | "acknowledged" | "resolved"
  about: "" | "firing" | "reminder" | "escalated" | "resolved" | "shift"
  person: string
  reasons: { team: string; reason: Reason }[]
  /** How many addresses of the channel itself got it. */
  addresses: number
  channel: string
  note: string
}

const WHY: Record<Reason, (team: string) => string> = {
  "": () => "",
  on: (t) => `On call for ${t}`,
  next: (t) => `Next on call for ${t}`,
  nobody: (t) => `Nobody was on call for ${t}`,
  off: (t) => `Outside the on-call hours of ${t}`,
  no_email: (t) => `The person on call for ${t} can't be emailed`,
  told: (t) => `Was emailed about it before, for ${t}`,
  second: (t) => `Nobody acknowledged it in time, next for ${t}`,
  last: (t) => `Nobody acknowledged it in time, fallback of ${t}`,
  start: (t) => `Shift for ${t} began`,
  listed: () => "",
}

const ABOUT: Partial<Record<AlertEvent["about"], string>> = {
  reminder: "Reminder",
  escalated: "Escalated",
  resolved: "Resolved",
}

const ICON = {
  opened: AlertTriangle,
  emailed: Mail,
  waiting: Hourglass,
  acknowledged: Check,
  resolved: CircleCheck,
}

function title(e: AlertEvent): string {
  if (e.what === "opened") return "Opened"
  if (e.what === "resolved") return "Resolved"
  if (e.what === "waiting") return "Waits for the on-call hours"
  if (e.what === "acknowledged")
    return e.person ? `Acknowledged by ${e.person}` : "Acknowledged"
  if (e.addresses)
    return `Emailed to ${e.addresses} ${e.addresses === 1 ? "address" : "addresses"}`
  return `Emailed to ${e.person || "somebody on call"}`
}

function details(e: AlertEvent): string {
  return [
    ABOUT[e.about],
    ...e.reasons.map((r) =>
      e.what === "waiting" ? r.team : WHY[r.reason](r.team)
    ),
    e.channel && `Channel ${e.channel}`,
    e.note,
  ]
    .filter(Boolean)
    .join(" · ")
}

/** Who was emailed about an alert, when and why, and who acknowledged it. */
export function AlertHistoryButton({ a }: { a: MonitoringAlert }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <Button
        variant="ghost"
        size="icon"
        className="h-7 w-7 text-muted-foreground hover:text-foreground"
        title="History"
        onClick={() => setOpen(true)}
      >
        <History className="h-3.5 w-3.5" />
        <span className="sr-only">History</span>
      </Button>
      {open && <AlertHistoryDialog a={a} onClose={() => setOpen(false)} />}
    </>
  )
}

function AlertHistoryDialog({
  a,
  onClose,
}: {
  a: MonitoringAlert
  onClose: () => void
}) {
  const { formatDateTime } = useDateFormat()
  const q = useQuery({
    queryKey: ["alerts", "history", a.id],
    queryFn: () =>
      api<{ events: AlertEvent[] }>(`/api/monitoring/alerts/${a.id}/history/`),
  })
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>History of this alert</DialogTitle>
          <DialogDescription>
            {a.where} · {a.template?.name ?? a.kind}
          </DialogDescription>
        </DialogHeader>
        {q.isError ? (
          <QueryError error={q.error} />
        ) : !q.data ? (
          <Skeleton className="h-32" />
        ) : (
          <ol className="max-h-[60vh] space-y-3 overflow-y-auto">
            {q.data.events.map((e, n) => {
              const Icon = ICON[e.what]
              const more = details(e)
              return (
                <li key={n} className="flex gap-3 text-sm">
                  <Icon className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
                  <div className="min-w-0 flex-1">
                    <p className="font-medium">{title(e)}</p>
                    {more && (
                      <p className="text-xs break-words text-muted-foreground">
                        {more}
                      </p>
                    )}
                  </div>
                  <time className="num shrink-0 text-xs text-muted-foreground">
                    {formatDateTime(e.at)}
                  </time>
                </li>
              )
            })}
          </ol>
        )}
      </DialogContent>
    </Dialog>
  )
}

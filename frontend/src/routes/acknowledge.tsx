import { useSyncExternalStore } from "react"
import { createFileRoute } from "@tanstack/react-router"
import { useMutation, useQuery } from "@tanstack/react-query"

import { ApiError, api, apiErrorMessage } from "@/lib/api"
import { usePageTitle } from "@/lib/page-title"
import { AuthCard } from "@/components/auth-card"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"

export const Route = createFileRoute("/acknowledge")({
  component: AcknowledgePage,
})

interface Acknowledged {
  count: number
  open: number
  alerts: {
    target: string
    device: string
    text: string
    severity: "critical" | "warning" | "info"
    state: "open" | "acknowledged" | "resolved"
  }[]
}

const SEVERITY = {
  critical: "destructive",
  warning: "warning",
  info: "secondary",
} as const

const ask = (token: string, confirm: boolean) =>
  api<Acknowledged>("/api/oncall/acknowledge/", {
    method: "POST",
    body: JSON.stringify({ token, confirm }),
  })

const stays = () => () => {}

// The link in a mail to somebody on call lands here, signed in or not. The
// token stands after the #, which a browser sends to nobody. Looking changes
// nothing: mail scanners open links too, so it takes the button.
function AcknowledgePage() {
  usePageTitle("Acknowledge")
  // Null while the server draws the page: the token never gets there.
  const token = useSyncExternalStore(
    stays,
    () => window.location.hash.slice(1),
    () => null
  )
  const look = useQuery({
    queryKey: ["oncall-acknowledge", token],
    queryFn: () => ask(token ?? "", false),
    enabled: !!token,
    retry: (n, err) => !(err instanceof ApiError) && n < 2,
  })
  const confirm = useMutation({ mutationFn: () => ask(token ?? "", true) })
  const data = confirm.data ?? look.data
  const error = confirm.error ?? look.error

  return (
    <AuthCard subtitle="Acknowledge an alert">
      <div className="grid gap-4 text-[13px]">
        {token === "" ? (
          <p className="text-destructive">This link is not complete.</p>
        ) : look.isPending ? (
          <p className="text-muted-foreground">Loading…</p>
        ) : null}
        {error && (
          <p className="text-destructive">
            {apiErrorMessage(error, "Couldn't reach Danbyte. Try again.")}
          </p>
        )}
        {data && (
          <>
            <ul className="grid gap-3">
              {data.alerts.map((a, i) => (
                <li key={i} className="grid gap-1">
                  <span className="flex flex-wrap items-center gap-2">
                    <span className="font-medium break-all">
                      {a.device || a.target}
                    </span>
                    <Badge
                      variant={SEVERITY[a.severity]}
                      className="capitalize"
                    >
                      {a.severity}
                    </Badge>
                    {a.state !== "open" && (
                      <Badge variant="success" className="capitalize">
                        {a.state}
                      </Badge>
                    )}
                  </span>
                  <span className="text-muted-foreground">
                    {a.device && `${a.target}: `}
                    {a.text}
                  </span>
                </li>
              ))}
            </ul>
            {data.count > data.alerts.length && (
              <p className="text-muted-foreground">
                And {data.count - data.alerts.length} more.
              </p>
            )}
            {data.open > 0 ? (
              <Button
                writes="POST /api/oncall/acknowledge/"
                className="w-full"
                disabled={confirm.isPending}
                onClick={() => confirm.mutate()}
              >
                {confirm.isPending
                  ? "Acknowledging…"
                  : data.open === 1
                    ? "Acknowledge"
                    : `Acknowledge ${data.open} alerts`}
              </Button>
            ) : (
              <p>
                {confirm.data
                  ? "Done. The others won't be mailed about this any more."
                  : "Nothing left to acknowledge."}
              </p>
            )}
          </>
        )}
      </div>
    </AuthCard>
  )
}

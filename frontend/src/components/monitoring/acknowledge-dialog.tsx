import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"

import { api } from "@/lib/api"
import type { AlertsResponse, MonitoringAlert } from "@/lib/api"
import { apiErrorToast } from "@/lib/api-toast"
import { SEV_VARIANT } from "@/components/columns/alert-columns"
import { QueryError } from "@/components/query-error"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Skeleton } from "@/components/ui/skeleton"

const open = (a: MonitoringAlert) => a.status === "firing" && !a.acknowledged

/** Confirms the alerts that a message in Teams linked to. The link alone
 * acknowledges nothing: anybody in the channel can open it. */
export function AcknowledgeDialog({
  ids,
  onClose,
}: {
  /** With a comma between them. */
  ids: string
  onClose: () => void
}) {
  const qc = useQueryClient()
  const q = useQuery({
    queryKey: ["alerts", "to-acknowledge", ids],
    queryFn: () =>
      api<AlertsResponse>(
        `/api/monitoring/alerts/?${new URLSearchParams({ status: "all", ids })}`
      ),
  })
  const alerts = q.data?.results ?? []
  const todo = alerts.filter(open)
  const ack = useMutation({
    mutationFn: async () => {
      for (const a of todo)
        await api(`/api/monitoring/alerts/${a.id}/ack/`, {
          method: "POST",
          body: JSON.stringify({}),
        })
    },
    onSuccess: () => {
      toast.success(
        todo.length === 1 ? "Alert acknowledged" : "Alerts acknowledged"
      )
      onClose()
    },
    onError: (err) => apiErrorToast(err),
    // Some may have gone through before one failed.
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: ["alerts"] })
      void qc.invalidateQueries({ queryKey: ["root-cause"] })
    },
  })
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>
            {todo.length > 1
              ? `Acknowledge ${todo.length} alerts?`
              : "Acknowledge this alert?"}
          </DialogTitle>
          <DialogDescription>
            It tells the others that you are on it. Nobody is reminded of it
            after that.
          </DialogDescription>
        </DialogHeader>
        {q.isError ? (
          <QueryError error={q.error} />
        ) : !q.data ? (
          <Skeleton className="h-16" />
        ) : !alerts.length ? (
          <p className="text-sm">
            Not found. It may be of another tenant, or you may not see it.
          </p>
        ) : (
          <ul className="max-h-[50vh] space-y-2 overflow-y-auto text-sm">
            {alerts.map((a) => (
              <li key={a.id} className="flex items-center gap-2">
                <Badge variant={SEV_VARIANT[a.severity]} className="capitalize">
                  {a.severity}
                </Badge>
                <span className="min-w-0 flex-1 truncate">
                  <span className="font-mono">{a.where}</span>{" "}
                  {a.template?.name ?? a.kind}
                </span>
                {!open(a) && (
                  <span className="text-xs text-muted-foreground">
                    {a.status !== "firing"
                      ? "Resolved"
                      : `Acknowledged${a.acknowledged_by_name ? ` by ${a.acknowledged_by_name}` : ""}`}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            {todo.length ? "Cancel" : "Close"}
          </Button>
          {todo.length > 0 && (
            <Button
              writes="POST /api/monitoring/alerts/{}/ack/"
              disabled={ack.isPending}
              onClick={() => ack.mutate()}
            >
              Acknowledge
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

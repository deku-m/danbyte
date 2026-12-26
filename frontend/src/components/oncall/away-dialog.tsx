import { useState } from "react"
import { useMutation, useQuery } from "@tanstack/react-query"
import { Trash2 } from "lucide-react"
import { toast } from "sonner"

import { api } from "@/lib/api"
import { apiAll } from "@/lib/api-all"
import { apiErrorToast } from "@/lib/api-toast"
import { dayStart } from "@/lib/date-input"
import { addDays, useDateFormat } from "@/lib/datetime"
import { useOnCallChanged } from "@/lib/oncall"
import type { OnCallAbsence } from "@/lib/oncall"
import { useMe } from "@/lib/use-me"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { FormFooter, FormFromTo, useFieldErrors } from "@/components/forms"
import { QueryError } from "@/components/query-error"
import { WhoField, contactIdOf } from "./who"

/** Who is away and when, and who takes their turns. */
export function AwayDialog({ onClose }: { onClose: () => void }) {
  const { canDo } = useMe()
  const { formatDate, settings, today } = useDateFormat()
  const changed = useOnCallChanged()
  const { fieldErrors, handleApiError, reset } = useFieldErrors()
  const [who, setWho] = useState<string | null>(null)
  const [from, setFrom] = useState("")
  const [to, setTo] = useState("")
  const [cover, setCover] = useState<string | null>(null)
  const [noWho, setNoWho] = useState(false)

  const q = useQuery({
    queryKey: ["oncall", "time-away", today],
    queryFn: () =>
      apiAll<OnCallAbsence>(
        `/api/oncall/time-away/?ends_after=${encodeURIComponent(dayStart(today, settings.timezone))}`
      ),
  })
  const rows = q.data?.results ?? []

  const add = useMutation({
    mutationFn: async () => {
      const contact = await contactIdOf(who ?? "")
      // Away from today is away from now on: what was, was.
      const first = dayStart(from, settings.timezone)
      const now = new Date().toISOString()
      return api<OnCallAbsence>("/api/oncall/time-away/", {
        method: "POST",
        body: JSON.stringify({
          contact_id: contact,
          cover_id: cover ? await contactIdOf(cover) : null,
          starts_at: from === today ? now : first,
          ends_at: dayStart(addDays(to, 1), settings.timezone),
        }),
      })
    },
    onSuccess: (row) => {
      changed()
      toast.success(`${row.contact.name} is marked as away`)
      reset()
      setWho(null)
      setCover(null)
      setFrom("")
      setTo("")
    },
    onError: (err) => {
      const general = handleApiError(err)
      if (general) toast.error(general)
    },
  })
  const remove = useMutation({
    mutationFn: (id: string) =>
      api<void>(`/api/oncall/time-away/${id}/`, { method: "DELETE" }),
    onSuccess: () => {
      changed()
      toast.success("Removed the time away")
    },
    onError: (err) => apiErrorToast(err),
  })
  const lastDay = (a: OnCallAbsence) =>
    formatDate(new Date(Date.parse(a.ends_at) - 60_000).toISOString())

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent size="lg">
        <DialogHeader>
          <DialogTitle>Time away</DialogTitle>
          <DialogDescription>
            Turns in this time go to somebody else, in every team.
          </DialogDescription>
        </DialogHeader>
        {q.isError && <QueryError error={q.error} />}
        {q.isSuccess && !rows.length && (
          <p className="text-[13px] text-muted-foreground">Nobody is away.</p>
        )}
        {rows.length > 0 && (
          <ul className="divide-y divide-border rounded-md border border-border">
            {rows.map((a) => (
              <li
                key={a.id}
                className="flex items-center gap-2 py-1.5 pr-1 pl-3"
              >
                <span className="min-w-0 flex-1">
                  <span className="font-medium">{a.contact.name}</span>{" "}
                  <span className="text-muted-foreground">
                    {formatDate(a.starts_at)} to {lastDay(a)},{" "}
                    {a.cover
                      ? `covered by ${a.cover.name}`
                      : "next in the rotation covers"}
                  </span>
                </span>
                {canDo("oncallabsence", "delete") && (
                  <Button
                    size="icon-sm"
                    variant="ghost"
                    writes="DELETE /api/oncall/time-away/{}/"
                    disabled={remove.isPending}
                    aria-label={`Remove time away of ${a.contact.name}`}
                    onClick={() => remove.mutate(a.id)}
                  >
                    <Trash2 className="h-4 w-4" />
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
        {canDo("oncallabsence", "add") && (
          <form
            className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-4"
            onSubmit={(e) => {
              e.preventDefault()
              setNoWho(!who)
              if (who && from && to && !add.isPending) add.mutate()
            }}
          >
            <WhoField
              label="Who"
              required
              value={who}
              onChange={setWho}
              error={
                fieldErrors.contact_id ||
                fieldErrors.user_id ||
                (noWho && !who ? "Pick a person." : undefined)
              }
            />
            <div className="grid gap-4 sm:grid-cols-2">
              <FormFromTo
                kind="date"
                required
                fromLabel="First day"
                toLabel="Last day"
                from={from}
                to={to}
                onChange={(a, b) => {
                  setFrom(a)
                  setTo(b)
                }}
                fromError={fieldErrors.starts_at}
                toError={fieldErrors.ends_at}
              />
            </div>
            <WhoField
              label="Covered by"
              value={cover}
              onChange={setCover}
              noneLabel="Next person in the rotation"
              placeholder="Next person in the rotation"
              without={who ? [who] : []}
              error={fieldErrors.cover_id}
            />
            <FormFooter
              writes="POST /api/oncall/time-away/"
              onCancel={onClose}
              cancelLabel="Close"
              submitting={add.isPending}
              submittingLabel="Saving…"
              submitLabel="Mark as away"
            />
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}

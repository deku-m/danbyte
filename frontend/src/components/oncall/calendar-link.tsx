import { useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { CalendarPlus } from "lucide-react"
import { toast } from "sonner"

import { api } from "@/lib/api"
import { apiErrorToast } from "@/lib/api-toast"
import { useDateFormat } from "@/lib/datetime"
import type { OnCallTeamMini } from "@/lib/oncall"
import { FormCheckbox, FormText } from "@/components/forms"
import { CopyButton } from "@/components/kv-card"
import { QueryError } from "@/components/query-error"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

interface NewLink {
  path: string
  /** The same, with only the shifts of whoever made it. */
  mine: string
  created_at: string
}

/** The shifts of a team in somebody's own calendar app. */
export function CalendarLinkButton({ team }: { team: OnCallTeamMini }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <Button
        variant="ghost"
        size="icon"
        className="h-7 w-7 text-muted-foreground hover:text-foreground"
        title="Calendar link"
        onClick={() => setOpen(true)}
      >
        <CalendarPlus className="h-3.5 w-3.5" />
        <span className="sr-only">Calendar link</span>
      </Button>
      {open && (
        <CalendarLinkDialog team={team} onClose={() => setOpen(false)} />
      )}
    </>
  )
}

function CalendarLinkDialog({
  team,
  onClose,
}: {
  team: OnCallTeamMini
  onClose: () => void
}) {
  const { formatDateTime } = useDateFormat()
  const qc = useQueryClient()
  const [link, setLink] = useState<NewLink | null>(null)
  const [mine, setMine] = useState(false)
  const url = `/api/oncall/teams/${team.id}/calendar-link/`
  const key = ["oncall", "calendar-link", team.id]
  const q = useQuery({
    queryKey: key,
    queryFn: () => api<{ created_at: string | null }>(url),
  })
  const make = useMutation({
    mutationFn: () => api<NewLink>(url, { method: "POST" }),
    onSuccess: (made) => {
      setLink(made)
      qc.setQueryData(key, { created_at: made.created_at })
    },
    onError: (err) => apiErrorToast(err),
  })
  const end = useMutation({
    mutationFn: () => api<void>(url, { method: "DELETE" }),
    onSuccess: () => {
      setLink(null)
      qc.setQueryData(key, { created_at: null })
      toast.success("The calendar link no longer works")
    },
    onError: (err) => apiErrorToast(err),
  })
  const since = q.data?.created_at
  const address = link
    ? window.location.origin + (mine ? link.mine : link.path)
    : ""
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{team.name} in your own calendar</DialogTitle>
          <DialogDescription>
            Subscribe to this link in Outlook, Google Calendar or on your phone.
            It is yours: whoever has it can see the shifts you can see.
          </DialogDescription>
        </DialogHeader>
        {q.isError ? (
          <QueryError error={q.error} />
        ) : link ? (
          <div className="space-y-3">
            <FormCheckbox
              label="Only my shifts"
              checked={mine}
              onChange={setMine}
            />
            <div className="flex items-end gap-2">
              <div className="min-w-0 flex-1">
                <FormText
                  label="Link"
                  value={address}
                  onChange={() => {}}
                  readOnly
                  mono
                />
              </div>
              <span className="pb-1.5">
                <CopyButton value={address} />
              </span>
            </div>
            <p className="text-[12px] text-muted-foreground">
              Copy it now. It isn't shown again.
            </p>
          </div>
        ) : (
          since && (
            <p className="text-sm">
              You made a link on {formatDateTime(since)}. A new one ends it.
            </p>
          )
        )}
        <DialogFooter>
          {since && (
            <Button
              variant="outline"
              writes="DELETE /api/oncall/teams/{}/calendar-link/"
              disabled={end.isPending}
              onClick={() => end.mutate()}
            >
              Stop the link
            </Button>
          )}
          {link ? (
            <Button onClick={onClose}>Done</Button>
          ) : (
            <Button
              writes="POST /api/oncall/teams/{}/calendar-link/"
              disabled={!q.data || make.isPending}
              onClick={() => make.mutate()}
            >
              {since ? "Make a new link" : "Make a link"}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

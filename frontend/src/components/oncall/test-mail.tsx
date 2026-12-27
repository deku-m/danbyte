import { useState } from "react"
import { useMutation, useQuery } from "@tanstack/react-query"
import { MailCheck } from "lucide-react"
import { toast } from "sonner"

import { api, apiErrorMessage } from "@/lib/api"
import type { ContactMini } from "@/lib/api"
import type { OnCallTeam } from "@/lib/oncall"
import { FormCombobox, FormFooter } from "@/components/forms"
import { Loading } from "@/components/loading"
import { QueryError } from "@/components/query-error"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

type Team = Pick<OnCallTeam, "id" | "name">

/** A test to one person, to see that alerts can reach them. */
export function TestMailButton({ team }: { team: Team }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <Button
        variant="ghost"
        size="icon"
        className="h-7 w-7 text-muted-foreground hover:text-foreground"
        title="Send a test email"
        onClick={() => setOpen(true)}
      >
        <MailCheck className="h-3.5 w-3.5" />
        <span className="sr-only">Send a test email</span>
      </Button>
      {open && <TestMailDialog team={team} onClose={() => setOpen(false)} />}
    </>
  )
}

function TestMailDialog({
  team,
  onClose,
}: {
  team: Team
  onClose: () => void
}) {
  const [who, setWho] = useState<string | null>(null)
  const [tried, setTried] = useState(false)
  const url = `/api/oncall/teams/${team.id}/test-mail/`
  const q = useQuery({
    queryKey: ["oncall", "test-mail", team.id],
    queryFn: () => api<{ people: ContactMini[] }>(url),
  })
  const send = useMutation({
    mutationFn: () =>
      api<{ address: string }>(url, {
        method: "POST",
        body: JSON.stringify({ contact_id: who }),
      }),
    onSuccess: ({ address }) => {
      toast.success(`Sent a test to ${address}`)
      onClose()
    },
  })
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Send a test email for {team.name}</DialogTitle>
          <DialogDescription>
            See that alerts reach somebody. Only the person you pick gets it.
          </DialogDescription>
        </DialogHeader>
        {q.isError ? (
          <QueryError error={q.error} />
        ) : !q.data ? (
          <Loading />
        ) : (
          <form
            className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-4"
            onSubmit={(e) => {
              e.preventDefault()
              setTried(true)
              if (who && !send.isPending) send.mutate()
            }}
          >
            <FormCombobox
              label="To"
              required
              value={who}
              onChange={(v) => {
                setWho(v)
                send.reset()
              }}
              options={q.data.people.map((p) => ({
                value: p.id,
                label: p.name,
                hint: p.email || "No email address",
              }))}
              placeholder="Pick somebody of the team"
              searchPlaceholder="Search…"
              error={
                send.isError
                  ? apiErrorMessage(send.error)
                  : tried && !who
                    ? "Pick a person."
                    : undefined
              }
            />
            <FormFooter
              writes="POST /api/oncall/teams/{}/test-mail/"
              onCancel={onClose}
              submitting={send.isPending}
              submittingLabel="Sending…"
              submitLabel="Send"
            />
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}

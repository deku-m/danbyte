import { useState } from "react"
import { useMutation, useQuery } from "@tanstack/react-query"
import { Trash2 } from "lucide-react"
import { toast } from "sonner"

import { api } from "@/lib/api"
import { apiErrorToast } from "@/lib/api-toast"
import { useOnCallChanged, useOnCallSchedule } from "@/lib/oncall"
import type { OnCallSegment, OnCallShift, OnCallTeamMini } from "@/lib/oncall"
import { useMe } from "@/lib/use-me"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  FormCombobox,
  FormFooter,
  FormFromTo,
  FormText,
  useFieldErrors,
} from "@/components/forms"
import { Loading } from "@/components/loading"
import { QueryError } from "@/components/query-error"
import { WhoField, contactIdOf } from "./who"

/** What the dialog opens with: a stretch of a team's schedule, or nothing. */
export interface ShiftDraft {
  team?: OnCallTeamMini
  segment?: OnCallSegment
}

interface Props {
  draft: ShiftDraft
  teams: OnCallTeamMini[]
  onClose: () => void
}

/** Plan a shift, fill a gap, cover for somebody, or change a planned shift. */
export function ShiftDialog(props: Props) {
  const { segment } = props.draft
  const { canDo } = useMe()
  const id = (canDo("oncallshift", "change") && segment?.shift_id) || undefined
  const q = useQuery({
    // Outside "oncall": a removed shift is not to be asked for again.
    queryKey: ["oncall-shift", id],
    gcTime: 0,
    queryFn: () => api<OnCallShift>(`/api/oncall/shifts/${id}/`),
    enabled: !!id,
  })
  return (
    <Dialog open onOpenChange={(o) => !o && props.onClose()}>
      <DialogContent size="lg">
        {id && !q.data ? (
          <>
            <DialogHeader>
              <DialogTitle>Change shift</DialogTitle>
            </DialogHeader>
            {q.isError ? <QueryError error={q.error} /> : <Loading />}
          </>
        ) : (
          <ShiftForm {...props} held={q.data} />
        )}
      </DialogContent>
    </Dialog>
  )
}

const FIVE = 300_000

/** Not before now: the past is written down. */
const fromNowOn = (at: string) =>
  new Date(
    Math.max(Date.parse(at), Math.ceil(Date.now() / FIVE) * FIVE)
  ).toISOString()

function ShiftForm({
  draft,
  teams,
  held,
  onClose,
}: Props & { held?: OnCallShift }) {
  const { segment } = draft
  const { canDo } = useMe()
  const changed = useOnCallChanged()
  const { fieldErrors, handleApiError } = useFieldErrors()
  const [team, setTeam] = useState(
    held?.team.id ?? draft.team?.id ?? teams.at(0)?.id ?? ""
  )
  const rotations = teams.find((t) => t.id === team)?.rotations ?? []
  const [only, setOnly] = useState(
    held
      ? held.rotation_id
      : (draft.team?.rotations.find(
          (r) => r.name && r.name === segment?.rotation
        )?.id ?? null)
  )
  const part = rotations.find((r) => r.id === only)
  const [who, setWho] = useState<string | null>(held?.contact.id ?? null)
  const [from, setFrom] = useState(
    held?.starts_at ?? (segment ? fromNowOn(segment.starts_at) : "")
  )
  const [to, setTo] = useState(held?.ends_at ?? segment?.ends_at ?? "")
  const [note, setNote] = useState(held?.note ?? "")
  const [noWho, setNoWho] = useState(false)

  // Whom a new shift takes over from. A held one is in the schedule itself.
  const now = useOnCallSchedule(from, to, !held && !!from && !!to)
  const segments =
    now.data?.teams.find((t) => t.team.id === team)?.segments ?? []
  const taken = [
    ...new Set(
      segments
        .filter((s) => !part || s.rotation === part.name)
        .map((s) => s.contact?.name ?? "")
        .filter(Boolean)
    ),
  ]

  const save = useMutation({
    mutationFn: async () => {
      const body = {
        team_id: team,
        contact_id: await contactIdOf(who ?? ""),
        rotation_id: part?.id ?? null,
        starts_at: from,
        ends_at: to,
        note,
      }
      return api<OnCallShift>(
        held ? `/api/oncall/shifts/${held.id}/` : "/api/oncall/shifts/",
        { method: held ? "PATCH" : "POST", body: JSON.stringify(body) }
      )
    },
    onSuccess: (shift) => {
      changed()
      toast.success(`Saved the shift of ${shift.contact.name}`)
      onClose()
    },
    onError: (err) => {
      const general = handleApiError(err)
      if (general) toast.error(general)
    },
  })
  const remove = useMutation({
    mutationFn: () =>
      api<void>(`/api/oncall/shifts/${held?.id}/`, { method: "DELETE" }),
    onSuccess: () => {
      changed()
      toast.success("Removed the shift")
      onClose()
    },
    onError: (err) => apiErrorToast(err),
  })

  const title = held
    ? held.is_cover
      ? "Change cover"
      : "Change shift"
    : segment?.contact
      ? `Cover for ${segment.contact.name}`
      : "Add shift"
  const writes = held
    ? "PATCH /api/oncall/shifts/{}/"
    : "POST /api/oncall/shifts/"
  return (
    <>
      <DialogHeader>
        <DialogTitle>{title}</DialogTitle>
        <DialogDescription>
          {held
            ? "What is already over stays as it was."
            : taken.length
              ? `Takes over from ${taken.join(" and ")} for this time.`
              : now.data
                ? "Nobody else is on call at this time."
                : "Goes before the rotation of the team."}
        </DialogDescription>
      </DialogHeader>
      <form
        className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-4"
        onSubmit={(e) => {
          e.preventDefault()
          setNoWho(!who)
          if (who && !save.isPending) save.mutate()
        }}
      >
        <FormCombobox
          label="Team"
          value={team}
          onChange={(v) => {
            if (!v) return
            setTeam(v)
            setOnly(null)
          }}
          disabled={!!held}
          error={fieldErrors.team_id}
          options={teams.map((t) => ({ value: t.id, label: t.name }))}
        />
        {(rotations.length > 1 || part) && (
          <FormCombobox
            label="Rotation"
            value={part?.id ?? null}
            onChange={setOnly}
            noneLabel="All of them"
            placeholder="All of them"
            options={rotations.map((r) => ({ value: r.id, label: r.name }))}
            hint={
              part
                ? `Only at the times when ${part.name} is on.`
                : "All the time between the start and the end."
            }
            error={fieldErrors.rotation_id}
          />
        )}
        <WhoField
          label="Who"
          required
          held={held?.contact}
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
            kind="datetime"
            required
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
        <FormText
          label="Note"
          value={note}
          onChange={setNote}
          error={fieldErrors.note}
          placeholder="Swapped, training, holiday"
        />
        <FormFooter
          writes={writes}
          onCancel={onClose}
          submitting={save.isPending}
          submittingLabel="Saving…"
          submitLabel={held ? "Save" : "Put on call"}
          secondary={
            held &&
            canDo("oncallshift", "delete") && (
              <Button
                type="button"
                variant="ghost"
                className="text-destructive"
                writes="DELETE /api/oncall/shifts/{}/"
                disabled={remove.isPending}
                onClick={() => remove.mutate()}
              >
                <Trash2 className="h-4 w-4" />
                {remove.isPending ? "Removing…" : "Remove"}
              </Button>
            )
          }
        />
      </form>
    </>
  )
}

import { useState } from "react"
import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query"
import { ArrowDown, ArrowUp, Trash2 } from "lucide-react"
import { toast } from "sonner"

import { api } from "@/lib/api"
import type { ContactMini, UserAvatarInfo } from "@/lib/api"
import { pickedUser, useContactOptions } from "@/lib/contact-options"
import { useDateFormat } from "@/lib/datetime"
import { hhmm, useOnCallChanged, useOnCallTime } from "@/lib/oncall"
import type { OnCallReason, OnCallTeam } from "@/lib/oncall"
import { useTimezoneOptions } from "@/lib/use-timezones"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  Field,
  FormCheckbox,
  FormColor,
  FormCombobox,
  FormDate,
  FormFooter,
  FormFromTo,
  FormSelect,
  FormText,
  FormTime,
  useFieldErrors,
} from "@/components/forms"
import { UserAvatar } from "@/components/user-avatar"
import { WhoField, contactIdOf } from "./who"

const EVERY = [
  { value: "1", label: "1 day" },
  { value: "7", label: "1 week" },
  { value: "14", label: "2 weeks" },
  { value: "28", label: "4 weeks" },
]

const PASS_ON = [5, 10, 15, 30, 60]
const passOnOptions = (now: number) => [
  { value: "0", label: "Don't pass it on" },
  ...[...new Set([...PASS_ON, now])]
    .filter(Boolean)
    .sort((a, b) => a - b)
    .map((n) => ({ value: String(n), label: `After ${n} minutes` })),
]

export const turnText = (days: number) =>
  EVERY.find((o) => o.value === String(days))?.label ?? `${days} days`

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

interface Member {
  /** A picked value: a contact, or a person without one yet. */
  value: string
  name: string
  avatar?: UserAvatarInfo | null
  avatarId?: number | string
  gone?: boolean
}

interface Turn {
  starts_at: string
  /** Null when nobody takes over. */
  ends_at: string | null
  /** Places in the rotation. */
  member: number | null
  instead: number | null
  contact: ContactMini | null
  reason: OnCallReason
}

export function TeamDialog({
  team,
  onClose,
}: {
  team: OnCallTeam | null
  onClose: () => void
}) {
  const { today, settings } = useDateFormat()
  const zones = useTimezoneOptions()
  const changed = useOnCallChanged()
  const { contacts, people } = useContactOptions()
  const { fieldErrors, handleApiError } = useFieldErrors()
  const [name, setName] = useState(team?.name ?? "")
  const [color, setColor] = useState(team?.color ?? "#2563eb")
  const [zone, setZone] = useState<string | null>(
    team?.time_zone ?? settings.timezone
  )
  const [fallback, setFallback] = useState<string | null>(
    team?.fallback.id ?? null
  )
  const [passOn, setPassOn] = useState(team?.pass_on_minutes ?? 15)
  const [second, setSecond] = useState<string | null>(team?.second?.id ?? null)
  const [members, setMembers] = useState<Member[]>(
    team?.rotation?.members.map((m) => ({
      value: m.id,
      name: m.name,
      avatar: m.user?.avatar,
      avatarId: m.user?.id ?? m.id,
      gone: m.account_gone,
    })) ?? []
  )
  const [days, setDays] = useState(String(team?.rotation?.turn_days ?? 7))
  const [start, setStart] = useState(team?.rotation?.starts_on ?? today)
  const [time, setTime] = useState(
    hhmm(team?.rotation?.handover_at ?? null) || "08:00"
  )
  const [weekdays, setWeekdays] = useState(team?.hours_days ?? [])
  const [hoursFrom, setHoursFrom] = useState(
    hhmm(team?.hours_from ?? null) || "08:00"
  )
  const [hoursTo, setHoursTo] = useState(
    hhmm(team?.hours_to ?? null) || "18:00"
  )
  const [offHours, setOffHours] = useState(team?.off_hours_alerts ?? "fallback")
  const [tried, setTried] = useState(false)

  const rotation = members.length
    ? { turn_days: Number(days), starts_on: start, handover_at: time }
    : null

  const add = (value: string | null) => {
    if (!value) return
    const user = pickedUser(value)
    // Somebody picked under People who has a contact already is that contact.
    const contact = contacts.find((c) =>
      user === null ? c.id === value : c.user?.id === user
    )
    const person = people.find((p) => p.id === user)
    const next: Member = contact
      ? {
          value: contact.id,
          name: contact.name,
          avatar: contact.user?.avatar,
          avatarId: contact.user?.id ?? contact.id,
        }
      : {
          value,
          name: person?.display_name || person?.username || "",
          avatar: person?.avatar,
          avatarId: person?.id,
        }
    if (!members.some((m) => m.value === next.value))
      setMembers([...members, next])
  }
  const move = (i: number, by: number) => {
    const next = [...members]
    ;[next[i], next[i + by]] = [next[i + by], next[i]]
    setMembers(next)
  }

  const save = useMutation({
    mutationFn: async () => {
      // One after the other: two of them could make the same contact.
      const ids: string[] = []
      for (const m of members) ids.push(await contactIdOf(m.value))
      const body = {
        name: name.trim(),
        color,
        time_zone: zone,
        fallback_id: await contactIdOf(fallback ?? ""),
        pass_on_minutes: passOn,
        second_id: second && (await contactIdOf(second)),
        rotation: rotation && { ...rotation, member_ids: ids },
        hours_days: weekdays,
        hours_from: weekdays.length ? hoursFrom : null,
        hours_to: weekdays.length ? hoursTo : null,
        off_hours_alerts: offHours,
      }
      return api<OnCallTeam>(
        team ? `/api/oncall/teams/${team.id}/` : "/api/oncall/teams/",
        { method: team ? "PATCH" : "POST", body: JSON.stringify(body) }
      )
    },
    onSuccess: (saved) => {
      changed()
      toast.success(`Saved ${saved.name}`)
      onClose()
    },
    onError: (err) => {
      const general = handleApiError(err)
      if (general) toast.error(general)
    },
  })
  const missing = {
    name: !name.trim(),
    fallback: !fallback,
    zone: !zone,
    start: !!rotation && !start,
    time: !!rotation && !time,
  }
  const need = (field: keyof typeof missing, text: string) =>
    tried && missing[field] ? text : undefined

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent size="2xl">
        <DialogHeader>
          <DialogTitle>
            {team ? `Edit ${team.name}` : "New on-call team"}
          </DialogTitle>
          <DialogDescription>
            A handover stays at the same local time when the clocks change.
          </DialogDescription>
        </DialogHeader>
        <form
          className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-4"
          onSubmit={(e) => {
            e.preventDefault()
            setTried(true)
            if (Object.values(missing).some(Boolean) || save.isPending) return
            save.mutate()
          }}
        >
          <div className="grid gap-4 sm:grid-cols-2">
            <FormText
              label="Name"
              required
              value={name}
              onChange={setName}
              placeholder="Network"
              error={fieldErrors.name || need("name", "Fill in a name.")}
            />
            <FormColor
              label="Color"
              value={color}
              onChange={setColor}
              allowEmpty={false}
              error={fieldErrors.color}
            />
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <WhoField
              label="If nobody is on call"
              required
              held={team?.fallback}
              value={fallback}
              onChange={setFallback}
              placeholder="Pick a contact"
              hint="Whom to contact when a shift is empty."
              error={
                fieldErrors.fallback_id || need("fallback", "Pick a contact.")
              }
            />
            <FormCombobox
              label="Time zone"
              required
              value={zone}
              onChange={setZone}
              options={zones}
              error={fieldErrors.time_zone || need("zone", "Pick a time zone.")}
            />
          </div>
          <Field
            label="Rotation"
            group
            error={fieldErrors.rotation || fieldErrors.user_id}
            hint={
              members.length
                ? undefined
                : "Leave empty for a team that only plans single shifts."
            }
          >
            <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-2">
              {members.map((m, i) => (
                <div
                  key={m.value}
                  className="flex items-center gap-2 rounded-md border border-border py-1 pr-1 pl-2"
                >
                  <span className="num w-4 text-xs text-muted-foreground">
                    {i + 1}
                  </span>
                  <UserAvatar
                    name={m.name}
                    avatar={m.avatar}
                    id={m.avatarId}
                    size="sm"
                  />
                  <span className="mr-auto min-w-0 truncate">
                    {m.name}
                    {m.gone && (
                      <span className="text-destructive">
                        {" "}
                        (account no longer active)
                      </span>
                    )}
                  </span>
                  <Button
                    type="button"
                    size="icon-sm"
                    variant="ghost"
                    aria-label={`Move ${m.name} up`}
                    disabled={!i}
                    onClick={() => move(i, -1)}
                  >
                    <ArrowUp className="h-4 w-4" />
                  </Button>
                  <Button
                    type="button"
                    size="icon-sm"
                    variant="ghost"
                    aria-label={`Move ${m.name} down`}
                    disabled={i === members.length - 1}
                    onClick={() => move(i, 1)}
                  >
                    <ArrowDown className="h-4 w-4" />
                  </Button>
                  <Button
                    type="button"
                    size="icon-sm"
                    variant="ghost"
                    aria-label={`Remove ${m.name}`}
                    onClick={() => setMembers(members.filter((x) => x !== m))}
                  >
                    <Trash2 className="h-4 w-4" />
                  </Button>
                </div>
              ))}
              <WhoField
                label="Add a person"
                labelHidden
                value={null}
                onChange={add}
                without={members.map((m) => m.value)}
                placeholder="Add a contact or person"
              />
            </div>
          </Field>
          {rotation && (
            <>
              <div className="grid gap-4 sm:grid-cols-3">
                <FormSelect
                  label="Each turn lasts"
                  value={days}
                  onChange={(v) => v && setDays(v)}
                  options={
                    EVERY.some((o) => o.value === days)
                      ? EVERY
                      : [
                          ...EVERY,
                          { value: days, label: turnText(Number(days)) },
                        ]
                  }
                />
                <FormDate
                  label="First turn starts"
                  value={start}
                  onChange={setStart}
                  clearable={false}
                  error={need("start", "Fill in the first day.")}
                />
                <FormTime
                  label="Handover at"
                  value={time}
                  onChange={setTime}
                  clearable={false}
                  error={need("time", "Fill in a time.")}
                />
              </div>
              <ComingTurns
                members={members}
                body={{ ...rotation, time_zone: zone }}
              />
            </>
          )}
          <div className="grid gap-3 border-t border-border pt-4">
            <FormCheckbox
              label="Only on call at certain hours"
              checked={weekdays.length > 0}
              onChange={(v) => setWeekdays(v ? [0, 1, 2, 3, 4] : [])}
            />
            {weekdays.length > 0 && (
              <div className="grid gap-4 pl-6">
                <Field label="Days" group error={fieldErrors.hours_days}>
                  <div className="flex flex-wrap gap-x-4 gap-y-2">
                    {WEEKDAYS.map((d, i) => (
                      <FormCheckbox
                        key={d}
                        label={d}
                        checked={weekdays.includes(i)}
                        onChange={(v) =>
                          setWeekdays(
                            v
                              ? [...weekdays, i].sort()
                              : weekdays.filter((x) => x !== i)
                          )
                        }
                      />
                    ))}
                  </div>
                </Field>
                <div className="grid gap-4 sm:grid-cols-2">
                  <FormFromTo
                    kind="time"
                    overnight
                    required
                    from={hoursFrom}
                    to={hoursTo}
                    onChange={(a, b) => {
                      setHoursFrom(a)
                      setHoursTo(b)
                    }}
                    toInfo="A time at or before the start is on the next day."
                    fromError={fieldErrors.hours_from}
                    toError={fieldErrors.hours_to}
                  />
                </div>
                <FormSelect
                  label="Alerts at other times"
                  hint="For channels that mail this team."
                  value={offHours}
                  onChange={(v) =>
                    setOffHours(v === "wait" ? "wait" : "fallback")
                  }
                  options={[
                    { value: "fallback", label: "Go to the fallback contact" },
                    { value: "wait", label: "Wait until the hours begin" },
                  ]}
                  error={fieldErrors.off_hours_alerts}
                />
              </div>
            )}
          </div>
          <div className="grid gap-4 border-t border-border pt-4 sm:grid-cols-2">
            <FormSelect
              label="If nobody acknowledges an alert"
              value={String(passOn)}
              onChange={(v) => v && setPassOn(Number(v))}
              options={passOnOptions(passOn)}
              info="For channels that mail this team. The alert goes to the second person, and after the same time to the fallback contact."
              error={fieldErrors.pass_on_minutes}
            />
            {passOn > 0 && (
              <WhoField
                label="Second person"
                held={team?.second}
                value={second}
                onChange={setSecond}
                placeholder="Next in the rotation"
                error={fieldErrors.second_id}
              />
            )}
          </div>
          <FormFooter
            writes={
              team ? "PATCH /api/oncall/teams/{}/" : "POST /api/oncall/teams/"
            }
            onCancel={onClose}
            submitting={save.isPending}
            submitLabel="Save team"
          />
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** What the server makes of a rotation that is not saved yet. */
function ComingTurns({
  members,
  body,
}: {
  members: Member[]
  body: {
    turn_days: number
    starts_on: string
    handover_at: string
    time_zone: string | null
  }
}) {
  const at = useOnCallTime()
  const send = {
    ...body,
    member_ids: members.map((m) =>
      pickedUser(m.value) === null ? m.value : null
    ),
  }
  const q = useQuery({
    queryKey: ["oncall", "preview", send],
    queryFn: () =>
      api<{ turns: Turn[] }>("/api/oncall/teams/preview/", {
        method: "POST",
        body: JSON.stringify(send),
      }),
    enabled: !!(body.starts_on && body.handover_at && body.time_zone),
    placeholderData: keepPreviousData,
    retry: false,
  })
  const nameOf = (place: number | null) =>
    place === null ? undefined : members.at(place)?.name
  if (!q.data) return null
  return (
    <Field label="Coming turns" group>
      <ol className="grid gap-1 rounded-md bg-muted/40 p-3 text-[13px]">
        {q.data.turns.map((t) => {
          const who = nameOf(t.member) ?? t.contact?.name
          const instead = nameOf(t.instead)
          return (
            <li
              key={t.starts_at}
              className="flex flex-wrap justify-between gap-x-4"
            >
              <span>
                <span
                  className={
                    who ? "font-medium" : "font-medium text-destructive"
                  }
                >
                  {who ?? "Nobody"}
                </span>
                {instead && (
                  <span className="text-muted-foreground">
                    {" "}
                    ({instead}{" "}
                    {t.reason === "away" ? "is away" : "has no active account"})
                  </span>
                )}
              </span>
              <span className="num text-muted-foreground">
                {t.ends_at ? `until ${at(t.ends_at)}` : "no handover"}
              </span>
            </li>
          )
        })}
      </ol>
    </Field>
  )
}

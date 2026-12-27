import type { ReactNode } from "react"
import { keepPreviousData, useQuery } from "@tanstack/react-query"
import { ArrowDown, ArrowUp, Plus, Trash2 } from "lucide-react"

import { api } from "@/lib/api"
import type { ContactMini, UserAvatarInfo } from "@/lib/api"
import { pickedUser, useContactOptions } from "@/lib/contact-options"
import { hhmm, useOnCallTime } from "@/lib/oncall"
import type { OnCallReason, OnCallRotation, OnCallTeam } from "@/lib/oncall"
import { Button } from "@/components/ui/button"
import {
  Field,
  FormDate,
  FormSelect,
  FormText,
  FormTime,
} from "@/components/forms"
import { UserAvatar } from "@/components/user-avatar"
import { HoursFields } from "./hours-fields"
import type { Hours } from "./hours-fields"
import { WhoField, contactIdOf } from "./who"

const EVERY = [
  { value: "1", label: "1 day" },
  { value: "7", label: "1 week" },
  { value: "14", label: "2 weeks" },
  { value: "28", label: "4 weeks" },
]

export const turnText = (days: number) =>
  EVERY.find((o) => o.value === String(days))?.label ?? `${days} days`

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

/** A rotation while its team is open in the form. */
export interface RotationDraft {
  key: string
  /** Of one that is saved. */
  id?: string
  name: string
  members: Member[]
  days: string
  start: string
  time: string
  hours: Hours
}

const OFFICE = { from: "08:00", to: "18:00" }

export const newRotation = (start: string): RotationDraft => ({
  key: crypto.randomUUID(),
  name: "",
  members: [],
  days: "7",
  start,
  time: "08:00",
  hours: { days: [], ...OFFICE },
})

const draftOf = (r: OnCallRotation): RotationDraft => ({
  key: r.id,
  id: r.id,
  name: r.name,
  members: r.members.map((m) => ({
    value: m.id,
    name: m.name,
    avatar: m.user?.avatar,
    avatarId: m.user?.id ?? m.id,
    gone: m.account_gone,
  })),
  days: String(r.turn_days),
  start: r.starts_on,
  time: hhmm(r.handover_at),
  hours: {
    days: r.hours_days,
    from: hhmm(r.hours_from) || OFFICE.from,
    to: hhmm(r.hours_to) || OFFICE.to,
  },
})

/** The rotations of the team, or an empty one to fill in. */
export const draftsOf = (team: OnCallTeam | null, today: string) =>
  team?.rotations.length ? team.rotations.map(draftOf) : [newRotation(today)]

/** What is still to be filled in. A team can do without a rotation, so a
 * single one may stay empty. */
export const incomplete = (rows: RotationDraft[]) =>
  rows.some((r) =>
    rows.length === 1
      ? r.members.length > 0 && !(r.start && r.time)
      : !(r.name.trim() && r.members.length && r.start && r.time)
  )

/** What is saved. Somebody without a contact gets one here. */
export async function bodyOf(rows: RotationDraft[]) {
  const out = []
  for (const r of rows.filter((x) => x.members.length)) {
    // One after the other: two of them could make the same contact.
    const ids: string[] = []
    for (const m of r.members) ids.push(await contactIdOf(m.value))
    out.push({
      ...(r.id ? { id: r.id } : {}),
      name: r.name.trim(),
      member_ids: ids,
      turn_days: Number(r.days),
      starts_on: r.start,
      handover_at: r.time,
      hours_days: r.hours.days,
      hours_from: r.hours.days.length ? r.hours.from : null,
      hours_to: r.hours.days.length ? r.hours.to : null,
    })
  }
  return out
}

const ALL_DAYS = [0, 1, 2, 3, 4, 5, 6]

/** One more. The second one makes it day and night, to start from. */
function oneMore(rows: RotationDraft[], today: string): RotationDraft[] {
  const [one] = rows
  if (rows.length > 1 || one.name || one.hours.days.length)
    return [...rows, newRotation(one.start || today)]
  return [
    {
      ...one,
      name: "Day",
      hours: { days: ALL_DAYS, from: "08:00", to: "20:00" },
    },
    {
      ...newRotation(one.start || today),
      name: "Night",
      days: one.days,
      time: one.time,
      hours: { days: ALL_DAYS, from: "20:00", to: "08:00" },
    },
  ]
}

/** The rotations of a team: one, or several at their own hours. */
export function RotationsField({
  value,
  onChange,
  zone,
  holidays,
  today,
  tried,
  error,
}: {
  value: RotationDraft[]
  onChange: (rows: RotationDraft[]) => void
  zone: string | null
  holidays: boolean
  today: string
  /** Show what is missing. */
  tried: boolean
  error?: string
}) {
  const several = value.length > 1
  const put = (i: number, row: RotationDraft) =>
    onChange(value.map((r, n) => (n === i ? row : r)))
  const drop = (i: number) => {
    const rest = value.filter((_, n) => n !== i)
    // The last one is on always again, and needs no name.
    onChange(
      rest.length > 1
        ? rest
        : rest.map((r) => ({
            ...r,
            name: "",
            hours: { ...r.hours, days: [] },
          }))
    )
  }
  const up = (i: number) => {
    const next = [...value]
    ;[next[i - 1], next[i]] = [next[i], next[i - 1]]
    onChange(next)
  }
  return (
    <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-4">
      {value.map((r, i) => (
        <RotationFields
          key={r.key}
          value={r}
          onChange={(row) => put(i, row)}
          several={several}
          zone={zone}
          holidays={holidays}
          tried={tried}
          error={several ? undefined : error}
          actions={
            several && (
              <>
                {i > 0 && (
                  <Button
                    type="button"
                    size="icon-sm"
                    variant="ghost"
                    aria-label={`Move rotation ${r.name || i + 1} up`}
                    onClick={() => up(i)}
                  >
                    <ArrowUp className="h-4 w-4" />
                  </Button>
                )}
                <Button
                  type="button"
                  size="icon-sm"
                  variant="ghost"
                  aria-label={`Remove rotation ${r.name || i + 1}`}
                  onClick={() => drop(i)}
                >
                  <Trash2 className="h-4 w-4" />
                </Button>
              </>
            )
          }
        />
      ))}
      {several && error && (
        <p className="text-xs text-destructive" data-field-error>
          {error}
        </p>
      )}
      {(several || value[0].members.length > 0) && value.length < 10 && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => onChange(oneMore(value, today))}
          >
            <Plus className="h-3.5 w-3.5" /> Add another rotation
          </Button>
          <span className="text-xs text-muted-foreground">
            {several
              ? "When two are on at the same time, the upper one counts."
              : "Such as one for the day and one for the night."}
          </span>
        </div>
      )}
    </div>
  )
}

function RotationFields({
  value,
  onChange,
  several,
  zone,
  holidays,
  tried,
  error,
  actions,
}: {
  value: RotationDraft
  onChange: (row: RotationDraft) => void
  several: boolean
  zone: string | null
  holidays: boolean
  tried: boolean
  error?: string
  actions: ReactNode
}) {
  const { contacts, people } = useContactOptions()
  const set = (part: Partial<RotationDraft>) => onChange({ ...value, ...part })

  const add = (picked: string | null) => {
    if (!picked) return
    const user = pickedUser(picked)
    // Somebody picked under People who has a contact already is that contact.
    const contact = contacts.find((c) =>
      user === null ? c.id === picked : c.user?.id === user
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
          value: picked,
          name: person?.display_name || person?.username || "",
          avatar: person?.avatar,
          avatarId: person?.id,
        }
    if (!value.members.some((m) => m.value === next.value))
      set({ members: [...value.members, next] })
  }
  const move = (i: number, by: number) => {
    const next = [...value.members]
    ;[next[i], next[i + by]] = [next[i + by], next[i]]
    set({ members: next })
  }

  const persons = (
    <Field
      label={several ? "People" : "Rotation"}
      group
      required={several}
      error={
        error ||
        (several && tried && !value.members.length
          ? "Add at least one person."
          : undefined)
      }
      hint={
        several || value.members.length
          ? undefined
          : "Leave empty for a team that only plans single shifts."
      }
    >
      <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-2">
        {value.members.map((m, i) => (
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
              disabled={i === value.members.length - 1}
              onClick={() => move(i, 1)}
            >
              <ArrowDown className="h-4 w-4" />
            </Button>
            <Button
              type="button"
              size="icon-sm"
              variant="ghost"
              aria-label={`Remove ${m.name}`}
              onClick={() =>
                set({ members: value.members.filter((x) => x !== m) })
              }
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
          without={value.members.map((m) => m.value)}
          placeholder="Add a contact or person"
        />
      </div>
    </Field>
  )
  const rest = value.members.length > 0 && (
    <>
      <div className="grid gap-4 sm:grid-cols-3">
        <FormSelect
          label="Each turn lasts"
          value={value.days}
          onChange={(v) => v && set({ days: v })}
          options={
            EVERY.some((o) => o.value === value.days)
              ? EVERY
              : [
                  ...EVERY,
                  {
                    value: value.days,
                    label: turnText(Number(value.days)),
                  },
                ]
          }
        />
        <FormDate
          label="First turn starts"
          value={value.start}
          onChange={(start) => set({ start })}
          clearable={false}
          error={tried && !value.start ? "Fill in the first day." : undefined}
        />
        <FormTime
          label="Handover at"
          value={value.time}
          onChange={(time) => set({ time })}
          clearable={false}
          error={tried && !value.time ? "Fill in a time." : undefined}
        />
      </div>
      <ComingTurns
        members={value.members}
        body={{
          turn_days: Number(value.days),
          starts_on: value.start,
          handover_at: value.time,
          time_zone: zone,
        }}
      />
    </>
  )
  const hours = (
    <HoursFields
      label="Only at certain hours"
      value={value.hours}
      holidays={holidays}
      onChange={(next) => set({ hours: next })}
    />
  )
  if (!several)
    return (
      <>
        {persons}
        {rest}
        {value.hours.days.length > 0 && hours}
      </>
    )
  return (
    <div
      role="group"
      aria-label={`Rotation ${value.name}`.trim()}
      className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-4 rounded-md border border-border p-3"
    >
      <div className="flex items-end gap-1">
        <div className="min-w-0 flex-1">
          <FormText
            label="Name of the rotation"
            required
            value={value.name}
            onChange={(name) => set({ name: name.slice(0, 32) })}
            placeholder="Night"
            error={tried && !value.name.trim() ? "Fill in a name." : undefined}
          />
        </div>
        {actions}
      </div>
      {hours}
      {persons}
      {rest}
    </div>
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

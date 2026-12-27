import { useQuery, useQueryClient } from "@tanstack/react-query"
import { useCallback } from "react"

import { api } from "@/lib/api"
import type { ContactMini } from "@/lib/api"
import { useDateFormat } from "@/lib/datetime"
import { useMe } from "@/lib/use-me"

// On-call (#245). Who is on call is worked out by the server only
// (oncall/engine.py); these pages show what it says.

/** A deleted contact in the past has only the name that was written down. */
export type OnCallPerson = Omit<ContactMini, "id"> & { id: string | null }

export interface OnCallTeamMini {
  id: string
  name: string
  color: string
  time_zone: string
  /** Danbyte only reads a schedule that is kept in PagerDuty. */
  schedule_from: "danbyte" | "pagerduty"
  rotations: { id: string; name: string }[]
}

export interface OnCallRotation {
  id: string
  /** Empty when the team has only one. */
  name: string
  members: (ContactMini & { account_gone: boolean })[]
  turn_days: number
  /** The first person's first day, `YYYY-MM-DD`. */
  starts_on: string
  /** In the team's zone. */
  handover_at: string
  /** When it is on, as `hours_days` of the team. */
  hours_days: number[]
  hours_from: string | null
  hours_to: string | null
}

export interface OnCallTeam extends Omit<OnCallTeamMini, "rotations"> {
  description: string
  fallback: ContactMini
  /** The first one that is on at a time counts. */
  rotations: OnCallRotation[]
  /** 0 is Monday, 7 a public holiday; empty is day and night. */
  hours_days: number[]
  hours_from: string | null
  hours_to: string | null
  /** Its days are holidays, not weekdays. */
  holiday_calendar: { id: string; name: string } | null
  /** What happens with an alert outside the hours. */
  off_hours_alerts: "fallback" | "wait"
  /** Until an alert nobody acknowledged goes to the next person; 0 is never. */
  pass_on_minutes: number
  /** Who gets it then; null is the next person of the rotation. */
  second: ContactMini | null
  pagerduty_channel: { id: string; name: string } | null
  pagerduty_schedule: string
  pagerduty_schedule_name: string
  /** When it was read last; null when never. */
  pagerduty_synced_at: string | null
  /** Why it could not be read the last time. */
  pagerduty_error: string
}

export interface OnCallShift {
  id: string
  team: OnCallTeamMini
  contact: ContactMini
  starts_at: string
  ends_at: string
  is_cover: boolean
  /** Only while this rotation is on; null is all the time. */
  rotation_id: string | null
  note: string
}

export interface OnCallAbsence {
  id: string
  contact: ContactMini
  cover: ContactMini | null
  starts_at: string
  ends_at: string
}

export type OnCallReason = "" | "away" | "account"

export interface OnCallSegment {
  starts_at: string
  /** Null when nothing is planned to change. */
  ends_at: string | null
  /** `none`: nobody, though somebody should be. `off`: outside the hours. */
  source: "rotation" | "shift" | "cover" | "none" | "off"
  reason: OnCallReason
  contact: OnCallPerson | null
  /** Whose turn it was. */
  instead: OnCallPerson | null
  shift_id: string | null
  /** The name of the rotation it is a part of, or empty. */
  rotation: string
}

export interface OnCallSchedule {
  teams: {
    team: OnCallTeamMini
    fallback: ContactMini
    segments: OnCallSegment[]
  }[]
}

export interface OnCallNow {
  team: OnCallTeamMini
  state: "on" | "nobody" | "off"
  contact: ContactMini | null
  instead: ContactMini | null
  source: OnCallSegment["source"]
  reason: OnCallReason
  rotation: string
  starts_at: string
  /** Null when nothing is planned to change. */
  ends_at: string | null
  fallback: ContactMini
  use_fallback: boolean
  /** Why a schedule kept in PagerDuty could not be read, or empty. */
  outdated: string
  /** When it was read last; null when never. */
  outdated_since: string | null
  next: { contact: ContactMini | null; starts_at: string } | null
}

export interface OnCallCurrent {
  active: boolean
  badge: { show: boolean; hide_inactive: boolean }
  teams: OnCallNow[]
}

const MINUTE = 60_000

/** Asks again every minute, and right after the next handover. */
export function untilNextAsk(data: OnCallCurrent | undefined, now: number) {
  const ends = (data?.teams ?? [])
    .map((t) => (t.ends_at ? Date.parse(t.ends_at) - now + 500 : MINUTE))
    .filter((ms) => ms > 0)
  return Math.max(1000, Math.min(MINUTE, ...ends))
}

export function useOnCallNow() {
  const { canDo } = useMe()
  return useQuery({
    queryKey: ["oncall", "current"],
    queryFn: () => api<OnCallCurrent>("/api/oncall/current/"),
    enabled: canDo("oncallteam", "view"),
    refetchInterval: (q) => untilNextAsk(q.state.data, Date.now()),
    retry: false,
  })
}

/** Who was, is and will be on call between two moments. */
export function useOnCallSchedule(start: string, end: string, enabled = true) {
  return useQuery({
    queryKey: ["oncall", "schedule", start, end],
    queryFn: () =>
      api<OnCallSchedule>(
        `/api/oncall/schedule/?${new URLSearchParams({ start, end })}`
      ),
    enabled: enabled && start < end,
    refetchInterval: MINUTE,
  })
}

/** Any change may move turns everywhere, so all of it is read again. */
export function useOnCallChanged() {
  const qc = useQueryClient()
  return useCallback(
    () => void qc.invalidateQueries({ queryKey: ["oncall"] }),
    [qc]
  )
}

/** "Mon 2026-01-05 08:00", in the date format of the reader. */
export function useOnCallTime() {
  const { formatCustom, formatDateTime } = useDateFormat()
  return (at: string) =>
    `${formatCustom(at, { weekday: "short" })} ${formatDateTime(at)}`
}

export const endOf = (s: { ends_at: string | null }) =>
  s.ends_at ? Date.parse(s.ends_at) : Infinity

export const hhmm = (time: string | null) => time?.slice(0, 5) ?? ""

/** Why somebody other than expected, or nobody, is on call. */
export function whyText(s: {
  source: OnCallSegment["source"]
  reason: OnCallReason
  contact: { name: string } | null
  instead: { name: string } | null
}): string {
  if (!s.instead) return ""
  if (!s.contact)
    return s.reason === "away"
      ? `It is the turn of ${s.instead.name}, who is away.`
      : `It is the turn of ${s.instead.name}, whose account is no longer active.`
  return s.reason === "away"
    ? `Takes the turn of ${s.instead.name}, who is away.`
    : `Covers ${s.instead.name}.`
}

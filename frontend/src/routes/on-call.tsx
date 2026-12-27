import { useMemo, useState } from "react"
import { createFileRoute } from "@tanstack/react-router"
import { useMutation, useQuery } from "@tanstack/react-query"
import {
  ChevronLeft,
  ChevronRight,
  Plane,
  Plus,
  TriangleAlert,
} from "lucide-react"
import { toast } from "sonner"

import { api } from "@/lib/api"
import { apiAll } from "@/lib/api-all"
import { apiErrorToast } from "@/lib/api-toast"
import { dayStart } from "@/lib/date-input"
import { addDays, isIsoDate, useDateFormat } from "@/lib/datetime"
import {
  endOf,
  hhmm,
  useOnCallChanged,
  useOnCallNow,
  useOnCallSchedule,
  useOnCallTime,
  whyText,
} from "@/lib/oncall"
import type { OnCallNow, OnCallTeam, OnCallTeamMini } from "@/lib/oncall"
import { usePageTitle } from "@/lib/page-title"
import { useMe } from "@/lib/use-me"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { SimpleTable } from "@/components/ui/simple-table"
import { ColorBadge } from "@/components/cells/color-badge"
import { ConfirmDialog } from "@/components/confirm-dialog"
import { EmptyState } from "@/components/empty-state"
import { Loading } from "@/components/loading"
import { QueryError } from "@/components/query-error"
import { RowActions } from "@/components/row-actions"
import { SegmentedTabs } from "@/components/segmented-tabs"
import { AwayDialog } from "@/components/oncall/away-dialog"
import { CalendarLinkButton } from "@/components/oncall/calendar-link"
import { ShiftDialog } from "@/components/oncall/shift-dialog"
import type { ShiftDraft } from "@/components/oncall/shift-dialog"
import { OnCallReport, usual } from "@/components/oncall/report"
import { OnCallStrip } from "@/components/oncall/strip"
import { WEEKDAYS } from "@/components/oncall/hours-fields"
import { turnText } from "@/components/oncall/rotation-fields"
import { TeamDialog } from "@/components/oncall/team-dialog"
import { TestMailButton } from "@/components/oncall/test-mail"
import { Reach, WhoAvatar } from "@/components/oncall/who"
import {
  CalendarMonth,
  iso,
  isoWeek,
  monthCells,
} from "@/components/planning/calendar-month"

type Tab = "schedule" | "teams" | "report"
type View = "month" | "week"

const isDay = (v: unknown): v is string => typeof v === "string" && isIsoDate(v)

export const Route = createFileRoute("/on-call")({
  validateSearch: (
    s: Record<string, unknown>
  ): {
    tab?: "teams" | "report"
    view?: "week"
    day?: string
    from?: string
    to?: string
  } => ({
    ...(s.tab === "teams" || s.tab === "report" ? { tab: s.tab } : {}),
    ...(s.view === "week" ? { view: "week" as const } : {}),
    ...(isDay(s.day) ? { day: s.day } : {}),
    ...(isDay(s.from) && isDay(s.to) ? { from: s.from, to: s.to } : {}),
  }),
  component: OnCallPage,
})

const TABS: { value: Tab; label: string }[] = [
  { value: "schedule", label: "Schedule" },
  { value: "teams", label: "Teams" },
  { value: "report", label: "Report" },
]
const VIEWS: { value: View; label: string }[] = [
  { value: "month", label: "Month" },
  { value: "week", label: "Week" },
]

function OnCallPage() {
  usePageTitle("On-call")
  const { tab = "schedule", from, to } = Route.useSearch()
  const { today } = useDateFormat()
  const navigate = Route.useNavigate()
  const { canDo } = useMe()
  const now = useOnCallNow()
  const [draft, setDraft] = useState<ShiftDraft | null>(null)
  const [team, setTeam] = useState<OnCallTeam | null | undefined>()
  const [away, setAway] = useState(false)
  const teams = now.data?.teams.map((t) => t.team) ?? []
  /** Whose shifts are planned here. */
  const ours = teams.filter((t) => t.schedule_from === "danbyte")
  const newTeam = canDo("oncallteam", "add") && (
    <Button
      size="sm"
      writes="POST /api/oncall/teams/"
      onClick={() => setTeam(null)}
    >
      <Plus className="h-3.5 w-3.5" /> New team
    </Button>
  )
  return (
    <div className="flex h-full min-w-0 flex-1 flex-col">
      <header className="flex min-h-14 shrink-0 flex-wrap items-center gap-x-3 gap-y-2 border-b border-border px-4 py-2 lg:px-6">
        <h1 className="text-base font-semibold">On-call</h1>
        <SegmentedTabs<Tab>
          label="On-call views"
          value={tab}
          onValueChange={(v) =>
            void navigate({ search: v === "schedule" ? {} : { tab: v } })
          }
          items={TABS}
        />
        <div className="ml-auto flex items-center gap-2">
          {tab === "schedule" && teams.length > 0 && (
            <>
              {canDo("oncallabsence", "view") && (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => setAway(true)}
                >
                  <Plane className="h-3.5 w-3.5" /> Time away
                </Button>
              )}
              {canDo("oncallshift", "add") && ours.length > 0 && (
                <Button
                  size="sm"
                  writes="POST /api/oncall/shifts/"
                  onClick={() => setDraft({})}
                >
                  <Plus className="h-3.5 w-3.5" /> Add shift
                </Button>
              )}
            </>
          )}
          {tab === "teams" && newTeam}
        </div>
      </header>
      <div className="min-h-0 flex-1 overflow-auto p-4 lg:p-6">
        {now.isError ? (
          <QueryError error={now.error} />
        ) : !now.data ? (
          <Loading />
        ) : !teams.length ? (
          <EmptyState title="No on-call teams yet.">
            <p>
              A team is a group in which one person at a time can be reached.
            </p>
            <div className="mt-3">{tab === "schedule" && newTeam}</div>
          </EmptyState>
        ) : tab === "report" ? (
          <OnCallReport
            period={from && to ? { from, to } : usual(today)}
            onPeriod={(p) =>
              void navigate({ search: { tab: "report", ...p }, replace: true })
            }
          />
        ) : tab === "teams" ? (
          <Teams now={now.data.teams} onEdit={setTeam} />
        ) : (
          <Schedule now={now.data.teams} onPick={setDraft} />
        )}
      </div>
      {draft && (
        <ShiftDialog
          draft={draft}
          teams={ours}
          onClose={() => setDraft(null)}
        />
      )}
      {team !== undefined && (
        <TeamDialog team={team} onClose={() => setTeam(undefined)} />
      )}
      {away && <AwayDialog onClose={() => setAway(false)} />}
    </div>
  )
}

const day = (d: string) => new Date(`${d}T00:00:00`)
const mondayOf = (d: string) => addDays(d, -((day(d).getDay() + 6) % 7))

/** Days ahead in which empty shifts are listed. */
const GAPS_WITHIN = 28
/** How many of them. */
const GAPS_SHOWN = 5

function Schedule({
  now,
  onPick,
}: {
  now: OnCallNow[]
  onPick: (d: ShiftDraft) => void
}) {
  const { canDo } = useMe()
  const { today, formatDate, settings } = useDateFormat()
  const { view = "month", day: at = today } = Route.useSearch()
  const navigate = Route.useNavigate()
  const when = useOnCallTime()
  const zone = settings.timezone
  const [y, m] = at.split("-").map(Number)
  const days = useMemo(
    () =>
      view === "week"
        ? Array.from({ length: 7 }, (_, i) => day(addDays(mondayOf(at), i)))
        : monthCells(y, m - 1),
    [view, at, y, m]
  )
  const from = dayStart(iso(days[0]), zone)
  const to = dayStart(addDays(iso(days[days.length - 1]), 1), zone)
  const shown = useOnCallSchedule(from, to)
  const ahead = useOnCallSchedule(
    dayStart(today, zone),
    dayStart(addDays(today, GAPS_WITHIN), zone)
  )
  const until = Date.parse(dayStart(addDays(today, GAPS_WITHIN), zone))
  const gaps = (ahead.data?.teams ?? []).flatMap((t) =>
    t.segments
      .filter(
        (s) =>
          s.source === "none" &&
          endOf(s) > Date.now() &&
          Date.parse(s.starts_at) < until
      )
      .map((segment) => ({ ...t, segment }))
  )
  const canAdd = canDo("oncallshift", "add")
  const canChange = canDo("oncallshift", "change")
  const go = (to_: { view?: View; day?: string }) => {
    const next = { view, day: at, ...to_ }
    void navigate({
      search: {
        ...(next.view === "week" ? { view: "week" as const } : {}),
        ...(next.day === today ? {} : { day: next.day }),
      },
    })
  }
  const step = (by: number) =>
    go({
      day:
        view === "week" ? addDays(at, 7 * by) : iso(new Date(y, m - 1 + by, 1)),
    })
  return (
    <div className="space-y-5">
      <section
        aria-label="On call now"
        className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4"
      >
        {now.map((t) => (
          <NowCard key={t.team.id} now={t} />
        ))}
      </section>

      {gaps.length > 0 && (
        <section
          aria-label="Empty shifts"
          className="divide-y divide-border rounded-lg border border-destructive/40"
        >
          {gaps.slice(0, GAPS_SHOWN).map(({ team, fallback, segment }) => (
            <div
              key={team.id + segment.starts_at}
              className="flex flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2 text-[13px]"
            >
              <TriangleAlert className="h-4 w-4 shrink-0 text-destructive" />
              <ColorBadge
                name={`${team.name} ${segment.rotation}`.trim()}
                color={team.color}
              />
              <span className="min-w-0 flex-1 basis-64">
                {Date.parse(segment.starts_at) <= Date.now()
                  ? "Nobody is on call now"
                  : `Nobody is on call from ${when(segment.starts_at)}`}
                {segment.ends_at
                  ? ` until ${when(segment.ends_at)}.`
                  : ", and nothing is planned after."}{" "}
                {whyText(segment)} Contact {fallback.name}.
              </span>
              {canAdd && team.schedule_from === "danbyte" && (
                <Button
                  size="sm"
                  variant="outline"
                  writes="POST /api/oncall/shifts/"
                  onClick={() => onPick({ team, segment })}
                >
                  Fill it
                </Button>
              )}
            </div>
          ))}
          {gaps.length > GAPS_SHOWN && (
            <p className="px-3 py-2 text-[13px] text-muted-foreground">
              And {gaps.length - GAPS_SHOWN} more.
            </p>
          )}
        </section>
      )}

      <section>
        <div className="mb-2 flex flex-wrap items-center gap-x-2 gap-y-1">
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label="Previous"
            onClick={() => step(-1)}
          >
            <ChevronLeft className="h-4 w-4" />
          </Button>
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label="Next"
            onClick={() => step(1)}
          >
            <ChevronRight className="h-4 w-4" />
          </Button>
          <span className="text-sm font-medium">
            {view === "week"
              ? `W${isoWeek(days[3])}, ${formatDate(iso(days[0]))} to ${formatDate(iso(days[6]))}`
              : new Intl.DateTimeFormat("en-GB", {
                  month: "long",
                  year: "numeric",
                }).format(new Date(y, m - 1, 1))}
          </span>
          <Button
            size="sm"
            variant="ghost"
            className="text-muted-foreground"
            onClick={() => go({ day: today })}
          >
            Today
          </Button>
          <SegmentedTabs<View>
            className="ml-auto"
            label="Calendar view"
            value={view}
            onValueChange={(v) => go({ view: v })}
            items={VIEWS}
          />
        </div>
        {shown.isError && <QueryError error={shown.error} />}
        {shown.isPending ? (
          <Loading />
        ) : (
          <CalendarMonth
            year={y}
            month={m - 1}
            today={today}
            data={undefined}
            compact
            days={view === "week" ? days : undefined}
            strip={(week) => (
              <OnCallStrip
                week={week}
                teams={shown.data?.teams ?? []}
                tall={view === "week"}
                canPick={(s, t) =>
                  t.team.schedule_from === "danbyte" &&
                  endOf(s) > Date.now() &&
                  (canAdd || (canChange && !!s.shift_id))
                }
                onPick={(t, segment) => onPick({ team: t.team, segment })}
              />
            )}
          />
        )}
        {canAdd && (
          <p className="mt-2 text-[12px] text-muted-foreground">
            Select a shift to cover it or change it. A darker bar is a cover.
            Past shifts can't be changed.
          </p>
        )}
      </section>
    </div>
  )
}

function NowCard({ now: t }: { now: OnCallNow }) {
  const at = useOnCallTime()
  const reach = t.contact ?? t.fallback
  const state = { on: "", nobody: "Nobody", off: "Off hours" }[t.state]
  return (
    <div className="grid content-start gap-2 rounded-lg border border-border bg-card p-3">
      <ColorBadge
        className="justify-self-start"
        name={`${t.team.name} ${t.rotation}`.trim()}
        color={t.team.color}
      />
      <div className="flex items-center gap-2">
        <WhoAvatar who={reach} size="lg" />
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold">
            {t.contact?.name ?? state}
          </p>
          <p className="num truncate text-[12px] text-muted-foreground">
            {t.ends_at ? `until ${at(t.ends_at)}` : "no end planned"}
          </p>
        </div>
      </div>
      {!t.contact && (
        <p
          className={
            t.state === "nobody"
              ? "text-[12.5px] text-destructive"
              : "text-[12.5px]"
          }
        >
          Contact {t.fallback.name}.
        </p>
      )}
      <Reach who={reach} />
      {t.outdated && (
        <p className="text-[12.5px] text-destructive">
          This may be out of date. {t.outdated}
          {t.outdated_since && ` Last read ${at(t.outdated_since)}.`}
        </p>
      )}
      <p className="text-[12px] text-muted-foreground">
        {whyText(t)} {t.next && `Then ${t.next.contact?.name ?? "nobody"}.`}
      </p>
    </div>
  )
}

function Teams({
  now,
  onEdit,
}: {
  now: OnCallNow[]
  onEdit: (t: OnCallTeam) => void
}) {
  const { canDo } = useMe()
  const at = useOnCallTime()
  const changed = useOnCallChanged()
  const [deleting, setDeleting] = useState<OnCallTeamMini | null>(null)
  const q = useQuery({
    queryKey: ["oncall", "teams"],
    queryFn: () => apiAll<OnCallTeam>("/api/oncall/teams/"),
  })
  const remove = useMutation({
    mutationFn: (id: string) =>
      api<void>(`/api/oncall/teams/${id}/`, { method: "DELETE" }),
    onSuccess: () => {
      changed()
      toast.success(`Deleted ${deleting?.name}`)
      setDeleting(null)
    },
    onError: (err) => apiErrorToast(err),
  })
  if (q.isError) return <QueryError error={q.error} />
  if (!q.data) return <Loading />
  const nowOf = (t: OnCallTeam) => now.find((n) => n.team.id === t.id)
  return (
    <>
      <SimpleTable
        data={q.data.results}
        getRowKey={(t) => t.id}
        columns={[
          {
            id: "team",
            header: "Team",
            cell: (t) => <ColorBadge name={t.name} color={t.color} />,
          },
          {
            id: "now",
            header: "On call now",
            cell: (t) => {
              const n = nowOf(t)
              if (n?.contact) return n.contact.name
              return n?.state === "nobody" ? (
                <Badge variant="destructive">Nobody</Badge>
              ) : (
                <span className="text-muted-foreground">Off hours</span>
              )
            },
          },
          {
            id: "until",
            header: "Until",
            cell: (t) => {
              const end = nowOf(t)?.ends_at
              return (
                <span className="num text-muted-foreground">
                  {end ? at(end) : "No end planned"}
                </span>
              )
            },
          },
          {
            id: "rotation",
            header: "Rotation",
            flex: true,
            className: "min-w-72",
            cell: (t) => <Rotation team={t} />,
          },
          {
            id: "fallback",
            header: "If nobody is on call",
            cell: (t) => t.fallback.name,
          },
          {
            id: "actions",
            header: "",
            align: "right",
            cell: (t) => (
              <RowActions
                extra={
                  <>
                    {canDo("oncallteam", "change") &&
                      t.schedule_from === "danbyte" && (
                        <TestMailButton team={t} />
                      )}
                    <CalendarLinkButton team={t} />
                  </>
                }
                edits="PATCH /api/oncall/teams/{}/"
                removes="DELETE /api/oncall/teams/{}/"
                onEdit={
                  canDo("oncallteam", "change") ? () => onEdit(t) : undefined
                }
                onDelete={
                  canDo("oncallteam", "delete")
                    ? () => setDeleting(t)
                    : undefined
                }
              />
            ),
          },
        ]}
      />
      <ConfirmDialog
        open={!!deleting}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={`Delete ${deleting?.name}?`}
        description="Its rotation, its shifts and the record of who was on call go with it. This can't be undone."
        writes="DELETE /api/oncall/teams/{}/"
        pending={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting.id)}
      />
    </>
  )
}

/** "Mon to Fri 08:00 to 18:00". */
function hoursText(
  h: Pick<OnCallTeam, "hours_days" | "hours_from" | "hours_to">
) {
  const d = h.hours_days.filter((i) => i < 7)
  const holidays = d.length < h.hours_days.length && d.length < 7
  const row = d.length > 2 && d[d.length - 1] - d[0] === d.length - 1
  const days =
    d.length === 7
      ? "every day"
      : row
        ? `${WEEKDAYS[d[0]]} to ${WEEKDAYS[d[d.length - 1]]}`
        : d.map((i) => WEEKDAYS[i]).join(", ")
  const all = [days, holidays && "holidays"].filter(Boolean).join(" and ")
  return `${all} ${hhmm(h.hours_from)} to ${hhmm(h.hours_to)}`
}

function Rotation({ team: t }: { team: OnCallTeam }) {
  const at = useOnCallTime()
  if (t.schedule_from === "pagerduty")
    return (
      <span className="whitespace-normal">
        {t.pagerduty_schedule_name || t.pagerduty_schedule}
        <span className="text-muted-foreground"> · kept in PagerDuty</span>
        {t.pagerduty_error && (
          <span className="block text-destructive">
            {t.pagerduty_error}{" "}
            {t.pagerduty_synced_at
              ? `Last read ${at(t.pagerduty_synced_at)}.`
              : "It was never read."}
          </span>
        )}
      </span>
    )
  return (
    <span className="whitespace-normal">
      {t.rotations.map((r) => (
        <span key={r.id} className="block">
          {r.name && <span className="font-medium">{r.name}: </span>}
          {r.members.map((m, i) => (
            <span key={m.id}>
              {i > 0 && ", "}
              <span
                className={
                  m.account_gone ? "text-destructive line-through" : undefined
                }
                title={m.account_gone ? "Account no longer active" : undefined}
              >
                {m.name}
              </span>
            </span>
          ))}
          <span className="text-muted-foreground">
            {" "}
            · {turnText(r.turn_days)} each, handover at {hhmm(r.handover_at)}
            {r.hours_days.length > 0 && `, ${hoursText(r)}`}
          </span>
        </span>
      ))}
      {!t.rotations.length && (
        <span className="text-muted-foreground">Single shifts only</span>
      )}
      {t.hours_days.length > 0 && (
        <span className="block text-muted-foreground">
          On call {hoursText(t)}
        </span>
      )}
    </span>
  )
}

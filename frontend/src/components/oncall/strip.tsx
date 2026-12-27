import { iso } from "@/components/planning/calendar-month"
import { ColorBadge } from "@/components/cells/color-badge"
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip"
import { dayStart, wallOf } from "@/lib/date-input"
import { addDays, daysBetween, useDateFormat } from "@/lib/datetime"
import { endOf, useOnCallTime, whyText } from "@/lib/oncall"
import type { OnCallSchedule, OnCallSegment } from "@/lib/oncall"
import { cn } from "@/lib/utils"

export type TeamSchedule = OnCallSchedule["teams"][number]

const who = (s: OnCallSegment) =>
  s.contact?.name ?? (s.source === "off" ? "Off hours" : "Nobody")

const DAY = 86_400_000

/** In the month a team's hours would be crumbs: one bar runs through the
 * nights, and stops for a weekend. */
export function joined(all: OnCallSegment[]): OnCallSegment[] {
  const out: OnCallSegment[] = []
  for (const seg of all) {
    if (seg.source === "off") continue
    const last = out.at(-1)
    if (
      last &&
      seg.contact &&
      last.contact?.id === seg.contact.id &&
      last.shift_id === seg.shift_id &&
      last.instead?.id === seg.instead?.id &&
      Date.parse(seg.starts_at) - endOf(last) < DAY
    )
      last.ends_at = seg.ends_at
    else out.push({ ...seg })
  }
  return out
}

/** A line for each rotation when a team has several, with one more for what is
 * in none of them. */
export function lanes({ team, segments }: TeamSchedule) {
  const held = team.rotations.map((r) => r.name)
  const names = new Set(held)
  for (const s of segments) if (s.source !== "off") names.add(s.rotation)
  if (names.size < 2) return [{ name: "", segments }]
  return [...names].map((name) => ({
    name,
    segments: segments.filter((s) => s.source !== "off" && s.rotation === name),
  }))
}

/** One week, or one day, of on-call under a calendar's days: a line for each team, a shift
 * from the hour it starts to the hour it ends. */
export function OnCallStrip({
  week,
  teams,
  tall,
  canPick,
  onPick,
}: {
  week: Date[]
  teams: TeamSchedule[]
  tall?: boolean
  /** Without it the shifts are only shown. */
  canPick?: (s: OnCallSegment, team: TeamSchedule) => boolean
  onPick?: (team: TeamSchedule, s: OnCallSegment) => void
}) {
  const { settings } = useDateFormat()
  const at = useOnCallTime()
  const zone = settings.timezone
  const first = iso(week[0])
  const from = Date.parse(dayStart(first, zone))
  const days = week.length
  const to = Date.parse(dayStart(addDays(first, days), zone))
  const span = (s: OnCallSegment) =>
    `${at(s.starts_at)} to ${s.ends_at ? at(s.ends_at) : "no end planned"}`
  const x = (ms: number) => {
    const w = wallOf(new Date(ms).toISOString(), zone)
    if (!w) return 0
    const [h, m] = w.time.split(":").map(Number)
    const at_ = daysBetween(first, w.date) + (h + m / 60) / 24
    return Math.max(0, Math.min(days, at_)) / days
  }
  // As a layer over another calendar, days before the first shift take no room.
  if (
    !canPick &&
    !teams.some((t) =>
      t.segments.some((s) => endOf(s) > from && Date.parse(s.starts_at) < to)
    )
  )
    return null
  const lines = teams.flatMap((t) =>
    lanes(t).map((lane) => ({
      t,
      key: `${t.team.id} ${lane.name}`,
      label: `${t.team.name} ${lane.name}`.trim(),
      segments: tall ? lane.segments : joined(lane.segments),
    }))
  )
  return (
    <div className={cn("space-y-0.5 pb-1.5", tall && "space-y-1.5 pt-2 pb-3")}>
      {lines.map(({ t, key, label, segments }) => (
        <div key={key} className={cn("relative h-5", tall && "h-11")}>
          {segments.map((seg) => {
            const start = Date.parse(seg.starts_at)
            const end = endOf(seg)
            if (end <= from || start >= to) return null
            const [a, b] = [x(Math.max(start, from)), x(Math.min(end, to))]
            const wide = b - a > 0.2
            const cover = !!seg.contact && !!seg.instead
            const pick = !!canPick?.(seg, t)
            return (
              <Tooltip key={seg.starts_at}>
                <TooltipTrigger asChild>
                  <button
                    type="button"
                    aria-disabled={!pick}
                    onClick={() => pick && onPick?.(t, seg)}
                    aria-label={`${label}: ${who(seg)}, ${span(seg)}`}
                    className={cn(
                      "absolute inset-y-0 flex items-center gap-1 overflow-hidden rounded-[5px] border px-1.5 text-left text-[11px] whitespace-nowrap focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
                      !pick && "cursor-default",
                      seg.source === "none" &&
                        "border-dashed border-destructive/60 text-destructive",
                      seg.source === "off" &&
                        "border-transparent bg-muted/50 text-muted-foreground",
                      start < from && "rounded-l-none border-l-0",
                      end > to && "rounded-r-none border-r-0"
                    )}
                    style={{
                      left: `calc(${a * 100}% + 1px)`,
                      width: `calc(${(b - a) * 100}% - 2px)`,
                      ...(seg.contact && {
                        borderColor: t.team.color,
                        background: `color-mix(in oklab, ${t.team.color} ${cover ? 38 : 14}%, var(--background))`,
                      }),
                    }}
                  >
                    {wide && (
                      <span className="shrink-0 font-semibold max-sm:hidden">
                        {label}
                      </span>
                    )}
                    {(wide || seg.source !== "off") && (
                      <span className="truncate">{who(seg)}</span>
                    )}
                    {wide && cover && <span className="shrink-0">(cover)</span>}
                  </button>
                </TooltipTrigger>
                <TooltipContent
                  side="top"
                  variant="panel"
                  className="max-w-xs flex-col items-start gap-1 text-[11px]"
                >
                  <ColorBadge name={label} color={t.team.color} />
                  <p className="font-medium">{who(seg)}</p>
                  <p>{span(seg)}</p>
                  {seg.instead && <p>{whyText(seg)}</p>}
                  {!seg.contact && <p>Contact {t.fallback.name}.</p>}
                </TooltipContent>
              </Tooltip>
            )
          })}
        </div>
      ))}
    </div>
  )
}

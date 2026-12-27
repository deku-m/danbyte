import { useQuery } from "@tanstack/react-query"
import { Download } from "lucide-react"

import { api } from "@/lib/api"
import { addDays, useDateFormat } from "@/lib/datetime"
import type { OnCallPerson, OnCallTeamMini } from "@/lib/oncall"
import { downloadBlob, toCsv } from "@/lib/table-export"
import { ColorBadge } from "@/components/cells/color-badge"
import { FormFromTo, FormSelect } from "@/components/forms"
import { Loading } from "@/components/loading"
import { QueryError } from "@/components/query-error"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { SimpleTable } from "@/components/ui/simple-table"
import type { SimpleColumn } from "@/components/ui/simple-table"

export interface ReportRow {
  team: OnCallTeamMini
  rotation: string
  /** Null for the hours when nobody was on call. */
  contact: OnCallPerson | null
  shifts: number
  hours: number
  /** Parts of the hours. */
  weekend_hours: number
  holiday_hours: number
  /** The part that is still to come. */
  planned_hours: number
  alerts: number
}

/** Days, both included. */
export interface Period {
  from: string
  to: string
}

const pad = (n: number) => String(n).padStart(2, "0")

/** Whole months: the one of `today` moved by `by`, for `count` months. */
export function months(today: string, by: number, count = 1): Period {
  const [y, m] = today.split("-").map(Number)
  const first = (n: number) => {
    const k = y * 12 + (m - 1) + n
    return `${Math.floor(k / 12)}-${pad((k % 12) + 1)}-01`
  }
  return { from: first(by), to: addDays(first(by + count), -1) }
}

const periods = (today: string) => {
  const month = Number(today.slice(5, 7)) - 1
  return [
    { value: "last", label: "Last month", ...months(today, -1) },
    { value: "this", label: "This month", ...months(today, 0) },
    {
      value: "quarter",
      label: "Last quarter",
      ...months(today, -(month % 3) - 3, 3),
    },
    { value: "year", label: "This year", ...months(today, -month, 12) },
    { value: "before", label: "Last year", ...months(today, -month - 12, 12) },
  ]
}

/** Last month is what a report is mostly for. */
export const usual = (today: string) => months(today, -1)

const COLUMNS = [
  "Person",
  "Team",
  "Rotation",
  "Shifts",
  "Hours",
  "Weekend hours",
  "Holiday hours",
  "Still to come",
  "Alerts",
]

export const reportCsv = (rows: ReportRow[]) =>
  toCsv(
    COLUMNS.map((header) => ({ header })),
    rows.map((r) => [
      r.contact?.name ?? "Nobody",
      r.team.name,
      r.rotation,
      ...[
        r.shifts,
        r.hours,
        r.weekend_hours,
        r.holiday_hours,
        r.planned_hours,
        r.alerts,
      ].map(String),
    ])
  )

/** The hours of each person in a period. */
export function OnCallReport({
  period,
  onPeriod,
}: {
  period: Period
  onPeriod: (p: Period) => void
}) {
  const { today } = useDateFormat()
  const { from, to } = period
  const valid = !!from && !!to && from <= to
  const q = useQuery({
    queryKey: ["oncall", "report", from, to],
    queryFn: () =>
      api<{ rows: ReportRow[] }>(
        `/api/oncall/report/?${new URLSearchParams({ start: from, end: addDays(to, 1) })}`
      ),
    enabled: valid,
    retry: false,
  })
  const options = periods(today)
  const rows = q.data?.rows ?? []
  const number = (
    id: string,
    header: string,
    value: (r: ReportRow) => number
  ): SimpleColumn<ReportRow> => ({
    id,
    header,
    align: "right",
    cell: (r) => (
      <span className={value(r) ? "num" : "num text-muted-foreground"}>
        {value(r).toLocaleString("en-US")}
      </span>
    ),
  })
  const some = (value: (r: ReportRow) => number) => rows.some(value)
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-4">
        <div className="w-44">
          <FormSelect
            label="Period"
            value={
              options.find((o) => o.from === from && o.to === to)?.value ??
              "other"
            }
            onChange={(v) => {
              const o = options.find((x) => x.value === v)
              if (o) onPeriod({ from: o.from, to: o.to })
            }}
            options={[
              ...options.map(({ value, label }) => ({ value, label })),
              { value: "other", label: "Other days" },
            ]}
          />
        </div>
        <div className="grid min-w-0 grid-cols-2 gap-4">
          <FormFromTo
            kind="date"
            required
            from={from}
            to={to}
            onChange={(a, b) => onPeriod({ from: a, to: b })}
          />
        </div>
        <Button
          variant="outline"
          disabled={!rows.length}
          onClick={() =>
            downloadBlob(
              `on-call-${from}-to-${to}.csv`,
              "text/csv;charset=utf-8",
              reportCsv(rows)
            )
          }
        >
          <Download className="h-4 w-4" /> Download CSV
        </Button>
      </div>
      {q.isError ? (
        <QueryError error={q.error} />
      ) : valid && !q.data ? (
        <Loading />
      ) : (
        <SimpleTable
          data={rows}
          getRowKey={(r, i) => `${r.team.id} ${i}`}
          empty="Nobody was on call in this period."
          columns={[
            {
              id: "person",
              header: "Person",
              flex: true,
              className: "min-w-36",
              cell: (r) =>
                r.contact?.name ?? <Badge variant="destructive">Nobody</Badge>,
            },
            {
              id: "team",
              header: "Team",
              cell: (r) => (
                <ColorBadge
                  name={`${r.team.name} ${r.rotation}`.trim()}
                  color={r.team.color}
                />
              ),
            },
            number("shifts", "Shifts", (r) => r.shifts),
            number("hours", "Hours", (r) => r.hours),
            number("weekend", "Of which weekend", (r) => r.weekend_hours),
            ...(some((r) => r.holiday_hours)
              ? [number("holiday", "Of which holiday", (r) => r.holiday_hours)]
              : []),
            ...(some((r) => r.planned_hours)
              ? [number("planned", "Still to come", (r) => r.planned_hours)]
              : []),
            number("alerts", "Alerts", (r) => r.alerts),
          ]}
        />
      )}
      <p className="text-[12px] text-muted-foreground">
        Days are in the time zone of each team. A holiday in a weekend counts as
        a holiday only. Alerts are those that were emailed to the person.
      </p>
    </div>
  )
}

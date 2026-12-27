import type { ReactNode } from "react"

import { Field, FormCheckbox, FormFromTo } from "@/components/forms"

export const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

export interface Hours {
  /** 0 is Monday; empty is always. */
  days: number[]
  from: string
  to: string
}

/** "Only at certain hours", for a team and for one of its rotations. */
export function HoursFields({
  label,
  value,
  onChange,
  errors = {},
  children,
}: {
  label: string
  value: Hours
  onChange: (hours: Hours) => void
  errors?: { days?: string; from?: string; to?: string }
  /** What else holds with hours. */
  children?: ReactNode
}) {
  const { days } = value
  const set = (next: number[]) => onChange({ ...value, days: next })
  return (
    <div className="grid gap-3">
      <FormCheckbox
        label={label}
        checked={days.length > 0}
        onChange={(v) => set(v ? [0, 1, 2, 3, 4] : [])}
      />
      {days.length > 0 && (
        <div className="grid gap-4 pl-6">
          <Field label="Days" group error={errors.days}>
            <div className="flex flex-wrap gap-x-4 gap-y-2">
              {WEEKDAYS.map((d, i) => (
                <FormCheckbox
                  key={d}
                  label={d}
                  checked={days.includes(i)}
                  onChange={(v) =>
                    set(v ? [...days, i].sort() : days.filter((x) => x !== i))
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
              from={value.from}
              to={value.to}
              onChange={(from, to) => onChange({ ...value, from, to })}
              toInfo="A time at or before the start is on the next day."
              fromError={errors.from}
              toError={errors.to}
            />
          </div>
          {children}
        </div>
      )}
    </div>
  )
}

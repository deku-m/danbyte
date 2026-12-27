import { useState } from "react"
import { useMutation, useQuery } from "@tanstack/react-query"
import { toast } from "sonner"

import { api, apiErrorMessage } from "@/lib/api"
import type { HolidayCalendar, NotificationChannel, Paginated } from "@/lib/api"
import { apiAll } from "@/lib/api-all"
import { useDateFormat } from "@/lib/datetime"
import { hhmm, useOnCallChanged } from "@/lib/oncall"
import type { OnCallTeam } from "@/lib/oncall"
import { useMe } from "@/lib/use-me"
import { useTimezoneOptions } from "@/lib/use-timezones"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  FormColor,
  FormCombobox,
  FormFooter,
  FormSelect,
  FormText,
  useFieldErrors,
} from "@/components/forms"
import { HolidayCalendarsDialog } from "@/components/monitoring/holiday-calendars-dialog"
import { Button } from "@/components/ui/button"
import { HoursFields } from "./hours-fields"
import type { Hours } from "./hours-fields"
import { RotationsField, bodyOf, draftsOf, incomplete } from "./rotation-fields"
import { WhoField, contactIdOf } from "./who"

const PASS_ON = [5, 10, 15, 30, 60]
const passOnOptions = (now: number) => [
  { value: "0", label: "Don't pass it on" },
  ...[...new Set([...PASS_ON, now])]
    .filter(Boolean)
    .sort((a, b) => a - b)
    .map((n) => ({ value: String(n), label: `After ${n} minutes` })),
]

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
  const [rotations, setRotations] = useState(() => draftsOf(team, today))
  const [hours, setHours] = useState<Hours>({
    days: team?.hours_days ?? [],
    from: hhmm(team?.hours_from ?? null) || "08:00",
    to: hhmm(team?.hours_to ?? null) || "18:00",
  })
  const [calendar, setCalendar] = useState(team?.holiday_calendar?.id ?? null)
  const [managing, setManaging] = useState(false)
  const calendars = useCalendars(team)
  const [offHours, setOffHours] = useState(team?.off_hours_alerts ?? "fallback")
  const [from, setFrom] = useState(team?.schedule_from ?? "danbyte")
  const [pdChannel, setPdChannel] = useState(
    team?.pagerduty_channel?.id ?? null
  )
  const [pdSchedule, setPdSchedule] = useState(team?.pagerduty_schedule || null)
  const pagerDuty = usePagerDuty(team, pdChannel, from === "pagerduty")
  const elsewhere = from === "pagerduty"
  const [tried, setTried] = useState(false)

  const save = useMutation({
    mutationFn: async () => {
      const same = {
        name: name.trim(),
        color,
        time_zone: zone,
        fallback_id: await contactIdOf(fallback ?? ""),
        pagerduty_channel_id: elsewhere ? pagerDuty.channel : null,
        pagerduty_schedule: elsewhere ? pdSchedule : "",
      }
      // What Danbyte plans itself stays as it was, for a way back.
      const body = elsewhere
        ? same
        : {
            ...same,
            pass_on_minutes: passOn,
            second_id: second && (await contactIdOf(second)),
            rotations: await bodyOf(rotations),
            hours_days: hours.days,
            hours_from: hours.days.length ? hours.from : null,
            hours_to: hours.days.length ? hours.to : null,
            holiday_calendar_id: calendar,
            off_hours_alerts: offHours,
          }
      return api<OnCallTeam>(
        team ? `/api/oncall/teams/${team.id}/` : "/api/oncall/teams/",
        { method: team ? "PATCH" : "POST", body: JSON.stringify(body) }
      )
    },
    onSuccess: (saved) => {
      changed()
      if (saved.pagerduty_error)
        toast.error(`Saved ${saved.name}. ${saved.pagerduty_error}`)
      else toast.success(`Saved ${saved.name}`)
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
    rotations: !elsewhere && incomplete(rotations),
    schedule: elsewhere && !(pagerDuty.channel && pdSchedule),
  }
  const need = (field: keyof typeof missing, text: string) =>
    tried && missing[field] ? text : undefined

  return (
    <>
      <Dialog open onOpenChange={(o) => !o && onClose()}>
        <DialogContent size="2xl">
          <DialogHeader>
            <DialogTitle>
              {team ? `Edit ${team.name}` : "New on-call team"}
            </DialogTitle>
            <DialogDescription>
              {elsewhere
                ? "PagerDuty alerts who is on call. Danbyte only shows the schedule."
                : "A handover stays at the same local time when the clocks change."}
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
                error={
                  fieldErrors.time_zone || need("zone", "Pick a time zone.")
                }
              />
            </div>
            {(pagerDuty.channels.length > 0 || elsewhere) && (
              <div className="grid gap-4 sm:grid-cols-2">
                <FormSelect
                  label="Schedule kept in"
                  value={from}
                  onChange={(v) =>
                    setFrom(v === "pagerduty" ? "pagerduty" : "danbyte")
                  }
                  options={[
                    { value: "danbyte", label: "Danbyte" },
                    { value: "pagerduty", label: "PagerDuty" },
                  ]}
                  info="PagerDuty then alerts who is on call and decides who is next. Danbyte shows the schedule and doesn't change it."
                  error={elsewhere ? undefined : fieldErrors.pagerduty_schedule}
                />
                {elsewhere && pagerDuty.channels.length > 1 && (
                  <FormCombobox
                    label="PagerDuty channel"
                    value={pagerDuty.channel}
                    onChange={(v) => {
                      setPdChannel(v)
                      setPdSchedule(null)
                    }}
                    options={pagerDuty.channels.map((c) => ({
                      value: c.id,
                      label: c.name,
                    }))}
                  />
                )}
                {elsewhere && (
                  <FormCombobox
                    label="Schedule"
                    required
                    value={pdSchedule}
                    onChange={setPdSchedule}
                    options={pagerDuty.schedules}
                    placeholder={
                      pagerDuty.loading ? "Loading…" : "Pick a schedule"
                    }
                    searchPlaceholder="Search schedules…"
                    emptyText="No schedules in PagerDuty."
                    error={
                      fieldErrors.pagerduty_schedule ||
                      fieldErrors.pagerduty_channel_id ||
                      pagerDuty.error ||
                      need("schedule", "Pick a schedule.")
                    }
                  />
                )}
              </div>
            )}
            {!elsewhere && (
              <>
                <RotationsField
                  value={rotations}
                  onChange={setRotations}
                  zone={zone}
                  holidays={!!calendar}
                  today={today}
                  tried={tried}
                  error={fieldErrors.rotations || fieldErrors.user_id}
                />
                <div className="grid gap-4 border-t border-border pt-4">
                  {(calendars.mayView || calendar) && (
                    <div className="grid items-end gap-x-4 gap-y-2 sm:grid-cols-2">
                      <FormCombobox
                        label="Public holidays"
                        value={calendar}
                        onChange={setCalendar}
                        options={calendars.options}
                        noneLabel="None"
                        placeholder="Pick a calendar"
                        emptyText="No holiday calendars yet."
                        info="With a calendar, you choose for the hours below and those of each rotation whether they hold on public holidays."
                        error={fieldErrors.holiday_calendar_id}
                      />
                      {calendars.mayView && (
                        <Button
                          type="button"
                          variant="ghost"
                          className="justify-self-start"
                          onClick={() => setManaging(true)}
                        >
                          {calendars.mayAdd
                            ? "Edit calendars"
                            : "Show calendars"}
                        </Button>
                      )}
                    </div>
                  )}
                  <HoursFields
                    label="Only on call at certain hours"
                    value={hours}
                    onChange={setHours}
                    holidays={!!calendar}
                    errors={{
                      days: fieldErrors.hours_days,
                      from: fieldErrors.hours_from,
                      to: fieldErrors.hours_to,
                    }}
                  >
                    <FormSelect
                      label="Alerts at other times"
                      hint="For channels that mail this team."
                      value={offHours}
                      onChange={(v) =>
                        setOffHours(v === "wait" ? "wait" : "fallback")
                      }
                      options={[
                        {
                          value: "fallback",
                          label: "Go to the fallback contact",
                        },
                        { value: "wait", label: "Wait until the hours begin" },
                      ]}
                      error={fieldErrors.off_hours_alerts}
                    />
                  </HoursFields>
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
              </>
            )}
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
      {/* Beside the form, so that saving a calendar doesn't save the team. */}
      <HolidayCalendarsDialog open={managing} onOpenChange={setManaging} />
    </>
  )
}

/** The holiday calendars to pick from, with the one the team has. */
function useCalendars(team: OnCallTeam | null) {
  const { canDo } = useMe()
  const mayView = canDo("holidaycalendar", "view")
  const q = useQuery({
    queryKey: ["holiday-calendars"],
    queryFn: () =>
      api<Paginated<HolidayCalendar>>(
        "/api/monitoring/holiday-calendars/?page_size=200"
      ),
    enabled: mayView,
  })
  const held = team?.holiday_calendar
  const options = (q.data?.results ?? []).map((c) => ({
    value: c.id,
    label: c.name,
  }))
  if (held && !options.some((o) => o.value === held.id))
    options.unshift({ value: held.id, label: held.name })
  return { options, mayView, mayAdd: canDo("holidaycalendar", "add") }
}

/** The PagerDuty channels that can read a schedule, and the schedules of the
 * picked one. What the team has is listed also when it can't be asked for. */
function usePagerDuty(
  team: OnCallTeam | null,
  picked: string | null,
  on: boolean
) {
  const { canDo } = useMe()
  const q = useQuery({
    queryKey: ["channels", "pagerduty"],
    queryFn: () => apiAll<NotificationChannel>("/api/monitoring/channels/"),
    enabled: canDo("notificationchannel", "view"),
    select: (d) =>
      d.results
        .filter((c) => c.kind === "pagerduty" && c.api_key_set)
        .map((c) => ({ id: c.id, name: c.name })),
  })
  const held = team?.pagerduty_channel
  const channels = [...(q.data ?? [])]
  if (held && !channels.some((c) => c.id === held.id)) channels.unshift(held)
  const channel = picked ?? channels.at(0)?.id ?? null
  const list = useQuery({
    queryKey: ["pagerduty-schedules", channel],
    queryFn: () =>
      api<{ id: string; name: string }[]>(
        `/api/oncall/pagerduty-schedules/?channel=${channel}`
      ),
    enabled: on && !!channel && !!q.data,
    retry: false,
  })
  const schedules = (list.data ?? []).map((s) => ({
    value: s.id,
    label: s.name,
  }))
  if (
    team?.pagerduty_schedule &&
    channel === held?.id &&
    !schedules.some((s) => s.value === team.pagerduty_schedule)
  )
    schedules.unshift({
      value: team.pagerduty_schedule,
      label: team.pagerduty_schedule_name || team.pagerduty_schedule,
    })
  return {
    channels,
    channel,
    schedules,
    loading: list.isLoading,
    error: list.error ? apiErrorMessage(list.error) : undefined,
  }
}

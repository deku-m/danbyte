import { useQuery } from "@tanstack/react-query"
import { X } from "lucide-react"

import type { NotificationChannel } from "@/lib/api"
import { apiAll } from "@/lib/api-all"
import type { OnCallTeam } from "@/lib/oncall"
import { useMe } from "@/lib/use-me"
import { ColorBadge } from "@/components/cells/color-badge"
import { Field } from "@/components/forms"
import { MultiCombobox } from "@/components/ui/multi-combobox"

type Team = NotificationChannel["oncall_teams"][number]

/** The on-call teams whose person on call gets a channel's mails, or is
 * mentioned in it. */
export function OnCallTeamsField({
  value,
  mention = false,
  onChange,
}: {
  value: Team[]
  /** They are mentioned in a chat instead of mailed. PagerDuty alerts its own
   * teams, so those get no mails. */
  mention?: boolean
  onChange: (teams: Team[]) => void
}) {
  const { canDo } = useMe()
  const canView = canDo("oncallteam", "view")
  const q = useQuery({
    queryKey: ["oncall", "teams"],
    queryFn: () => apiAll<OnCallTeam>("/api/oncall/teams/"),
    enabled: canView,
  })
  if (!canView && !value.length) return null
  const picked = new Set(value.map((t) => t.id))
  const free = (q.data?.results ?? []).filter(
    (t) => !picked.has(t.id) && (mention || t.schedule_from === "danbyte")
  )
  return (
    <Field
      label="On-call teams"
      hint={
        mention
          ? "Whoever is on call is mentioned. When nobody is, the fallback contact of the team is."
          : "Whoever is on call gets the mails. When nobody is, the fallback contact of the team does."
      }
    >
      <div className="grid gap-2">
        {canView && (
          <MultiCombobox
            options={free.map((t) => ({
              value: t.id,
              label: t.name,
              color: t.color,
            }))}
            onAdd={(added) => {
              const ids = new Set(added.map((a) => a.value))
              onChange([...value, ...free.filter((t) => ids.has(t.id))])
            }}
            placeholder="Add teams"
            searchPlaceholder="Search teams…"
            emptyText="No other on-call teams."
            loading={q.isLoading}
          />
        )}
        {value.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {value.map((t) => (
              <span key={t.id} className="inline-flex items-center gap-0.5">
                <ColorBadge name={t.name} color={t.color} />
                <button
                  type="button"
                  aria-label={`Remove ${t.name}`}
                  className="text-muted-foreground hover:text-foreground"
                  onClick={() => onChange(value.filter((x) => x.id !== t.id))}
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </span>
            ))}
          </div>
        )}
      </div>
    </Field>
  )
}

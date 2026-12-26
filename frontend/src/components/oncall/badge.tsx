import { useState } from "react"
import { Link } from "@tanstack/react-router"
import { Mail, Phone, PhoneCall } from "lucide-react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover"
import { ColorBadge } from "@/components/cells/color-badge"
import { cn } from "@/lib/utils"
import { useOnCallNow, useOnCallTime } from "@/lib/oncall"

const SHORT = 5

/** Whether anybody is on call, in the top bar of every page. Names are only
 * in the list it opens. */
export function OnCallBadge() {
  const { data } = useOnCallNow()
  const [open, setOpen] = useState(false)
  const at = useOnCallTime()
  if (!data?.badge.show) return null
  if (!data.active && data.badge.hide_inactive) return null
  // Empty shifts first, as they need somebody. Off hours are on the page.
  const list = [
    ...data.teams.filter((t) => t.state === "nobody"),
    ...data.teams.filter((t) => t.state === "on"),
  ]
  const state = data.active ? "Active" : "Inactive"
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          variant="outline"
          size="sm"
          aria-label={`On-call: ${state.toLowerCase()}`}
          title={`On-call: ${state.toLowerCase()}`}
          className="shrink-0 gap-1.5 max-lg:size-8 max-lg:border-0 max-lg:bg-transparent max-lg:p-0 max-lg:shadow-none"
        >
          <PhoneCall
            className={cn(
              "h-4 w-4 lg:hidden",
              data.active
                ? "text-emerald-700 dark:text-emerald-300"
                : "text-muted-foreground"
            )}
          />
          <span className="max-lg:hidden">On-call</span>
          <Badge
            variant={data.active ? "success" : "secondary"}
            className="max-lg:hidden"
          >
            {state}
          </Badge>
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="end"
        className="w-80 max-w-[calc(100vw-1rem)] gap-0 p-0"
      >
        <p className="border-b border-border px-3 py-2 text-[12px] font-semibold">
          On call now
        </p>
        {!list.length && (
          <p className="px-3 py-3 text-[13px] text-muted-foreground">
            All teams are off hours.
          </p>
        )}
        <ul className="divide-y divide-border">
          {list.slice(0, SHORT).map((t) => {
            const reach = t.contact ?? t.fallback
            return (
              <li
                key={t.team.id}
                className="flex items-center gap-1 py-1.5 pr-1.5 pl-3"
              >
                <div className="mr-auto min-w-0">
                  <p className="flex min-w-0 items-center gap-2 text-[13px]">
                    <span
                      className={cn(
                        "truncate font-medium",
                        !t.contact && "text-destructive"
                      )}
                    >
                      {t.contact?.name ?? "Nobody"}
                    </span>
                    <ColorBadge name={t.team.name} color={t.team.color} />
                  </p>
                  <p className="num truncate text-[11.5px] text-muted-foreground">
                    {!t.contact
                      ? `Contact ${reach.name}`
                      : t.ends_at
                        ? `Until ${at(t.ends_at)}`
                        : "No end planned"}
                  </p>
                </div>
                {reach.phone && (
                  <Button asChild size="icon-sm" variant="ghost">
                    <a
                      href={`tel:${reach.phone.replace(/[^\d+#*]/g, "")}`}
                      aria-label={`Call ${reach.name}`}
                      title={reach.phone}
                    >
                      <Phone className="h-3.5 w-3.5" />
                    </a>
                  </Button>
                )}
                {reach.email && (
                  <Button asChild size="icon-sm" variant="ghost">
                    <a
                      href={`mailto:${reach.email}`}
                      aria-label={`Email ${reach.name}`}
                      title={reach.email}
                    >
                      <Mail className="h-3.5 w-3.5" />
                    </a>
                  </Button>
                )}
              </li>
            )
          })}
        </ul>
        <Link
          to="/on-call"
          className="block border-t border-border px-3 py-2 text-center text-[13px] font-medium hover:bg-muted"
          onClick={() => setOpen(false)}
        >
          See all
        </Link>
      </PopoverContent>
    </Popover>
  )
}

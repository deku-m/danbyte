import { Mail } from "lucide-react"

import { api } from "@/lib/api"
import type { ContactMini } from "@/lib/api"
import { pickedUser, useContactOptions } from "@/lib/contact-options"
import { PhoneLink } from "@/components/cells/phone-link"
import { UserAvatar } from "@/components/user-avatar"
import { FormCombobox } from "@/components/forms"
import type { FormComboboxProps } from "@/components/forms"
import type { OnCallPerson } from "@/lib/oncall"

/** The contact id of a picked value. Somebody picked under People gets a
 * contact here, when they have none yet. */
export async function contactIdOf(value: string): Promise<string> {
  const user = pickedUser(value)
  if (user === null) return value
  const contact = await api<ContactMini>("/api/oncall/people/", {
    method: "POST",
    body: JSON.stringify({ user_id: user }),
  })
  return contact.id
}

/** Somebody to put on call: a contact, or a person with an account. */
export function WhoField({
  held,
  without = [],
  ...field
}: Omit<FormComboboxProps, "options" | "tabs"> & {
  /** Whom the form opened with: shown also when the picker can't list them. */
  held?: ContactMini | null
  /** Values that can't be picked here. */
  without?: string[]
}) {
  const { options, tabs } = useContactOptions()
  const shown = options.filter((o) => !without.includes(o.value))
  if (held && !options.some((o) => o.value === held.id))
    shown.unshift({ value: held.id, label: held.name, tab: "contacts" })
  return (
    <FormCombobox
      placeholder="Pick a person"
      searchPlaceholder="Search…"
      {...field}
      options={shown}
      tabs={tabs}
    />
  )
}

export function WhoAvatar({
  who,
  size,
}: {
  who: OnCallPerson
  size?: "xs" | "sm" | "md" | "lg"
}) {
  return (
    <UserAvatar
      name={who.name}
      avatar={who.user?.avatar}
      id={who.user?.id ?? who.id}
      size={size}
    />
  )
}

/** How to reach somebody. */
export function Reach({ who }: { who: ContactMini }) {
  if (!who.phone && !who.email)
    return (
      <p className="text-[12.5px] text-muted-foreground">
        No phone number or email address.
      </p>
    )
  return (
    <div className="grid justify-items-start gap-0.5 text-[12.5px]">
      {who.phone && <PhoneLink phone={who.phone} />}
      {who.email && (
        <a
          className="link inline-flex max-w-full items-center gap-1.5"
          href={`mailto:${who.email}`}
        >
          <Mail className="h-3 w-3 shrink-0 text-muted-foreground" />
          <span className="truncate">{who.email}</span>
        </a>
      )}
    </div>
  )
}

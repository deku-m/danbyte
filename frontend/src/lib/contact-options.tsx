import { useMemo } from "react"
import { useQuery } from "@tanstack/react-query"

import { apiAll } from "@/lib/api-all"
import type { ContactMini } from "@/lib/api"
import { PEOPLE_ENDPOINT } from "@/lib/people"
import type { Person } from "@/lib/people"
import type { ComboboxOption } from "@/components/ui/combobox"
import { UserAvatar } from "@/components/user-avatar"

/** Picker values for people: their linked contact is made on save. */
const PERSON = "user:"

/** The account a picked value stands for; null for a contact. */
export const pickedUser = (value: string): number | null =>
  value.startsWith(PERSON) ? Number(value.slice(PERSON.length)) : null

const NO_CONTACTS: ContactMini[] = []
const NO_PEOPLE: Person[] = []

const PICK_TABS = [
  { value: "contacts", label: "Contacts", emptyText: "No contacts." },
  { value: "people", label: "People", emptyText: "No people." },
]

/**
 * Contacts, and on a second tab the people with an account in this tenant.
 * That tab shows only when the caller may list people (`/api/people/`).
 */
export function useContactOptions() {
  const contacts = useQuery({
    queryKey: ["contacts-picker"],
    queryFn: () => apiAll<ContactMini>("/api/contacts/?picker=1"),
    staleTime: 5 * 60_000,
  })
  // Members of this tenant only: a pick must belong to it. A 403 means the
  // caller may not list people - the tab is left out, not an error.
  const people = useQuery({
    queryKey: ["people-picker", "members"],
    queryFn: () => apiAll<Person>(`${PEOPLE_ENDPOINT}?members=1`),
    staleTime: 5 * 60_000,
    retry: false,
  })
  const withPeople = people.isSuccess
  const contactRows = contacts.data?.results ?? NO_CONTACTS
  const peopleRows = people.isSuccess ? people.data.results : NO_PEOPLE
  const options = useMemo<ComboboxOption[]>(
    () => [
      ...contactRows.map((c) => ({
        value: c.id,
        label: c.title ? `${c.name} · ${c.title}` : c.name,
        tab: "contacts",
        leading: c.user ? (
          <UserAvatar
            name={c.name}
            avatar={c.user.avatar}
            id={c.user.id}
            size="sm"
          />
        ) : undefined,
      })),
      ...peopleRows.map((p) => {
        const name = p.display_name || p.username
        return {
          value: `${PERSON}${p.id}`,
          label: name,
          tab: "people",
          hint: name !== p.username ? p.username : undefined,
          leading: (
            <UserAvatar name={name} avatar={p.avatar} id={p.id} size="sm" />
          ),
        }
      }),
    ],
    [contactRows, peopleRows]
  )
  return {
    options,
    tabs: withPeople ? PICK_TABS : undefined,
    contacts: contactRows,
    people: peopleRows,
  }
}

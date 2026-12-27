// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { TooltipProvider } from "@/components/ui/tooltip"
import type { ContactMini } from "@/lib/api"
import { untilNextAsk, whyText } from "@/lib/oncall"
import type { OnCallCurrent, OnCallNow, OnCallSegment } from "@/lib/oncall"
import { OnCallBadge } from "./badge"
import { months, reportCsv } from "./report"
import { joined, lanes } from "./strip"
import { TeamDialog } from "./team-dialog"

const { apiMock } = vi.hoisted(() => ({
  apiMock: vi.fn<(path: string, init?: RequestInit) => Promise<unknown>>(),
}))
vi.mock("@/lib/api", async (orig) => ({
  ...(await orig<object>()),
  api: apiMock,
}))
vi.mock("@tanstack/react-router", async (orig) => ({
  ...(await orig<object>()),
  useRouterState: (opts: {
    select: (s: { location: { search: object } }) => unknown
  }) => opts.select({ location: { search: {} } }),
  Link: ({ children, to }: { children: React.ReactNode; to: string }) => (
    <a href={to}>{children}</a>
  ),
}))
vi.mock("sonner", () => ({
  toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() },
}))

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
if (!("ResizeObserver" in globalThis))
  (globalThis as unknown as Record<string, unknown>).ResizeObserver =
    ResizeObserverStub
Element.prototype.scrollIntoView = () => {}

const person = (id: string, name: string): ContactMini => ({
  id,
  name,
  title: "",
  email: `${id}@example.com`,
  phone: "+31 20 555 0100",
  user: null,
})
const ANN = person("ann", "Ann")
const BOB = person("bob", "Bob")
const NOC = person("noc", "NOC desk")

const row = (name: string, patch: Partial<OnCallNow> = {}): OnCallNow => ({
  team: {
    id: name,
    name,
    color: "#2563eb",
    time_zone: "UTC",
    schedule_from: "danbyte",
    rotations: [],
  },
  state: "on",
  contact: ANN,
  instead: null,
  source: "rotation",
  reason: "",
  rotation: "",
  starts_at: "2026-01-05T08:00:00Z",
  ends_at: "2026-01-12T08:00:00Z",
  fallback: NOC,
  use_fallback: false,
  outdated: "",
  outdated_since: null,
  next: null,
  ...patch,
})
const NOBODY = { state: "nobody", contact: null, source: "none" } as const

let current: OnCallCurrent
let me: Record<string, unknown>

beforeEach(() => {
  me = {
    is_authenticated: true,
    perms: [],
    permissions: { oncallteam: ["view"] },
  }
  current = {
    active: true,
    badge: { show: true, hide_inactive: false },
    teams: [],
  }
  apiMock.mockReset()
  apiMock.mockImplementation((path, init) => {
    if (path === "/api/me/") return Promise.resolve(me)
    if (path === "/api/oncall/current/") return Promise.resolve(current)
    if (path === "/api/oncall/people/")
      return Promise.resolve(person("made", "Zoe"))
    if (path.startsWith("/api/contacts/"))
      return Promise.resolve({ count: 3, next: null, results: [ANN, BOB, NOC] })
    if (path.startsWith("/api/people/"))
      return Promise.resolve({
        count: 1,
        next: null,
        results: [{ id: 7, username: "zoe", display_name: "Zoe" }],
      })
    if (path === "/api/oncall/teams/preview/")
      return Promise.resolve({
        turns: [
          {
            starts_at: "2026-01-05T08:00:00Z",
            ends_at: "2026-01-12T08:00:00Z",
            member: null,
            instead: 0,
            contact: NOC,
            reason: "away",
          },
        ],
      })
    if (path === "/api/timezones/")
      return Promise.resolve({ timezones: ["UTC"] })
    if (init?.method === "POST")
      return Promise.resolve({ id: "new", ...JSON.parse(String(init.body)) })
    return Promise.reject(new Error(`unexpected ${path}`))
  })
})
afterEach(cleanup)

const show = (ui: React.ReactNode) =>
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <TooltipProvider>{ui}</TooltipProvider>
    </QueryClientProvider>
  )

describe("the on-call badge", () => {
  it("names nobody until it is opened, then empty shifts first", async () => {
    current.teams = [
      ...["A", "B", "C", "D", "E"].map((n) => row(n)),
      row("Night", { ...NOBODY, use_fallback: true }),
    ]
    show(<OnCallBadge />)
    const badge = await screen.findByRole("button", {
      name: "On-call: active",
    })
    expect(badge.textContent).toBe("On-callActive")
    fireEvent.click(badge)
    const items = await screen.findAllByRole("listitem")
    expect(items).toHaveLength(5)
    expect(items[0].textContent).toContain("Nobody")
    expect(items[0].textContent).toContain("Contact NOC desk")
    expect(screen.getByText("See all").getAttribute("href")).toBe("/on-call")
    expect(screen.getAllByLabelText("Call Ann")[0].getAttribute("href")).toBe(
      "tel:+31205550100"
    )
  })

  it("says inactive, or hides when set so", async () => {
    current.active = false
    current.teams = [row("Night", NOBODY)]
    const { unmount } = show(<OnCallBadge />)
    await screen.findByRole("button", { name: "On-call: inactive" })
    unmount()
    current.badge.hide_inactive = true
    apiMock.mockClear()
    show(<OnCallBadge />)
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/api/oncall/current/")
    )
    await new Promise((r) => setTimeout(r, 20))
    expect(screen.queryByRole("button")).toBeNull()
  })

  it("asks nothing for somebody who may not see teams", async () => {
    me.permissions = {}
    show(<OnCallBadge />)
    await waitFor(() => expect(apiMock).toHaveBeenCalled())
    await new Promise((r) => setTimeout(r, 20))
    expect(apiMock).not.toHaveBeenCalledWith("/api/oncall/current/")
  })
})

describe("asking again", () => {
  const at = Date.parse("2026-01-12T07:59:50Z")
  it("comes right after the next handover, within a minute", () => {
    expect(untilNextAsk(undefined, at)).toBe(60_000)
    current.teams = [row("A"), row("B", { ends_at: null })]
    expect(untilNextAsk(current, at)).toBe(10_500)
    expect(untilNextAsk(current, at - 3_600_000)).toBe(60_000)
  })
})

describe("the text on why", () => {
  it("tells a cover, time away and a lost account apart", () => {
    const s = { source: "cover", reason: "", contact: ANN, instead: BOB }
    expect(whyText(s as never)).toBe("Covers Bob.")
    expect(whyText({ ...s, reason: "away" } as never)).toBe(
      "Takes the turn of Bob, who is away."
    )
    expect(
      whyText({ ...s, contact: null, reason: "account" } as never)
    ).toContain("no longer active")
  })
})

describe("the month's bars", () => {
  const seg = (
    from: string,
    to: string,
    patch: Partial<OnCallSegment> = {}
  ): OnCallSegment => ({
    starts_at: `2026-01-${from}:00Z`,
    ends_at: `2026-01-${to}:00Z`,
    source: "rotation",
    reason: "",
    contact: ANN,
    instead: null,
    shift_id: null,
    rotation: "",
    ...patch,
  })
  const off = { source: "off", contact: null } as const
  it("run through the nights and stop for a weekend", () => {
    const bars = joined([
      seg("08T08:00", "08T18:00"),
      seg("08T18:00", "09T08:00", off),
      seg("09T08:00", "09T18:00"),
      seg("09T18:00", "12T08:00", off),
      seg("12T08:00", "12T18:00"),
    ])
    expect(bars.map((b) => [b.starts_at, b.ends_at])).toEqual([
      ["2026-01-08T08:00:00Z", "2026-01-09T18:00:00Z"],
      ["2026-01-12T08:00:00Z", "2026-01-12T18:00:00Z"],
    ])
  })
  it("have a line for each of several rotations", () => {
    const { team, fallback } = row("Network")
    const day = [{ id: "d", name: "Day" }]
    const rows = [
      seg("08T08:00", "08T20:00", { rotation: "Day" }),
      seg("08T20:00", "09T08:00", { rotation: "Night", contact: BOB }),
      seg("09T08:00", "09T20:00", { rotation: "Day" }),
      seg("09T20:00", "10T08:00", off),
    ]
    const both = {
      team: { ...team, rotations: [...day, { id: "n", name: "Night" }] },
      fallback,
      segments: rows,
    }
    expect(lanes(both).map((l) => [l.name, l.segments.length])).toEqual([
      ["Day", 2],
      ["Night", 1],
    ])
    expect(joined(lanes(both)[0].segments)).toHaveLength(1)
    // One rotation is one line, off hours included.
    expect(
      lanes({
        ...both,
        team: { ...team, rotations: day },
        segments: rows.filter((s) => s.rotation !== "Night"),
      })
    ).toHaveLength(1)
  })
})

describe("the report", () => {
  it("knows its months, over the turn of the year", () => {
    expect(months("2026-01-31", -1)).toEqual({
      from: "2025-12-01",
      to: "2025-12-31",
    })
    expect(months("2028-02-10", 0).to).toBe("2028-02-29")
    expect(months("2026-05-01", -4, 12)).toEqual({
      from: "2026-01-01",
      to: "2026-12-31",
    })
  })
  it("is a table for a spreadsheet", () => {
    const some = { shifts: 1, hours: 12.5, weekend_hours: 0, holiday_hours: 0 }
    const rest = { planned_hours: 0, alerts: 3, rotation: "Night" }
    const { team } = row("Network")
    const lines = reportCsv([
      { team, contact: ANN, ...some, ...rest },
      { team, contact: null, ...some, ...rest },
    ]).split("\r\n")
    expect(lines[1]).toBe('"Ann","Network","Night","1","12.5","0","0","0","3"')
    expect(lines[2]).toContain('"Nobody"')
  })
})

describe("a new team", () => {
  const pick = async (field: RegExp, option: string | RegExp, tab?: string) => {
    fireEvent.click(screen.getByRole("combobox", { name: field }))
    if (tab) fireEvent.click(await screen.findByRole("button", { name: tab }))
    fireEvent.click(await screen.findByRole("option", { name: option }))
  }
  it("shows the coming turns, and makes a contact of a user on save", async () => {
    const onClose = vi.fn()
    show(<TeamDialog team={null} onClose={onClose} />)
    const save = await screen.findByRole("button", { name: "Save team" })
    fireEvent.change(screen.getByLabelText(/^Name/), {
      target: { value: "Network" },
    })
    fireEvent.click(save)
    await screen.findByText("Pick a contact.")
    await waitFor(() =>
      expect(
        apiMock.mock.calls.some(([p]) => p.startsWith("/api/people/"))
      ).toBe(true)
    )
    await pick(/If nobody is on call/, "NOC desk")
    await pick(/Add a person/, "Bob")
    await pick(/Add a person/, /Zoe/, "People")
    await screen.findByText("Coming turns")
    await screen.findByText(/Bob is away/)
    const asked = apiMock.mock.calls
      .filter(([p]) => p === "/api/oncall/teams/preview/")
      .map(([, i]) => JSON.parse(String(i?.body)).member_ids)
    expect(asked.at(-1)).toEqual(["bob", null])
    // Nothing is made until the team is saved.
    expect(apiMock.mock.calls.some(([p]) => p === "/api/oncall/people/")).toBe(
      false
    )
    fireEvent.click(screen.getByRole("button", { name: "Save team" }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    const [, init] = apiMock.mock.calls.find(
      ([p]) => p === "/api/oncall/teams/"
    )!
    expect(JSON.parse(String(init?.body))).toMatchObject({
      name: "Network",
      fallback_id: "noc",
      rotations: [
        { name: "", member_ids: ["bob", "made"], turn_days: 7, hours_days: [] },
      ],
      hours_days: [],
    })
  })

  it("can have a rotation for the day and one for the night", async () => {
    const onClose = vi.fn()
    show(<TeamDialog team={null} onClose={onClose} />)
    fireEvent.change(await screen.findByLabelText(/^Name/), {
      target: { value: "Network" },
    })
    await pick(/If nobody is on call/, "NOC desk")
    expect(screen.queryByText("Add another rotation")).toBeNull()
    await pick(/Add a person/, "Ann")
    fireEvent.click(screen.getByText("Add another rotation"))
    const night = screen.getByRole("group", { name: "Rotation Night" })
    fireEvent.click(screen.getByRole("button", { name: "Save team" }))
    await within(night).findByText("Add at least one person.")
    fireEvent.click(within(night).getByRole("combobox", { name: /Add a p/ }))
    fireEvent.click(await screen.findByRole("option", { name: "Bob" }))
    fireEvent.click(screen.getByRole("button", { name: "Save team" }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    const [, init] = apiMock.mock.calls.find(
      ([p]) => p === "/api/oncall/teams/"
    )!
    expect(JSON.parse(String(init?.body)).rotations).toMatchObject([
      { name: "Day", member_ids: ["ann"], hours_from: "08:00" },
      { name: "Night", member_ids: ["bob"], hours_to: "08:00" },
    ])
  })

  it("can have other hours on public holidays", async () => {
    me.permissions = { oncallteam: ["view"], holidaycalendar: ["view"] }
    const answer = apiMock.getMockImplementation()!
    apiMock.mockImplementation(async (path, init) =>
      path.startsWith("/api/monitoring/holiday-calendars/")
        ? { count: 1, next: null, results: [{ id: "nl", name: "NL" }] }
        : answer(path, init)
    )
    const onClose = vi.fn()
    show(<TeamDialog team={null} onClose={onClose} />)
    fireEvent.change(await screen.findByLabelText(/^Name/), {
      target: { value: "Network" },
    })
    await pick(/If nobody is on call/, "NOC desk")
    fireEvent.click(screen.getByLabelText("Only on call at certain hours"))
    expect(screen.queryByLabelText("Holidays")).toBeNull()
    await screen.findByRole("combobox", { name: /Public holidays/ })
    await pick(/Public holidays/, "NL")
    fireEvent.click(await screen.findByLabelText("Holidays"))
    fireEvent.click(screen.getByRole("button", { name: "Save team" }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    const [, init] = apiMock.mock.calls.find(
      ([p]) => p === "/api/oncall/teams/"
    )!
    expect(JSON.parse(String(init?.body))).toMatchObject({
      holiday_calendar_id: "nl",
      hours_days: [0, 1, 2, 3, 4, 7],
    })
  })

  it("can have its schedule in PagerDuty", async () => {
    me.permissions = { oncallteam: ["view"], notificationchannel: ["view"] }
    const answer = apiMock.getMockImplementation()!
    apiMock.mockImplementation(async (path, init) => {
      if (path.startsWith("/api/monitoring/channels/"))
        return {
          count: 2,
          next: null,
          results: [
            { id: "pd", name: "Pager", kind: "pagerduty", api_key_set: true },
            { id: "x", name: "No key", kind: "pagerduty", api_key_set: false },
          ],
        }
      if (path === "/api/oncall/pagerduty-schedules/?channel=pd")
        return [{ id: "S3", name: "Core on-call" }]
      return answer(path, init)
    })
    const onClose = vi.fn()
    show(<TeamDialog team={null} onClose={onClose} />)
    fireEvent.change(screen.getByLabelText(/^Name/), {
      target: { value: "Core" },
    })
    await pick(/If nobody is on call/, "NOC desk")
    fireEvent.keyDown(
      await screen.findByRole("combobox", { name: /Schedule kept in/ }),
      { key: "Enter" }
    )
    fireEvent.click(await screen.findByRole("option", { name: "PagerDuty" }))
    expect(screen.queryByText("Rotation")).toBeNull()
    fireEvent.click(screen.getByRole("button", { name: "Save team" }))
    await screen.findByText("Pick a schedule.")
    await pick(/^Schedule(?! kept)/, "Core on-call")
    fireEvent.click(screen.getByRole("button", { name: "Save team" }))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    const [, init] = apiMock.mock.calls.find(
      ([p]) => p === "/api/oncall/teams/"
    )!
    const body = JSON.parse(String(init?.body))
    expect(body).toMatchObject({
      pagerduty_channel_id: "pd",
      pagerduty_schedule: "S3",
    })
    // What Danbyte plans itself is left as it is.
    expect(body).not.toHaveProperty("rotations")
  })
})

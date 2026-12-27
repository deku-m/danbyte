// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { afterEach, expect, it, vi } from "vitest"

import type * as Api from "@/lib/api"
import type { MonitoringAlert } from "@/lib/api"
import { AlertHistoryButton } from "./alert-history"
import type { AlertEvent } from "./alert-history"

const event = (what: AlertEvent["what"], more: Partial<AlertEvent> = {}) => ({
  at: "2026-01-05T08:00:00Z",
  what,
  about: "",
  person: "",
  reasons: [],
  addresses: 0,
  channel: "",
  note: "",
  ...more,
})

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }))
vi.mock("@/lib/api", async (orig) => ({
  ...(await orig<typeof Api>()),
  api: apiMock,
}))

vi.mock("@/lib/use-me", () => ({
  useMe: () => ({ me: { perms: [] }, canDo: () => true }),
}))

afterEach(cleanup)

it("says who was emailed and why, once it is opened", async () => {
  apiMock.mockImplementation((path: string) =>
    Promise.resolve(
      path.endsWith("/history/")
        ? {
            events: [
              event("opened"),
              event("emailed", {
                about: "firing",
                person: "Ann",
                channel: "Mail",
                reasons: [{ team: "Network", reason: "on" }],
              }),
              event("emailed", { about: "reminder", addresses: 2 }),
              event("emailed"),
              event("acknowledged", { person: "Bob", note: "On it" }),
            ],
          }
        : {}
    )
  )
  const a = { id: "1", where: "10.0.0.5", kind: "icmp", template: null }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AlertHistoryButton a={a as MonitoringAlert} />
    </QueryClientProvider>
  )
  const asked = () =>
    apiMock.mock.calls.filter(([p]) => String(p).endsWith("/history/")).length
  expect(asked()).toBe(0)
  fireEvent.click(screen.getByRole("button", { name: "History" }))
  await screen.findByText("Emailed to Ann")
  screen.getByText("On call for Network · Channel Mail")
  screen.getByText("Emailed to 2 addresses")
  screen.getByText("Emailed to somebody on call")
  screen.getByText("Acknowledged by Bob")
  expect(asked()).toBe(1)
})

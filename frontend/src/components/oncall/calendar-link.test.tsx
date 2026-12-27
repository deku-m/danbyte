// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { afterEach, expect, it, vi } from "vitest"

import type * as Api from "@/lib/api"
import { CalendarLinkButton } from "./calendar-link"

const { apiMock } = vi.hoisted(() => ({
  apiMock: vi.fn<(path: string, init?: RequestInit) => Promise<unknown>>(),
}))
vi.mock("@/lib/api", async (orig) => ({
  ...(await orig<typeof Api>()),
  api: apiMock,
}))
vi.mock("@/lib/use-me", () => ({
  useMe: () => ({ me: { perms: [] }, canDo: () => true }),
}))

afterEach(cleanup)

it("makes a link only when asked, and shows it once", async () => {
  apiMock.mockImplementation((path, init) =>
    Promise.resolve(
      !path.endsWith("/calendar-link/")
        ? {}
        : init?.method === "POST"
          ? { path: "/ics?key=k", mine: "/ics?key=k&mine=1", created_at: "x" }
          : { created_at: null }
    )
  )
  const team = {
    id: "t",
    name: "Network",
    color: "#2563eb",
    time_zone: "UTC",
    schedule_from: "danbyte" as const,
    rotations: [],
  }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <CalendarLinkButton team={team} />
    </QueryClientProvider>
  )
  const made = () =>
    apiMock.mock.calls.filter(([, init]) => init?.method === "POST").length
  fireEvent.click(screen.getByRole("button", { name: "Calendar link" }))
  const make = await screen.findByRole("button", { name: "Make a link" })
  await vi.waitFor(() => expect(make).toHaveProperty("disabled", false))
  expect(made()).toBe(0)
  fireEvent.click(make)
  const link = await screen.findByLabelText<HTMLInputElement>("Link")
  expect(link.value).toBe(`${window.location.origin}/ics?key=k`)
  fireEvent.click(screen.getByRole("checkbox"))
  expect(link.value).toMatch(/&mine=1$/)
  expect(made()).toBe(1)
  screen.getByRole("button", { name: "Stop the link" })
})

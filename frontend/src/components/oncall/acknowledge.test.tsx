// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { afterEach, expect, it, vi } from "vitest"

import type * as Api from "@/lib/api"
import { Route } from "@/routes/acknowledge"

const { apiMock } = vi.hoisted(() => ({
  apiMock: vi.fn<(path: string, init?: RequestInit) => Promise<unknown>>(),
}))
vi.mock("@/lib/api", async (orig) => ({
  ...(await orig<typeof Api>()),
  api: apiMock,
}))
vi.mock("@/lib/use-me", () => ({ useMe: () => ({ me: {} }) }))

const answer = (state: string) => ({
  count: 1,
  open: state === "open" ? 1 : 0,
  alerts: [
    {
      target: "10.0.0.5",
      device: "sw1",
      text: "Ping is down",
      severity: "critical",
      state,
    },
  ],
})
const bodies = () =>
  apiMock.mock.calls
    .filter(([path]) => path === "/api/oncall/acknowledge/")
    .map(([, init]) => JSON.parse(String(init?.body)) as object)

afterEach(cleanup)

it("only looks until the button is pressed", async () => {
  window.location.hash = "#the:token"
  apiMock.mockImplementation((_path, init) =>
    Promise.resolve(
      answer(String(init?.body).includes("true") ? "acknowledged" : "open")
    )
  )
  const Page = Route.options.component!
  await (Page as { preload?: () => Promise<void> }).preload?.()
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Page />
    </QueryClientProvider>
  )
  const button = await screen.findByRole("button", { name: "Acknowledge" })
  expect(bodies()).toEqual([{ token: "the:token", confirm: false }])
  fireEvent.click(button)
  await waitFor(() => expect(screen.getByText(/^Done/)).toBeTruthy())
  expect(bodies().at(-1)).toEqual({ token: "the:token", confirm: true })
  expect(screen.queryByRole("button")).toBeNull()
})

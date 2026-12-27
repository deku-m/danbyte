// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { afterEach, expect, it, vi } from "vitest"

import { ApiError } from "@/lib/api"
import type * as Api from "@/lib/api"
import { TestMailButton } from "./test-mail"

const { apiMock } = vi.hoisted(() => ({
  apiMock: vi.fn<(path: string, init?: RequestInit) => Promise<unknown>>(),
}))
vi.mock("@/lib/api", async (orig) => ({
  ...(await orig<typeof Api>()),
  api: apiMock,
}))
vi.mock("@tanstack/react-router", async (orig) => ({
  ...(await orig<object>()),
  useRouterState: (opts: {
    select: (s: { location: { search: object } }) => unknown
  }) => opts.select({ location: { search: {} } }),
}))
vi.mock("@/lib/use-me", () => ({
  useMe: () => ({ me: { perms: [] }, canDo: () => true }),
}))
globalThis.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
}
Element.prototype.scrollIntoView = () => {}

afterEach(cleanup)

it("mails the one person that is picked, and says why it can't", async () => {
  let refuse = true
  apiMock.mockImplementation((_, init) => {
    if (init?.method !== "POST")
      return Promise.resolve({
        people: [
          { id: "ann", name: "Ann", email: "ann@example.com" },
          { id: "bob", name: "Bob", email: "" },
        ],
      })
    return refuse
      ? Promise.reject(new ApiError(400, { detail: "Bob is not reachable." }))
      : Promise.resolve({ address: "ann@example.com" })
  })
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TestMailButton team={{ id: "t", name: "Network" }} />
    </QueryClientProvider>
  )
  const sent = () =>
    apiMock.mock.calls
      .filter(([, i]) => i?.method === "POST")
      .map(([, i]) => JSON.parse(String(i?.body)).contact_id)
  const pick = async (name: RegExp) => {
    fireEvent.click(screen.getByRole("combobox", { name: /To/ }))
    fireEvent.click(await screen.findByRole("option", { name }))
  }
  fireEvent.click(screen.getByRole("button", { name: "Send a test email" }))
  fireEvent.click(await screen.findByRole("button", { name: "Send" }))
  await screen.findByText("Pick a person.")
  expect(sent()).toEqual([])
  await pick(/Bob/)
  fireEvent.click(screen.getByRole("button", { name: "Send" }))
  await screen.findByText("Bob is not reachable.")
  refuse = false
  await pick(/Ann/)
  fireEvent.click(screen.getByRole("button", { name: "Send" }))
  await vi.waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
  expect(sent()).toEqual(["bob", "ann"])
})

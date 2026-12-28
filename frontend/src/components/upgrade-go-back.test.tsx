// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { afterEach, beforeEach, expect, it, vi } from "vitest"

import type { UpgradeJobDetail } from "@/lib/api"
import { UpgradeGoBack } from "@/components/upgrade-go-back"

const api = vi.hoisted(() => vi.fn())
vi.mock("@/lib/api", async (real) => ({ ...(await real<object>()), api }))
vi.mock("@tanstack/react-router", async (real) => ({
  ...(await real<object>()),
  useNavigate: () => vi.fn(),
}))

const LABEL = /Also put the config from before the upgrade back/

function open(over: Partial<UpgradeJobDetail["go_back"]> = {}) {
  const job = {
    id: "u1",
    go_back: {
      failed: 1,
      all: 3,
      failed_no_config: 0,
      all_no_config: 1,
      versions: ["17.6.8"],
      needs_approval: false,
      approval_ended: false,
      why_not: "",
      ...over,
    },
  } as unknown as UpgradeJobDetail
  render(
    <QueryClientProvider client={new QueryClient()}>
      <UpgradeGoBack job={job} />
    </QueryClientProvider>
  )
  fireEvent.click(screen.getByRole("button", { name: "Go back" }))
}

const go = async () => {
  fireEvent.click(screen.getByRole("button", { name: "Go back" }))
  await waitFor(() => expect(api).toHaveBeenCalled())
  return JSON.parse(api.mock.calls[0][1].body)
}

afterEach(cleanup)
beforeEach(() => {
  api.mockReset()
  api.mockResolvedValue({ upgrades: [], skipped: [] })
})

it("puts the config back too, unless that is turned off", async () => {
  open()
  expect(screen.getByText(/since then are lost/)).toBeTruthy()
  expect(await go()).toEqual({ which: "failed", config: true })
})

it("goes back without the config", async () => {
  open()
  fireEvent.click(screen.getByRole("checkbox", { name: LABEL }))
  expect(await go()).toEqual({ which: "failed", config: false })
})

it("says which devices have no saved config", () => {
  open()
  expect(screen.queryByText(/won't go back/)).toBeNull()
  fireEvent.click(screen.getByRole("checkbox", { name: /that succeeded/ }))
  expect(
    screen.getByText(/1 device without a saved config won't go back/)
  ).toBeTruthy()
})

it("offers only the version when no config was saved", async () => {
  open({ failed_no_config: 1 })
  expect(screen.getByRole("checkbox", { name: LABEL })).toHaveProperty(
    "disabled",
    true
  )
  expect(await go()).toEqual({ which: "failed", config: false })
})

it("says why it must be approved first", () => {
  open({ needs_approval: true, approval_ended: true })
  expect(screen.getByText(/approval of this upgrade has ended/)).toBeTruthy()
  cleanup()
  open({ needs_approval: true })
  expect(screen.getByText(/image of the old version was changed/)).toBeTruthy()
})

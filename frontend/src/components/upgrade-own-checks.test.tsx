// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { UpgradeOwnChecks } from "@/components/upgrade-own-checks"

const api = vi.hoisted(() => vi.fn())
const save = vi.hoisted(() => vi.fn())
vi.mock("@/lib/api", async (old) => ({ ...(await old()), api }))
vi.mock("@/lib/api-all", () => ({
  apiAll: () => Promise.resolve({ count: 0, results: [] }),
}))
vi.mock("@/lib/save-object", async (old) => ({
  ...(await old()),
  usePlanTarget: () => null,
  useSaveObject: () => save,
}))
vi.mock("@/lib/use-me", () => ({ useMe: () => ({ canDo: () => true }) }))

const show = (upgrades: boolean) => {
  api.mockResolvedValue({ upgrades })
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <UpgradeOwnChecks platform={{ id: "p", name: "IOS XE" }} />
    </QueryClientProvider>
  )
}

vi.stubGlobal(
  "ResizeObserver",
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
)

beforeEach(() => {
  api.mockReset()
  save.mockReset()
})
afterEach(cleanup)

describe("the checks of your own", () => {
  it("aren't there while upgrades are off", async () => {
    const { container } = show(false)
    await waitFor(() => expect(api).toHaveBeenCalled())
    expect(container.textContent).toBe("")
  })

  it("are added with a command and what its answer must be", async () => {
    save.mockResolvedValue({})
    show(true)
    fireEvent.click(await screen.findByRole("button", { name: "Add check" }))
    const type = (label: RegExp, value: string) =>
      fireEvent.change(screen.getByLabelText(label), { target: { value } })
    type(/^Name/, "Standby")
    type(/^Command/, " show redundancy states ")
    type(/^Text/, "STANDBY HOT")
    fireEvent.submit(screen.getByLabelText(/^Name/).closest("form")!)
    await waitFor(() => expect(save).toHaveBeenCalled())
    expect(save.mock.calls[0][0].payload).toEqual({
      platform_id: "p",
      name: "Standby",
      command: "show redundancy states",
      expect: "contains",
      text: "STANDBY HOT",
      enabled: true,
    })
  })
})

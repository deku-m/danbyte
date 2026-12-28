// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import type { UpgradeDevice } from "@/lib/api"
import { UpgradeReady, upgradeReadyLabel } from "@/components/upgrade-ready"

const api = vi.hoisted(() => vi.fn())
vi.mock("@/lib/api", async (old) => ({ ...(await old()), api }))

afterEach(cleanup)

const show = (d: Partial<UpgradeDevice>) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <UpgradeReady
        jobId="j"
        device={
          { id: "d", device_name: "sw-01", ready: [], ...d } as UpgradeDevice
        }
      />
    </QueryClientProvider>
  )

describe("the readiness of a device", () => {
  it("is one word", () => {
    const label = (
      ready_state: UpgradeDevice["ready_state"],
      ...oks: (boolean | null)[]
    ) =>
      upgradeReadyLabel({
        ready_state,
        ready: oks.map((ok) => ({ key: "x", ok, text: "" })),
      })
    expect(label("")).toBe("")
    expect(label("queued", false)).toBe("Checking")
    expect(label("done", true, null)).toBe("Ready")
    expect(label("done", true, false)).toBe("Not ready")
  })

  it("says what was found, without a log when only Danbyte looked", () => {
    show({
      ready_state: "done",
      ready: [{ key: "address", ok: false, text: "It has no address." }],
    })
    fireEvent.click(screen.getByRole("button", { name: /Not ready/ }))
    expect(screen.getByText("It has no address.")).toBeTruthy()
    expect(screen.getByText("Wrong")).toBeTruthy()
    expect(api).not.toHaveBeenCalled()
  })

  it("asks for the log of the readiness check", async () => {
    api.mockResolvedValue({ log: "", why_not: "Not for you." })
    show({
      ready_state: "done",
      ready: [{ key: "runner", ok: true, text: "It fits." }],
    })
    fireEvent.click(screen.getByRole("button", { name: /^Ready/ }))
    expect(await screen.findByText("Not for you.")).toBeTruthy()
    expect(api).toHaveBeenCalledWith("/api/upgrades/j/log/?row=d&of=ready")
  })
})

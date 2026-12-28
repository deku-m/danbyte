// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { UpgradeReportButton } from "@/components/upgrade-report-dialog"

const api = vi.hoisted(() => vi.fn())
const send = vi.hoisted(() => vi.fn())
vi.mock("@/lib/api", async (old) => ({ ...(await old()), api }))
vi.mock("@/lib/api-all", () => ({
  apiAll: () =>
    Promise.resolve({
      results: [
        { id: "l", name: "Internal", color: "#1d4ed8", is_default: true },
      ],
    }),
}))
vi.mock("@/lib/diagram/export-file", async (old) => ({
  ...(await old()),
  sendPdf: send,
}))
vi.mock("@/lib/save-object", async (old) => ({
  ...(await old()),
  usePlanTarget: () => null,
}))
vi.stubGlobal(
  "ResizeObserver",
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
)
afterEach(cleanup)

describe("the report of an upgrade", () => {
  it("has the sections, the cover and the default label", async () => {
    api.mockImplementation((url?: string) =>
      Promise.resolve(
        url?.includes("print=1") ? { url: "/kept/" } : { mode: "now" }
      )
    )
    render(
      <QueryClientProvider client={new QueryClient()}>
        <UpgradeReportButton upgrade={{ id: "u", name: "To 17.9.5" }} />
      </QueryClientProvider>
    )
    fireEvent.click(screen.getByRole("button", { name: /PDF report/ }))
    fireEvent.click(await screen.findByLabelText("Your own checks"))
    fireEvent.click(screen.getByLabelText("Cover page"))
    fireEvent.click(screen.getByRole("button", { name: "Download" }))
    await waitFor(() => expect(send).toHaveBeenCalled())
    const [url, init] = api.mock.calls.find(([u]) => u?.includes("print=1"))!
    expect(url).toBe("/api/upgrades/u/report/?print=1")
    expect(JSON.parse(init.body)).toEqual({
      title: "To 17.9.5",
      sections: ["upgrade", "devices", "checks"],
      options: {
        paper: "a4",
        orientation: "portrait",
        cover: true,
        sensitivity_label: "l",
      },
    })
    expect(send.mock.calls[0][0]).toBe("/kept/")
  })
})

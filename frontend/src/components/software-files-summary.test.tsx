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

import { SoftwareFilesSummary } from "@/components/software-files-summary"

const api = vi.hoisted(() => vi.fn())
vi.mock("@/lib/api", async (old) => ({ ...(await old()), api }))
vi.mock("@/lib/use-me", () => ({
  useMe: () => ({ me: {}, canDo: () => true }),
}))

const file = (id: string, needed = "", removable = true) => ({
  id,
  version: id,
  file_name: `${id}.bin`,
  platform: "IOS XE",
  bytes: 1_000_000,
  needed,
  removable,
})
const answer = (files: ReturnType<typeof file>[]) => ({
  count: files.length,
  bytes: files.length * 1_000_000,
  free_bytes: 5_000_000,
  files,
})
const show = (files: ReturnType<typeof file>[]) => {
  api.mockImplementation((url?: string) =>
    Promise.resolve(
      url?.endsWith("/files/")
        ? answer(files)
        : { removed: 1, bytes: 1_000_000, kept: [] }
    )
  )
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SoftwareFilesSummary />
    </QueryClientProvider>
  )
}

beforeEach(() => api.mockReset())
afterEach(cleanup)

describe("the attached files", () => {
  it("says what they take and what nothing needs", async () => {
    show([file("17.6.8"), file("17.9.5", "It is in use.")])
    expect(await screen.findByText(/2 files attached/)).toBeTruthy()
    expect(screen.getByText(/Nothing needs 1 file of/)).toBeTruthy()
  })

  it("removes only what isn't needed, unless you tick more", async () => {
    show([file("17.6.8"), file("17.9.5", "It is in use.")])
    fireEvent.click(await screen.findByRole("button", { name: /Clean up/ }))
    expect(await screen.findByText("It is in use.")).toBeTruthy()
    const more = screen.getByRole("checkbox", { name: "Remove 17.9.5.bin" })
    fireEvent.click(more)
    expect(screen.getByRole("button", { name: /^Remove 2 files/ })).toBeTruthy()
    fireEvent.click(screen.getByRole("checkbox", { name: "Remove 17.9.5.bin" }))
    fireEvent.click(screen.getByRole("button", { name: /^Remove 1 file/ }))
    await waitFor(() =>
      expect(api).toHaveBeenCalledWith("/api/software-images/remove-files/", {
        method: "POST",
        body: JSON.stringify({ ids: ["17.6.8"] }),
      })
    )
  })

  it("has no button for who may not remove any", async () => {
    show([file("17.6.8", "", false)])
    expect(await screen.findByText(/1 file attached/)).toBeTruthy()
    expect(screen.queryByRole("button")).toBeNull()
  })
})

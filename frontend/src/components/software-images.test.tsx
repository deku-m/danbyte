// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react"
import type { ReactNode } from "react"
import { afterEach, describe, expect, it, vi } from "vitest"

import type { SoftwareImage } from "@/lib/api"
import { SoftwareImageStatusBadge } from "@/components/cells/software-image-status"
import {
  SoftwareVersionText,
  softwareVersionLabel,
  targetSetForLabel,
} from "@/components/cells/software-version-cell"
import {
  RunningCount,
  buildSoftwareImageColumns,
} from "@/components/columns/software-image-columns"

vi.mock("@tanstack/react-router", async (orig) => ({
  ...(await orig<object>()),
  Link: ({
    children,
    to,
    search,
  }: {
    children: ReactNode
    to: string
    search?: Record<string, string>
  }) => (
    <a href={`${to}?${new URLSearchParams(search).toString()}`}>{children}</a>
  ),
}))

afterEach(cleanup)

const IMAGE = {
  id: "i1",
  platform: { id: "p1", name: "IOS-XE" },
  version: "17.9.5",
  status: "blocked",
  device_types: [],
  device_count: 3,
  vm_count: 0,
  tags: [],
} as unknown as SoftwareImage

describe("software images", () => {
  it("links the devices that run the version", () => {
    render(<RunningCount image={IMAGE} kind="devices" />)
    expect(screen.getByText("3").getAttribute("href")).toBe(
      "/devices?platform=p1&software_version=17.9.5"
    )
  })

  it("links nothing when no virtual machine runs it", () => {
    render(<RunningCount image={IMAGE} kind="virtual-machines" />)
    expect(screen.getByText("0").tagName).toBe("SPAN")
  })

  it("shows the status as a word", () => {
    render(<SoftwareImageStatusBadge status="blocked" />)
    expect(screen.getByText("Blocked").dataset.variant).toBe("destructive")
  })

  it("leaves a column out where the page already says it", () => {
    const ids = buildSoftwareImageColumns({ omit: ["platform"] }).map(
      (c) => c.id
    )
    expect(ids).toContain("version")
    expect(ids).not.toContain("platform")
  })
})

describe("software target", () => {
  it("says what set the target", () => {
    expect(targetSetForLabel(undefined)).toBe("")
    expect(targetSetForLabel([])).toBe("")
    expect(targetSetForLabel(["site"])).toBe("Target set for this site")
    expect(targetSetForLabel(["site", "role", "device_type"])).toBe(
      "Target set for this site, role and device type"
    )
  })

  it("shows the version and the target", () => {
    render(<SoftwareVersionText version="1" target="2" />)
    expect(screen.getByText(softwareVersionLabel("1", "2"))).toBeTruthy()
  })
})

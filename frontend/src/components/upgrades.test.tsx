import { describe, expect, it } from "vitest"

import {
  isUpgradeActive,
  upgradeStatusLabel,
} from "@/components/cells/upgrade-status"
import {
  buildUpgradeColumns,
  buildUpgradeDeviceColumns,
} from "@/components/columns/upgrade-columns"
import { INTEGRATION_CARDS } from "@/components/settings/integration-catalog"
import { integrationKeysFor } from "@/components/integration-gate"

describe("software upgrades", () => {
  it("keeps looking while a device can still start or end", () => {
    const c = { running: 0 }
    expect(isUpgradeActive({ status: "scheduled", counts: c })).toBe(true)
    expect(isUpgradeActive({ status: "paused", counts: c })).toBe(false)
    expect(
      isUpgradeActive({ status: "cancelled", counts: { running: 1 } })
    ).toBe(true)
  })

  it("names a status as people do", () => {
    expect(upgradeStatusLabel("waiting")).toBe("Waiting for approval")
  })

  it("has every column once", () => {
    for (const cols of [
      buildUpgradeColumns(),
      buildUpgradeDeviceColumns("2"),
    ]) {
      const ids = cols.map((c) => c.id)
      expect(new Set(ids).size).toBe(ids.length)
    }
  })

  it("is off by a switch, and its pages follow it", () => {
    expect(INTEGRATION_CARDS.map((c) => c.key)).toContain("upgrades_enabled")
    expect(integrationKeysFor("/upgrades/new")).toEqual(["upgrades"])
  })
})

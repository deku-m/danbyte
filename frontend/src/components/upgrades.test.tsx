import { describe, expect, it } from "vitest"

import {
  isUpgradeActive,
  isUpgradeOver,
  upgradeStatusLabel,
} from "@/components/cells/upgrade-status"
import {
  buildUpgradeColumns,
  buildUpgradeDeviceColumns,
} from "@/components/columns/upgrade-columns"
import type { UpgradeFinding, UpgradeDeviceStep } from "@/lib/api"
import { upgradeCheckLabel } from "@/components/upgrade-check"
import { upgradeStepLabel } from "@/components/upgrade-progress"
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
    expect(isUpgradeOver({ status: "waiting" })).toBe(false)
    expect(isUpgradeOver({ status: "paused" })).toBe(false)
    expect(isUpgradeOver({ status: "failed" })).toBe(true)
  })

  it("names a status as people do", () => {
    expect(upgradeStatusLabel("waiting")).toBe("Waiting for approval")
  })

  it("says what the check after came to", () => {
    const f = (ok: boolean | null): UpgradeFinding => ({
      key: "checks",
      ok,
      text: "",
      names: [],
      more: 0,
    })
    const label = (
      status: "running" | "failed" | "succeeded",
      ...oks: (boolean | null)[]
    ) => upgradeCheckLabel({ status, findings: oks.map(f) })
    expect(label("running")).toBe("")
    expect(label("running", true, false)).toBe("Not yet")
    expect(label("failed", true, false)).toBe("Not as before")
    expect(label("succeeded", true, null)).toBe("As before")
    expect(label("succeeded", null, null)).toBe("Not checked")
  })

  it("says at which step a device is", () => {
    const steps = (...states: UpgradeDeviceStep["state"][]) =>
      states.map((state): UpgradeDeviceStep => ({
        key: "copy",
        label: "",
        state,
        at: null,
      }))
    expect(upgradeStepLabel([])).toBe("")
    expect(upgradeStepLabel(steps("done", "busy", "waiting"))).toBe("2 of 3")
    expect(upgradeStepLabel(steps("done", "skipped", "failed"))).toBe("3 of 3")
    expect(upgradeStepLabel(steps("done", "unknown", "done"))).toBe("3 of 3")
  })

  it("shows when it starts, in the list", () => {
    const col = buildUpgradeColumns().find((c) => c.id === "start_at")
    expect(col?.header).toBe("Start at")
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

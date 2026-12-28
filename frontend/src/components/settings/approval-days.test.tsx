// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { afterEach, expect, it, vi } from "vitest"

import { ApprovalDays } from "@/components/settings/approval-days"

afterEach(cleanup)

it("saves a whole number of days, and only when it changed", () => {
  const save = vi.fn()
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ApprovalDays days={30} onSave={save} busy={false} />
    </QueryClientProvider>
  )
  const field = screen.getByLabelText<HTMLInputElement>(/approval counts/)
  const type = (value: string) => {
    fireEvent.change(field, { target: { value } })
    fireEvent.blur(field)
  }
  for (const wrong of ["", "-1", "366", "1.5", "30"]) type(wrong)
  expect(save).not.toHaveBeenCalled()
  expect(field.value).toBe("30")
  type("0")
  expect(save).toHaveBeenCalledWith(0)
})

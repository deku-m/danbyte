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

import type { SoftwareImage } from "@/lib/api"
import { SoftwareImageForm } from "@/components/software-image-form"

const { api, apiUpload, save } = vi.hoisted(() => ({
  api: vi.fn(),
  apiUpload: vi.fn(),
  save: vi.fn(),
}))
vi.mock("@/lib/api", async (old) => ({ ...(await old()), api, apiUpload }))
vi.mock("@/lib/api-all", () => ({ apiAll: async () => ({ results: [] }) }))
vi.mock("@/lib/save-object", async (old) => ({
  ...(await old<object>()),
  useSaveObject: () => save,
  usePlanTarget: () => null,
}))
vi.mock("@tanstack/react-router", async (old) => ({
  ...(await old<object>()),
  useRouter: () => ({ history: {}, state: { location: {} } }),
  useRouterState: () => undefined,
  useLocation: () => ({ pathname: "/" }),
  useNavigate: () => vi.fn(),
}))
vi.mock("@/components/custom-field-inputs", () => ({
  CustomFieldInputs: () => null,
}))
vi.mock("@/components/device-type-picker", () => ({
  DeviceTypePicker: () => null,
}))

const IMAGE = {
  id: "i1",
  platform: { id: "p1", name: "IOS-XE" },
  version: "17.9.5",
  status: "allowed",
  file_name: "old.bin",
  size_bytes: 10,
  checksum: "a".repeat(128),
  source_url: "",
  release_notes_url: "",
  description: "",
  device_types: [],
  tags: [],
  custom_fields: {},
  has_file: false,
} as unknown as SoftwareImage

const onSaved = vi.fn()
const show = (image: SoftwareImage) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SoftwareImageForm image={image} onSaved={onSaved} onCancel={vi.fn()} />
    </QueryClientProvider>
  )
const pick = (name: string) =>
  fireEvent.change(
    screen.getByLabelText("File on this computer", { selector: "input" }),
    { target: { files: [new File(["abc"], name)] } }
  )
const submit = () =>
  fireEvent.click(screen.getByRole("button", { name: "Save changes" }))

beforeEach(() => {
  vi.clearAllMocks()
  save.mockResolvedValue(IMAGE)
  apiUpload.mockResolvedValue({ ...IMAGE, has_file: true })
})
afterEach(cleanup)

describe("a file for a software image", () => {
  it("is sent after the image is saved, with the checksum to compare", async () => {
    show(IMAGE)
    pick("new.bin")
    expect(screen.getByDisplayValue("new.bin")).toBeTruthy()
    submit()
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    const { payload } = save.mock.calls[0][0]
    expect(payload.file_name).toBe("new.bin")
    expect(payload).not.toHaveProperty("checksum")
    const [url, body] = apiUpload.mock.calls[0]
    expect(url).toBe("/api/software-images/i1/file/")
    expect(body.get("file").name).toBe("new.bin")
    expect(body.get("checksum")).toBe("a".repeat(128))
  })

  it("doesn't compare a new file with the checksum of the last one", async () => {
    show({ ...IMAGE, has_file: true })
    pick("new.bin")
    submit()
    await waitFor(() => expect(apiUpload).toHaveBeenCalled())
    expect(apiUpload.mock.calls[0][1].has("checksum")).toBe(false)
  })

  it("goes only when the form is saved", async () => {
    api.mockResolvedValue(IMAGE)
    show({ ...IMAGE, has_file: true })
    fireEvent.click(screen.getByRole("button", { name: "Remove the file" }))
    expect(api).not.toHaveBeenCalled()
    submit()
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
    expect(api).toHaveBeenCalledWith("/api/software-images/i1/file/", {
      method: "DELETE",
    })
    expect(apiUpload).not.toHaveBeenCalled()
  })
})

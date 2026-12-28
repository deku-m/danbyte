import { useMemo, useState } from "react"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { toast } from "sonner"

import { api } from "@/lib/api"
import type { UpgradeOwnCheck, UpgradeOwnCheckWritePayload } from "@/lib/api"
import { apiAll } from "@/lib/api-all"
import { apiErrorToast } from "@/lib/api-toast"
import { useSaveObject } from "@/lib/save-object"
import { useMe } from "@/lib/use-me"
import { buildUpgradeOwnCheckColumns } from "@/components/columns/upgrade-own-check-columns"
import { ConfirmDialog } from "@/components/confirm-dialog"
import { DataTable } from "@/components/data-table"
import {
  FormCheckbox,
  FormFooter,
  FormSelect,
  FormText,
  useFieldErrors,
} from "@/components/forms"
import { Loading } from "@/components/loading"
import { QueryError } from "@/components/query-error"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

const EXPECT = [
  { value: "contains", label: "Contains the text" },
  { value: "lacks", label: "Doesn't contain the text" },
  { value: "lines", label: "Has at least as many lines as before" },
]

/** The checks of the operator's own that an upgrade of a platform does before
 * and after the install (#395). Nothing while upgrades are off. */
export function UpgradeOwnChecks({
  platform,
}: {
  platform: { id: string; name: string }
}) {
  const { canDo } = useMe()
  const on = useQuery({
    // Shared with the sidebar, which already holds it.
    queryKey: ["integrations-enabled"],
    queryFn: () => api<Record<string, boolean>>("/api/integrations/enabled/"),
    staleTime: 5 * 60_000,
  })
  if (!on.data?.upgrades || !canDo("upgradecheck", "view")) return null
  return <Checks platform={platform} />
}

function Checks({ platform }: { platform: { id: string; name: string } }) {
  const { canDo } = useMe()
  const qc = useQueryClient()
  const [editing, setEditing] = useState<UpgradeOwnCheck | null>(null)
  const [open, setOpen] = useState(false)
  const [deleting, setDeleting] = useState<UpgradeOwnCheck | null>(null)
  const canEdit = canDo("upgradecheck", "change")
  const canDelete = canDo("upgradecheck", "delete")
  const q = useQuery({
    queryKey: ["upgrade-checks", platform.id],
    queryFn: () =>
      apiAll<UpgradeOwnCheck>(`/api/upgrade-checks/?platform=${platform.id}`),
  })
  const remove = useMutation({
    mutationFn: () =>
      api<void>(`/api/upgrade-checks/${deleting!.id}/`, { method: "DELETE" }),
    onSuccess: () => {
      toast.success("Deleted check")
      qc.invalidateQueries({ queryKey: ["upgrade-checks"] })
      setDeleting(null)
    },
    onError: (err) => apiErrorToast(err),
  })
  const columns = useMemo(
    () =>
      buildUpgradeOwnCheckColumns({
        actions: {
          onEdit: (c) => {
            setEditing(c)
            setOpen(true)
          },
          canEdit: (c) => c.permissions?.change ?? canEdit,
          onDelete: setDeleting,
          canDelete: (c) => c.permissions?.delete ?? canDelete,
        },
      }),
    [canEdit, canDelete]
  )
  const rows = q.data?.results ?? []
  return (
    <section className="space-y-2">
      <div className="flex min-h-8 items-center justify-between gap-2">
        <h2 className="text-sm font-medium">Upgrade checks</h2>
        {canDo("upgradecheck", "add") && (
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              setEditing(null)
              setOpen(true)
            }}
          >
            Add check
          </Button>
        )}
      </div>
      <p className="text-sm text-muted-foreground">
        Commands of your own that your automation runs on each device before and
        after its upgrade. When one doesn't pass before, nothing is installed.
      </p>
      {q.isLoading ? (
        <Loading />
      ) : q.isError ? (
        <QueryError error={q.error} />
      ) : rows.length > 0 ? (
        <DataTable
          data={rows}
          columns={columns}
          tableId="platform-upgrade-checks"
          flexColumn="expect"
          embedded
        />
      ) : null}
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>
              {editing ? "Edit check" : `Add check for ${platform.name}`}
            </DialogTitle>
            <DialogDescription>
              Danbyte refuses a command that could change something.
            </DialogDescription>
          </DialogHeader>
          {open && (
            <CheckForm
              key={editing?.id ?? "new"}
              platformId={platform.id}
              check={editing}
              onDone={() => setOpen(false)}
            />
          )}
        </DialogContent>
      </Dialog>
      <ConfirmDialog
        open={!!deleting}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={`Delete the check ${deleting?.name ?? ""}?`}
        description="The next upgrades go without it."
        pending={remove.isPending}
        writes="DELETE /api/upgrade-checks/{}/"
        onConfirm={() => remove.mutate()}
      />
    </section>
  )
}

function CheckForm({
  platformId,
  check,
  onDone,
}: {
  platformId: string
  check: UpgradeOwnCheck | null
  onDone: () => void
}) {
  const qc = useQueryClient()
  const saveObject = useSaveObject()
  const { fieldErrors, handleApiError } = useFieldErrors()
  const [name, setName] = useState(check?.name ?? "")
  const [command, setCommand] = useState(check?.command ?? "")
  const [expect, setExpect] = useState<string>(check?.expect ?? "contains")
  const [text, setText] = useState(check?.text ?? "")
  const [enabled, setEnabled] = useState(check?.enabled ?? true)
  const counts = expect === "lines"
  const save = useMutation({
    mutationFn: () => {
      const payload: UpgradeOwnCheckWritePayload = {
        platform_id: platformId,
        name: name.trim(),
        command: command.trim(),
        expect: expect as UpgradeOwnCheck["expect"],
        text: counts ? "" : text.trim(),
        enabled,
      }
      return saveObject<UpgradeOwnCheck>({
        objectType: "integrations.upgradecheck",
        endpoint: "/api/upgrade-checks/",
        id: check?.id,
        base: check ?? undefined,
        payload,
      })
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["upgrade-checks"] })
      toast.success(check ? "Updated check" : "Added check")
      onDone()
    },
    onError: (err) => {
      const msg = handleApiError(err)
      if (msg) toast.error(msg)
    },
  })
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        save.mutate()
      }}
      className="@container grid gap-4"
    >
      <FormText
        label="Name"
        required
        autoFocus
        value={name}
        onChange={setName}
        placeholder="BGP neighbours are up"
        error={fieldErrors.name}
      />
      <FormText
        label="Command"
        required
        mono
        value={command}
        onChange={setCommand}
        placeholder="show ip bgp summary | include Estab"
        info="It begins with show, display, get, dir or info. After | only a filter can come."
        error={fieldErrors.command}
      />
      <FormSelect
        label="The answer"
        value={expect}
        onChange={(v) => setExpect(v ?? "contains")}
        options={EXPECT}
        error={fieldErrors.expect}
      />
      {!counts && (
        <FormText
          label="Text"
          required
          mono
          value={text}
          onChange={setText}
          info="Capitals count."
          error={fieldErrors.text}
        />
      )}
      <FormCheckbox
        label="Use it in upgrades"
        checked={enabled}
        onChange={setEnabled}
      />
      <FormFooter
        onCancel={onDone}
        submitting={save.isPending}
        submitLabel={check ? "Save changes" : "Add check"}
        disabled={!name.trim() || !command.trim() || (!counts && !text.trim())}
      />
    </form>
  )
}

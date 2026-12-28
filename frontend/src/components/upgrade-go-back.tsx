import { useMutation, useQueryClient } from "@tanstack/react-query"
import { useNavigate } from "@tanstack/react-router"
import { Undo2 } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"

import { api } from "@/lib/api"
import type { UpgradeJobDetail } from "@/lib/api"
import { apiErrorToast } from "@/lib/api-toast"
import { ConfirmDialog } from "@/components/confirm-dialog"
import { FormCheckbox } from "@/components/forms"
import { Button } from "@/components/ui/button"

const plural = (n: number) => (n === 1 ? "1 device" : `${n} devices`)

/** Puts devices back on the version they came from, in a new upgrade that
 * starts right away. */
export function UpgradeGoBack({ job: j }: { job: UpgradeJobDetail }) {
  const {
    failed,
    all,
    versions,
    needs_approval: waits,
    approval_ended: ended,
  } = j.go_back
  const [open, setOpen] = useState(false)
  const [every, setEvery] = useState(false)
  const [config, setConfig] = useState(true)
  const nav = useNavigate()
  const qc = useQueryClient()
  const which = every || !failed ? "all" : "failed"
  const count = which === "all" ? all : failed
  // Their runner didn't save the config on them before the upgrade.
  const without =
    which === "all" ? j.go_back.all_no_config : j.go_back.failed_no_config
  const canConfig = without < count

  const go = useMutation({
    mutationFn: () =>
      api<{
        upgrades: { id: string; name: string; status: string }[]
        skipped: { device: string; why: string }[]
      }>(`/api/upgrades/${j.id}/go-back/`, {
        method: "POST",
        body: JSON.stringify({ which, config: config && canConfig }),
      }),
    onSuccess: (r) => {
      setOpen(false)
      qc.invalidateQueries({ queryKey: ["upgrades"] })
      qc.invalidateQueries({ queryKey: ["upgrade", j.id] })
      if (r.skipped.length)
        toast.warning(`${plural(r.skipped.length)} can't go back`, {
          description: r.skipped
            .slice(0, 5)
            .map((s) => `${s.device}: ${s.why}`)
            .join(" "),
        })
      // With several old versions there is an upgrade for each: they are all
      // linked on this page.
      if (r.upgrades.length === 1)
        nav({ to: "/upgrades/$id", params: { id: r.upgrades[0].id } })
    },
    onError: (e) => {
      apiErrorToast(e)
      setOpen(false)
      qc.invalidateQueries({ queryKey: ["upgrade", j.id] })
    },
  })

  return (
    <>
      <Button
        size="sm"
        variant="outline"
        onClick={() => {
          setEvery(false)
          setConfig(true)
          setOpen(true)
        }}
      >
        <Undo2 className="h-3.5 w-3.5" /> Go back
      </Button>
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title={`Put ${plural(count)} back on ${versions.join(" or ")}?`}
        description={`Danbyte makes a new upgrade to the old version${
          waits
            ? `. It must be approved first, because ${
                ended
                  ? "the approval of this upgrade has ended"
                  : "the image of the old version was changed or added after this upgrade was approved"
              }.`
            : " and starts it right away, also outside a maintenance."
        } The devices restart.`}
        confirmLabel="Go back"
        pendingLabel="Starting…"
        pending={go.isPending}
        writes="POST /api/upgrades/{}/go-back/"
        onConfirm={() => go.mutate()}
      >
        {failed > 0 && all > failed && (
          <FormCheckbox
            label={`Also the ${plural(all - failed)} that succeeded`}
            checked={every}
            onChange={setEvery}
          />
        )}
        <FormCheckbox
          label="Also put the config from before the upgrade back"
          hint={
            !canConfig
              ? "Not possible: it wasn't saved on the device before the upgrade."
              : config
                ? `Changes made to the config since then are lost.${
                    without
                      ? ` ${plural(without)} without a saved config won't go back.`
                      : ""
                  }`
                : "The old version can refuse settings that the newer one wrote."
          }
          checked={config && canConfig}
          onChange={setConfig}
          disabled={!canConfig}
        />
      </ConfirmDialog>
    </>
  )
}

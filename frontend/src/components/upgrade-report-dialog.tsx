import { useState } from "react"
import { useMutation, useQuery } from "@tanstack/react-query"
import { FileText } from "lucide-react"
import { toast } from "sonner"

import { api } from "@/lib/api"
import type { SensitivityLabelRef } from "@/lib/api"
import { apiAll } from "@/lib/api-all"
import {
  exportFileName,
  openPrintTab,
  sendPdf,
} from "@/lib/diagram/export-file"
import {
  FormCheckbox,
  FormCombobox,
  FormFooter,
  FormSelect,
  FormText,
  useFieldErrors,
} from "@/components/forms"
import { Loading } from "@/components/loading"
import { initialLabel } from "@/components/object-report"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

/**
 * The report of a software upgrade (api/reports/kinds/upgrade.py,
 * docs/features/software-upgrades.md): the sections somebody ticks, with
 * the cover and the sensitivity label that every report can have.
 */

const SECTIONS = [
  { key: "upgrade", label: "The upgrade" },
  { key: "devices", label: "Devices" },
  { key: "checks", label: "Checks after the install" },
  { key: "own", label: "Your own checks" },
]

interface Upgrade {
  id: string
  name: string
}

export function UpgradeReportButton({ upgrade }: { upgrade: Upgrade }) {
  const [open, setOpen] = useState(false)
  // The labels this reader may mark with; none when they may not view any.
  const labels = useQuery({
    queryKey: ["sensitivity-labels-picker"],
    queryFn: () =>
      apiAll<SensitivityLabelRef>("/api/sensitivity-labels/?picker=1").then(
        (r) => r.results,
        () => [] as SensitivityLabelRef[]
      ),
    enabled: open,
    staleTime: 60_000,
  })
  return (
    <>
      <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
        <FileText />
        PDF report…
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent size="lg">
          <DialogHeader>
            <DialogTitle>PDF report</DialogTitle>
            <DialogDescription>{upgrade.name}</DialogDescription>
          </DialogHeader>
          {labels.isPending ? (
            <Loading />
          ) : (
            <ReportForm
              upgrade={upgrade}
              labels={labels.data ?? []}
              onDone={() => setOpen(false)}
            />
          )}
        </DialogContent>
      </Dialog>
    </>
  )
}

function ReportForm({
  upgrade,
  labels,
  onDone,
}: {
  upgrade: Upgrade
  labels: SensitivityLabelRef[]
  onDone: () => void
}) {
  const { fieldErrors, handleApiError } = useFieldErrors()
  const [title, setTitle] = useState(upgrade.name)
  const [sections, setSections] = useState(SECTIONS.map((s) => s.key))
  const [paper, setPaper] = useState("a4")
  const [orientation, setOrientation] = useState("portrait")
  const [cover, setCover] = useState(false)
  const [label, setLabel] = useState(() => initialLabel(null, labels))

  const url = `/api/upgrades/${upgrade.id}/report/`
  const post = JSON.stringify({
    title: title.trim(),
    sections,
    options: { paper, orientation, cover, sensitivity_label: label },
  })
  const estimate = useQuery({
    queryKey: ["upgrade-report-estimate", upgrade.id, sections.join()],
    queryFn: () =>
      api<{ mode: "now" | "too_large"; detail?: string }>(`${url}?estimate=1`, {
        method: "POST",
        body: JSON.stringify({ sections }),
      }),
    enabled: sections.length > 0,
  })
  const tooLarge = estimate.data?.mode === "too_large"

  const make = useMutation({
    mutationFn: async (print: boolean) => {
      const tab = print ? openPrintTab() : null
      try {
        const r = await api<{ url: string }>(`${url}?print=1`, {
          method: "POST",
          body: post,
        })
        sendPdf(r.url, {
          print,
          tab,
          fileName: exportFileName(title || upgrade.name, "pdf"),
        })
      } catch (err) {
        tab?.close()
        throw err
      }
    },
    onSuccess: onDone,
    onError: (err) => {
      const msg = handleApiError(err)
      if (msg) toast.error(msg)
    },
  })

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        if (sections.length && !tooLarge) make.mutate(false)
      }}
      className="grid gap-4"
    >
      <FormText
        label="Title"
        value={title}
        onChange={setTitle}
        error={fieldErrors.title}
      />
      <div className="grid gap-2">
        {SECTIONS.map((s) => (
          <FormCheckbox
            key={s.key}
            label={s.label}
            checked={sections.includes(s.key)}
            onChange={(on) =>
              setSections((cur) =>
                SECTIONS.map((x) => x.key).filter((k) =>
                  k === s.key ? on : cur.includes(k)
                )
              )
            }
          />
        ))}
      </div>
      <div className="grid grid-cols-2 gap-3">
        <FormSelect
          label="Paper"
          value={paper}
          onChange={(v) => setPaper(v ?? "a4")}
          options={[
            { value: "a4", label: "A4" },
            { value: "letter", label: "Letter" },
            { value: "a3", label: "A3" },
          ]}
        />
        <FormSelect
          label="Orientation"
          value={orientation}
          onChange={(v) => setOrientation(v ?? "portrait")}
          options={[
            { value: "portrait", label: "Portrait" },
            { value: "landscape", label: "Landscape" },
          ]}
        />
      </div>
      {labels.length > 0 && (
        <FormCombobox
          label="Sensitivity label"
          value={label}
          onChange={setLabel}
          noneLabel="None"
          placeholder="None"
          searchPlaceholder="Search labels…"
          emptyText="No labels."
          options={labels.map((l) => ({
            value: l.id,
            label: l.name,
            color: l.color,
            icon: l.icon,
            badge: true,
          }))}
        />
      )}
      <FormCheckbox label="Cover page" checked={cover} onChange={setCover} />
      {tooLarge && (
        <p className="text-sm text-destructive">{estimate.data?.detail}</p>
      )}
      <FormFooter
        onCancel={onDone}
        submitting={make.isPending}
        submitLabel="Download"
        submittingLabel="Making…"
        disabled={!sections.length || tooLarge}
        secondary={
          <Button
            type="button"
            variant="outline"
            disabled={!sections.length || tooLarge || make.isPending}
            onClick={() => make.mutate(true)}
          >
            Print
          </Button>
        }
      />
    </form>
  )
}

import { useRef } from "react"
import { X } from "lucide-react"

import { formatBytes } from "@/lib/api"
import { ProgressBar } from "@/components/background-run"
import { OutsideSet } from "@/components/change-sets/outside-set"
import { Button } from "@/components/ui/button"

/** Choose the file of a software image on this computer. It is uploaded when
 * the form is saved. */
export function SoftwareFileField({
  file,
  attached,
  sent,
  onPick,
  onRemove,
  error,
}: {
  /** Chosen just now. */
  file: File | null
  /** The name of what is attached already, null without. */
  attached: string | null
  /** Bytes that went up so far, null while nothing is sent. */
  sent: number | null
  onPick: (file: File | null) => void
  /** Take the attached one away when the form is saved. */
  onRemove: () => void
  error?: string
}) {
  const input = useRef<HTMLInputElement>(null)
  const busy = sent !== null
  return (
    <div className="grid min-w-0 gap-1.5">
      <span className="text-sm font-medium">File on this computer</span>
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <input
          ref={input}
          type="file"
          className="hidden"
          aria-label="File on this computer"
          onChange={(e) => {
            const picked = e.target.files?.[0]
            // So that the same file can be chosen again.
            e.target.value = ""
            if (picked) onPick(picked)
          }}
        />
        <OutsideSet what="Files">
          {(blocked) => (
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={blocked || busy}
              onClick={() => input.current?.click()}
            >
              Browse…
            </Button>
          )}
        </OutsideSet>
        <span className="min-w-0 flex-1 text-xs break-all">
          {file ? (
            <>
              <span className="font-mono">{file.name}</span>{" "}
              <span className="num text-muted-foreground">
                ({formatBytes(file.size)})
              </span>
            </>
          ) : attached !== null ? (
            <>
              Attached: <span className="font-mono">{attached}</span>
            </>
          ) : (
            <span className="text-muted-foreground">No file attached</span>
          )}
        </span>
        {(file || attached !== null) && !busy && (
          <Button
            type="button"
            size="icon"
            variant="ghost"
            className="h-7 w-7"
            aria-label={file ? "Don't attach this file" : "Remove the file"}
            onClick={() => (file ? onPick(null) : onRemove())}
          >
            <X className="h-3.5 w-3.5" />
          </Button>
        )}
      </div>
      {file && busy && (
        <div className="grid gap-1">
          <ProgressBar run={{ done: sent, total: file.size }} />
          <span className="num text-xs text-muted-foreground">
            {sent < file.size
              ? `${formatBytes(sent) || "0 B"} of ${formatBytes(file.size)} sent`
              : "Sent. Danbyte checks the file now…"}
          </span>
        </div>
      )}
      {error ? (
        <p role="alert" className="text-xs text-destructive">
          {error}
        </p>
      ) : (
        <p className="text-xs text-muted-foreground">
          Danbyte keeps it, measures the checksum, and gives it to the devices.
          At most 8 GB.
        </p>
      )}
    </div>
  )
}

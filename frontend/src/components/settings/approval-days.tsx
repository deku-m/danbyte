import { useEffect, useId, useState } from "react"

import { PageGate } from "@/components/change-sets/write-gate"
import { InfoTip } from "@/components/ui/info-tip"
import { Input } from "@/components/ui/input"

/** How long the approval of a software upgrade counts. Saved when the field is
 * left, like the switches around it. */
export function ApprovalDays({
  days,
  onSave,
  busy,
}: {
  days: number
  onSave: (days: number) => void
  busy: boolean
}) {
  const id = useId()
  const [text, setText] = useState(String(days))
  useEffect(() => setText(String(days)), [days])

  function commit() {
    const n = Number(text)
    if (text.trim() === "" || !Number.isInteger(n) || n < 0 || n > 365)
      setText(String(days))
    else if (n !== days) onSave(n)
  }

  return (
    <div className="mt-1.5 flex items-center gap-2 text-xs">
      <label htmlFor={id}>An approval counts for</label>
      <PageGate>
        <Input
          id={id}
          type="number"
          min={0}
          max={365}
          className="h-7 w-16 text-xs"
          value={text}
          disabled={busy}
          onChange={(e) => setText(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
        />
      </PageGate>
      <span>days</span>
      <InfoTip>
        After that, an upgrade must be approved again before somebody starts it,
        goes on with it or goes back. An upgrade that is scheduled or running
        goes on. 0: an approval has no end.
      </InfoTip>
    </div>
  )
}

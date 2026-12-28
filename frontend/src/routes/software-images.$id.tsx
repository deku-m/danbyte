import { createFileRoute, Link, useNavigate } from "@tanstack/react-router"
import { useQuery } from "@tanstack/react-query"
import { Download, ExternalLink } from "lucide-react"
import { useCallback, useState } from "react"

import { api, formatBytes } from "@/lib/api"
import type { SoftwareImage } from "@/lib/api"
import { useMe } from "@/lib/use-me"
import { useUrlTab } from "@/lib/use-url-tab"
import { DeleteButton, EditButton } from "@/components/action-ribbon"
import { ChangeLogPanel } from "@/components/audit/change-log-panel"
import { JournalPanel } from "@/components/audit/journal-panel"
import { PlatformCell } from "@/components/cells/platform-cell"
import { SoftwareImageStatusBadge } from "@/components/cells/software-image-status"
import { TagList } from "@/components/cells/tag-list"
import { RunningCount } from "@/components/columns/software-image-columns"
import { DetailHero, DetailShell, DetailTab } from "@/components/detail-shell"
import { KvCard, dash, mono } from "@/components/kv-card"
import type { KvRow } from "@/components/kv-card"
import { Loading } from "@/components/loading"
import { PlanUpgradeButton } from "@/components/plan-upgrade-button"
import { QueryError } from "@/components/query-error"
import { SoftwareImageDeleteDialog } from "@/components/software-image-delete-dialog"

export const Route = createFileRoute("/software-images/$id")({
  component: SoftwareImageDetail,
})

function SoftwareImageDetail() {
  const { id } = Route.useParams()
  const q = useQuery({
    queryKey: ["software-image", id],
    queryFn: () => api<SoftwareImage>(`/api/software-images/${id}/`),
  })
  if (q.isLoading) return <Loading />
  if (q.isError)
    return (
      <div className="p-6">
        <QueryError error={q.error} />
      </div>
    )
  if (!q.data) return null
  return <Body image={q.data} />
}

/** A link for an address a browser opens, plain text for scp, sftp or tftp. */
function Address({ url }: { url: string }) {
  if (!url) return dash
  if (!/^https?:\/\//i.test(url))
    return (
      <span className="font-mono text-[13px] break-all whitespace-normal">
        {url}
      </span>
    )
  return (
    <a
      href={url}
      target="_blank"
      rel="noreferrer"
      className="link inline-flex items-center gap-1 break-all whitespace-normal"
    >
      {url}
      <ExternalLink className="h-3 w-3 shrink-0 text-muted-foreground" />
    </a>
  )
}

function Body({ image: i }: { image: SoftwareImage }) {
  const [tab, setTab] = useUrlTab<"overview" | "journal" | "history">(
    "overview"
  )
  const nav = useNavigate()
  const { canDo } = useMe()
  const [deleting, setDeleting] = useState<SoftwareImage | null>(null)
  const goBack = useCallback(() => nav({ to: "/software-images" }), [nav])

  const image: KvRow[] = [
    { label: "Platform", value: <PlatformCell platform={i.platform} /> },
    { label: "Version", value: mono(i.version), copy: i.version },
    { label: "Status", value: <SoftwareImageStatusBadge status={i.status} /> },
    {
      label: "Device types",
      value: i.device_types.length ? (
        <span className="flex flex-wrap gap-x-3 gap-y-1">
          {i.device_types.map((t) => (
            <Link
              key={t.id}
              to="/device-types/$id"
              params={{ id: t.id }}
              className="link"
            >
              {t.name}
            </Link>
          ))}
        </span>
      ) : (
        "All of the platform"
      ),
    },
    {
      label: "Devices running it",
      value: <RunningCount image={i} kind="devices" />,
    },
    {
      label: "VMs running it",
      value: <RunningCount image={i} kind="virtual-machines" />,
    },
    { label: "Description", value: i.description || dash },
    { label: "Tags", value: i.tags.length ? <TagList tags={i.tags} /> : dash },
  ]
  const file: KvRow[] = [
    {
      label: "File name",
      value: i.file_name ? (
        <span className="font-mono text-[13px] break-all whitespace-normal">
          {i.file_name}
        </span>
      ) : (
        dash
      ),
      copy: i.file_name || undefined,
    },
    {
      label: "Size",
      value: i.size_bytes ? (
        <span className="num">
          {formatBytes(i.size_bytes)} ({i.size_bytes.toLocaleString()} bytes)
        </span>
      ) : (
        dash
      ),
    },
    {
      label: i.checksum_type || "Checksum",
      value: i.checksum ? (
        <span className="font-mono text-xs break-all whitespace-normal">
          {i.checksum}
        </span>
      ) : (
        dash
      ),
      copy: i.checksum || undefined,
    },
    {
      label: "Attached file",
      value: i.has_file ? (
        <a
          href={`/api/software-images/${i.id}/file/`}
          className="link inline-flex items-center gap-1"
        >
          Download
          <Download className="h-3 w-3 shrink-0 text-muted-foreground" />
        </a>
      ) : (
        "None"
      ),
    },
    {
      label: "Where it is kept",
      value: <Address url={i.source_url} />,
      copy: i.source_url || undefined,
    },
    { label: "Release notes", value: <Address url={i.release_notes_url} /> },
  ]

  return (
    <DetailShell
      backTo="/software-images"
      backLabel="Software images"
      title={i.version}
      presence={{ type: "softwareimage", id: i.id }}
      actions={
        i.status !== "blocked" && (
          <PlanUpgradeButton platformId={i.platform.id} version={i.version} />
        )
      }
      edit={
        (i.permissions?.change ?? canDo("softwareimage", "change")) && (
          <EditButton to="/software-images/$id/edit" params={{ id: i.id }} />
        )
      }
      remove={
        (i.permissions?.delete ?? canDo("softwareimage", "delete")) && (
          <DeleteButton onClick={() => setDeleting(i)} />
        )
      }
      hero={
        <DetailHero
          title={i.version}
          badges={<SoftwareImageStatusBadge status={i.status} />}
          subtitle={<PlatformCell platform={i.platform} />}
        />
      }
      tabs={[
        { value: "overview", label: "Overview" },
        { value: "journal", label: "Journal" },
        { value: "history", label: "Change log" },
      ]}
      tab={tab}
      onTabChange={(v) => setTab(v)}
    >
      <DetailTab value="overview">
        <div className="grid gap-6 xl:grid-cols-2">
          <KvCard title="Software image" rows={image} />
          <KvCard title="File" rows={file} />
        </div>
      </DetailTab>
      <DetailTab value="journal">
        <JournalPanel objectType="api.softwareimage" objectId={i.id} />
      </DetailTab>
      <DetailTab value="history">
        <ChangeLogPanel objectType="api.softwareimage" objectId={i.id} />
      </DetailTab>
      <SoftwareImageDeleteDialog
        image={deleting}
        onOpenChange={(o) => !o && setDeleting(null)}
        onDeleted={goBack}
      />
    </DetailShell>
  )
}

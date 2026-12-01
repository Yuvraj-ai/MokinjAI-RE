import { useState } from 'react'
import {
  Check,
  Download,
  Eye,
  FileImage,
  FileJson,
  FileSpreadsheet,
  FileText,
  LibraryBig,
  Presentation,
} from 'lucide-react'
import {
  chatFileProblem,
  downloadChatFile,
  fetchPreviewBlob,
  saveToLibrary,
  type ChatFile,
  type ChatFileProblem,
} from '../../api/chatFiles'
import { useBlobUrl } from '../../hooks/useBlobUrl'
import { canSaveToLibrary, expiryLabel, formatBytes } from '../../lib/filePreview'
import { toast } from '../../lib/toast'
import FilePreviewDialog from './FilePreviewDialog'

interface AttachmentChipsProps {
  workspaceId: string
  files: ChatFile[]
  canSave: boolean
  /** 'thumbnails' (user messages) shows active images as small pictures. */
  layout: 'chips' | 'thumbnails'
}

const ERRORS: Partial<Record<ChatFileProblem, string>> = {
  name_taken: 'A library file with this name already exists',
  type_not_allowed: 'This file type cannot be saved to the library',
  gone: 'This file is no longer available',
}

const ACTION =
  'inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-ink-muted hover:bg-surface hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60'

type IconKind = 'image' | 'spreadsheet' | 'json' | 'presentation' | 'document'

const SPREADSHEET_TYPES = ['text/csv', 'application/vnd.ms-excel']

function iconKind(file: ChatFile): IconKind {
  const mime = file.mime_type
  if (mime.startsWith('image/')) return 'image'
  if (mime.includes('spreadsheet') || SPREADSHEET_TYPES.includes(mime)) return 'spreadsheet'
  if (mime === 'application/json') return 'json'
  if (mime.includes('presentation') || mime === 'application/vnd.ms-powerpoint') return 'presentation'
  return 'document'
}

const ICONS = {
  image: FileImage,
  spreadsheet: FileSpreadsheet,
  json: FileJson,
  presentation: Presentation,
  document: FileText,
} as const

function FileIcon({ file }: { file: ChatFile }) {
  const kind = iconKind(file)
  const Icon = ICONS[kind]
  return <Icon data-file-icon={kind} className="h-3.5 w-3.5 shrink-0" aria-hidden />
}

export default function AttachmentChips({ workspaceId, files, canSave, layout }: AttachmentChipsProps) {
  const [opened, setOpened] = useState<ChatFile | null>(null)
  const [saving, setSaving] = useState<ReadonlySet<string>>(new Set())
  const [saved, setSaved] = useState<ReadonlySet<string>>(new Set())
  if (files.length === 0) return null

  const actions = {
    preview: (file: ChatFile) => setOpened(file),
    download: async (file: ChatFile) => {
      try {
        await downloadChatFile(workspaceId, file)
      } catch (error) {
        toast.error(ERRORS[chatFileProblem(error)] ?? 'Could not download the file')
      }
    },
    save: async (file: ChatFile) => {
      if (saving.has(file.id)) return
      setSaving((current) => new Set(current).add(file.id))
      try {
        const item = await saveToLibrary(workspaceId, file.id)
        setSaved((current) => new Set(current).add(file.id))
        toast.success('Saved to library', item.filename ?? undefined)
      } catch (error) {
        toast.error(ERRORS[chatFileProblem(error)] ?? 'Could not save the file')
      } finally {
        setSaving((current) => {
          const next = new Set(current)
          next.delete(file.id)
          return next
        })
      }
    },
    isSaving: (file: ChatFile) => saving.has(file.id),
    isSaved: (file: ChatFile) => saved.has(file.id),
  }

  return (
    <>
      <ul aria-label="Attachments" className="mt-2 flex min-w-0 flex-wrap gap-1.5">
        {files.map((file) => (
          <li key={file.id} className="min-w-0 max-w-full">
            {layout === 'thumbnails' && file.status === 'active' && file.previewable === 'image' ? (
              <Thumbnail workspaceId={workspaceId} file={file} canSave={canSave} actions={actions} />
            ) : (
              <Chip file={file} canSave={canSave} actions={actions} />
            )}
          </li>
        ))}
      </ul>
      <FilePreviewDialog
        workspaceId={workspaceId}
        file={opened}
        canSave={canSave}
        onClose={() => setOpened(null)}
      />
    </>
  )
}

interface Actions {
  preview: (file: ChatFile) => void
  download: (file: ChatFile) => Promise<void>
  save: (file: ChatFile) => Promise<void>
  isSaving: (file: ChatFile) => boolean
  isSaved: (file: ChatFile) => boolean
}

function Chip({ file, canSave, actions }: { file: ChatFile; canSave: boolean; actions: Actions }) {
  const active = file.status === 'active'
  return (
    <div className="flex max-w-full flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-line bg-surface-muted px-2.5 py-1.5 text-[11.5px] text-ink-muted">
      <FileIcon file={file} />
      <span className="min-w-0 max-w-[16rem] truncate font-medium text-ink" title={file.filename}>
        {file.filename}
      </span>
      {active ? (
        <>
          <span className="shrink-0 text-ink-muted">{formatBytes(file.size)}</span>
          <span className="shrink-0 text-ink-muted">{expiryLabel(file)}</span>
          {file.previewable ? (
            <button
              type="button"
              className={ACTION}
              aria-label={`Preview ${file.filename}`}
              onClick={() => actions.preview(file)}
            >
              <Eye className="h-3 w-3" aria-hidden />
              Preview
            </button>
          ) : (
            <span className="shrink-0 text-ink-subtle" title="This file type can only be downloaded.">
              No preview
            </span>
          )}
          <button
            type="button"
            className={ACTION}
            aria-label={`Download ${file.filename}`}
            onClick={() => void actions.download(file)}
          >
            <Download className="h-3 w-3" aria-hidden />
            Download
          </button>
          {canSave && canSaveToLibrary(file.mime_type) &&
            (actions.isSaved(file) ? (
              <span className="inline-flex shrink-0 items-center gap-1 px-1.5 text-ink-muted">
                <Check className="h-3 w-3" aria-hidden />
                In library
              </span>
            ) : (
              <button
                type="button"
                className={ACTION}
                aria-label={`Save to library: ${file.filename}`}
                disabled={actions.isSaving(file)}
                onClick={() => void actions.save(file)}
              >
                <LibraryBig className="h-3 w-3" aria-hidden />
                Save to library
              </button>
            ))}
        </>
      ) : (
        <span className="shrink-0 text-ink-subtle" title="Files are kept for 30 days.">
          no longer available
        </span>
      )}
    </div>
  )
}

function Thumbnail({
  workspaceId,
  file,
  canSave,
  actions,
}: {
  workspaceId: string
  file: ChatFile
  canSave: boolean
  actions: Actions
}) {
  // The preview endpoint serves the original bytes; they are only ever an <img> here.
  const { url, state, ref } = useBlobUrl(
    (signal) => fetchPreviewBlob(workspaceId, file.id, signal),
    [workspaceId, file.id],
    { lazy: true }
  )
  if (state === 'error') return <Chip file={file} canSave={canSave} actions={actions} />
  return (
    <button
      ref={ref}
      type="button"
      onClick={() => actions.preview(file)}
      title={file.filename}
      aria-label={`Preview ${file.filename}`}
      className="flex h-20 w-20 items-center justify-center overflow-hidden rounded-lg border border-line bg-surface-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      {url ? (
        <img src={url} alt={file.filename} className="h-full w-full object-cover" />
      ) : (
        <FileImage data-testid="thumb-placeholder" className="h-5 w-5 text-ink-subtle" aria-hidden />
      )}
    </button>
  )
}

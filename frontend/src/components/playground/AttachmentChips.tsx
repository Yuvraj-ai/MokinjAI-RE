import { useState } from 'react'
import { Download, Eye, FileText, LibraryBig } from 'lucide-react'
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
  'inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-ink-muted hover:bg-surface hover:text-ink'

export default function AttachmentChips({ workspaceId, files, canSave, layout }: AttachmentChipsProps) {
  const [opened, setOpened] = useState<ChatFile | null>(null)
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
      try {
        const item = await saveToLibrary(workspaceId, file.id)
        toast.success('Saved to library', item.filename ?? undefined)
      } catch (error) {
        toast.error(ERRORS[chatFileProblem(error)] ?? 'Could not save the file')
      }
    },
  }

  return (
    <div className="mt-2 flex flex-wrap gap-1.5">
      {files.map((file) =>
        layout === 'thumbnails' && file.status === 'active' && file.previewable === 'image' ? (
          <Thumbnail
            key={file.id}
            workspaceId={workspaceId}
            file={file}
            canSave={canSave}
            actions={actions}
          />
        ) : (
          <Chip key={file.id} file={file} canSave={canSave} actions={actions} />
        )
      )}
      <FilePreviewDialog
        workspaceId={workspaceId}
        file={opened}
        canSave={canSave}
        onClose={() => setOpened(null)}
      />
    </div>
  )
}

interface Actions {
  preview: (file: ChatFile) => void
  download: (file: ChatFile) => Promise<void>
  save: (file: ChatFile) => Promise<void>
}

function Chip({ file, canSave, actions }: { file: ChatFile; canSave: boolean; actions: Actions }) {
  const active = file.status === 'active'
  return (
    <div className="flex max-w-full items-center gap-2 rounded-lg border border-line bg-surface-muted px-2.5 py-1.5 text-[11.5px] text-ink-muted">
      <FileText className="h-3.5 w-3.5 shrink-0" aria-hidden />
      <span className="min-w-0 max-w-[16rem] truncate font-medium text-ink" title={file.filename}>
        {file.filename}
      </span>
      {active ? (
        <>
          <span className="shrink-0 text-ink-subtle">{formatBytes(file.size)}</span>
          <span className="shrink-0 text-ink-subtle">{expiryLabel(file)}</span>
          {file.previewable && (
            <button type="button" className={ACTION} onClick={() => actions.preview(file)}>
              <Eye className="h-3 w-3" aria-hidden />
              Preview
            </button>
          )}
          <button type="button" className={ACTION} onClick={() => void actions.download(file)}>
            <Download className="h-3 w-3" aria-hidden />
            Download
          </button>
          {canSave && canSaveToLibrary(file.mime_type) && (
            <button type="button" className={ACTION} onClick={() => void actions.save(file)}>
              <LibraryBig className="h-3 w-3" aria-hidden />
              Save to library
            </button>
          )}
        </>
      ) : (
        <span className="shrink-0 text-ink-subtle">no longer available</span>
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
      className="h-20 w-20 overflow-hidden rounded-lg border border-line bg-surface-muted"
    >
      {url && <img src={url} alt={file.filename} className="h-full w-full object-cover" />}
    </button>
  )
}

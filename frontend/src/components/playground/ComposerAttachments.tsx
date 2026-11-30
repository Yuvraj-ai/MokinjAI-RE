import { FileText, X } from 'lucide-react'
import type { PendingAttachment } from '../../lib/chatUploads'
import { formatBytes } from '../../lib/filePreview'
import Spinner from '../ui/Spinner'

interface ComposerAttachmentsProps {
  items: PendingAttachment[]
  onRemove: (key: string) => void
  /** True while a message is being sent: the strip is read-only then. */
  disabled: boolean
}

/** The files chosen for the next message: thumbnails for images, name chips for documents. */
export default function ComposerAttachments({ items, onRemove, disabled }: ComposerAttachmentsProps) {
  if (items.length === 0) return null
  return (
    <ul className="mb-2 flex flex-wrap gap-1.5" aria-label="Attachments">
      {items.map((item) => (
        <li
          key={item.key}
          className="relative flex max-w-full items-center gap-2 rounded-lg border border-line bg-surface-muted p-1.5 text-[11.5px] text-ink-muted"
        >
          {item.kind === 'image' && item.previewUrl ? (
            // File names render as text only; the preview is a local object URL.
            <img
              src={item.previewUrl}
              alt={item.file.name}
              className="h-14 w-14 shrink-0 rounded-md object-cover"
            />
          ) : (
            <FileText className="ml-1 h-3.5 w-3.5 shrink-0" aria-hidden />
          )}
          <span className="flex min-w-0 flex-col">
            {item.kind === 'document' && (
              <>
                <span className="min-w-0 max-w-[14rem] truncate font-medium text-ink" title={item.file.name}>
                  {item.file.name}
                </span>
                <span className="text-[10.5px] text-ink-subtle">{formatBytes(item.file.size)}</span>
              </>
            )}
            {item.status === 'error' && item.error && (
              <span className="max-w-[16rem] text-[10.5px] text-status-error">{item.error}</span>
            )}
          </span>
          {item.status === 'uploading' && <Spinner size="xs" aria-label="Uploading" />}
          <button
            type="button"
            aria-label={`Remove ${item.file.name}`}
            disabled={disabled}
            onClick={() => onRemove(item.key)}
            className="shrink-0 rounded-md p-1 text-ink-subtle hover:bg-surface hover:text-ink disabled:opacity-50"
          >
            <X className="h-3 w-3" aria-hidden />
          </button>
        </li>
      ))}
    </ul>
  )
}

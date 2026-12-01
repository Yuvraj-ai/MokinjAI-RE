import { CircleAlert, FileText, X } from 'lucide-react'
import type { PendingAttachment } from '../../lib/chatUploads'
import { formatBytes } from '../../lib/filePreview'
import { cn } from '../../lib/utils'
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
    <ul className="mb-2 flex max-h-40 flex-wrap gap-1.5 overflow-y-auto p-0.5" aria-label="Attachments">
      {items.map((item) => {
        const failed = item.status === 'error'
        const uploading = item.status === 'uploading'
        return (
          <li
            key={item.key}
            className={cn(
              'relative flex max-w-full items-center gap-2 rounded-lg border bg-surface-muted p-1.5 text-[11.5px] text-ink-muted',
              failed ? 'border-status-error' : 'border-line'
            )}
          >
            {failed ? (
              <CircleAlert
                data-icon="error"
                className="ml-1 h-4 w-4 shrink-0 text-status-error"
                aria-hidden
              />
            ) : item.kind === 'image' && item.previewUrl ? (
              <span className="relative h-14 w-14 shrink-0">
                {/* File names render as text only; the preview is a local object URL. */}
                <img
                  data-testid="thumb"
                  src={item.previewUrl}
                  alt={item.file.name}
                  className={cn(
                    'h-14 w-14 rounded-md object-cover transition-opacity',
                    uploading && 'opacity-50'
                  )}
                />
                {uploading && (
                  <span className="absolute inset-0 flex items-center justify-center">
                    <Spinner size="sm" aria-label="Uploading" />
                  </span>
                )}
              </span>
            ) : (
              <FileText className="ml-1 h-4 w-4 shrink-0" aria-hidden />
            )}
            <span className="flex min-w-0 flex-col">
              <span className="min-w-0 max-w-[14rem] truncate font-medium text-ink" title={item.file.name}>
                {item.file.name}
              </span>
              {failed && item.error ? (
                <span role="alert" className="max-w-[16rem] text-[11px] text-status-error">
                  {item.error}
                </span>
              ) : (
                <span className="text-[11px] text-ink-muted">{formatBytes(item.file.size)}</span>
              )}
            </span>
            {uploading && !(item.kind === 'image' && item.previewUrl) && (
              <Spinner size="xs" aria-label="Uploading" />
            )}
            <button
              type="button"
              aria-label={`Remove ${item.file.name}`}
              disabled={disabled}
              onClick={() => onRemove(item.key)}
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md text-ink-subtle hover:bg-surface hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
            >
              <X className="h-3.5 w-3.5" aria-hidden />
            </button>
          </li>
        )
      })}
    </ul>
  )
}

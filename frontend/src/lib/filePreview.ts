import type { ChatFile, PreviewKind } from '../api/chatFiles'
import type { ActivityEvent } from '../api/playground'

/**
 * What the browser can preview, mirrored from the server's allow-lists.
 * A persisted ChatFile carries the server's own `previewable`; these lists are used
 * only where the server sends no such field (the live `files_delivered` event) and
 * for Save to library. A backend test (test_preview_type_parity.py) pins them to the server.
 */

/** Text above this is not fetched: rendering a huge string would freeze the tab. */
export const PREVIEW_TEXT_MAX_BYTES = 1_048_576

export const IMAGE_PREVIEW_TYPES = ['image/png', 'image/jpeg', 'image/webp', 'image/gif'] as const

export const TEXT_PREVIEW_TYPES = ['text/plain', 'text/markdown', 'application/json'] as const

export const TABLE_PREVIEW_TYPES = [
  'text/csv',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
] as const

export const PDF_TYPE = 'application/pdf'

/** The library's upload allow-list: GIF, SVG and HTML are not on it. */
export const LIBRARY_SAVE_TYPES = [
  'text/plain',
  'text/markdown',
  'text/csv',
  'application/json',
  'application/pdf',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  'image/png',
  'image/jpeg',
  'image/webp',
] as const

function listHas(list: readonly string[], mime: string): boolean {
  return list.includes(mime)
}

export function previewKindFor(mime: string): PreviewKind | null {
  if (listHas(IMAGE_PREVIEW_TYPES, mime)) return 'image'
  if (mime === PDF_TYPE) return 'pdf'
  if (listHas(TEXT_PREVIEW_TYPES, mime)) return 'text'
  if (listHas(TABLE_PREVIEW_TYPES, mime)) return 'table'
  return null
}

export function canSaveToLibrary(mime: string): boolean {
  return listHas(LIBRARY_SAVE_TYPES, mime)
}

export interface DeliveredFile {
  id: string
  filename: string
  mime_type: string
  size: number
  category: ChatFile['category']
  expires_at: string
}

export function fileFromDelivered(item: DeliveredFile): ChatFile {
  return {
    id: item.id,
    filename: item.filename,
    mime_type: item.mime_type,
    size: item.size,
    category: item.category,
    width: null,
    height: null,
    origin: 'generated',
    created_at: new Date().toISOString(),
    expires_at: item.expires_at,
    status: 'active',
    previewable: previewKindFor(item.mime_type),
  }
}

const CATEGORIES = ['image', 'document', 'other']

/** A delivered-file payload item, or null when it is malformed. */
function readDelivered(item: unknown): DeliveredFile | null {
  if (!item || typeof item !== 'object') return null
  const v = item as Record<string, unknown>
  if (
    typeof v.id !== 'string' ||
    typeof v.filename !== 'string' ||
    typeof v.mime_type !== 'string' ||
    typeof v.size !== 'number' ||
    typeof v.expires_at !== 'string' ||
    typeof v.category !== 'string' ||
    !CATEGORIES.includes(v.category)
  ) {
    return null
  }
  return {
    id: v.id,
    filename: v.filename,
    mime_type: v.mime_type,
    size: v.size,
    category: v.category as ChatFile['category'],
    expires_at: v.expires_at,
  }
}

/**
 * The files of one assistant turn. Persisted attachments are authoritative; before the
 * session reloads (and for rows from before attachments existed) the `files_delivered`
 * events name them.
 */
export function attachmentsForTurn(
  attachments: ChatFile[] | undefined,
  events: ActivityEvent[]
): ChatFile[] {
  if (attachments && attachments.length > 0) return attachments
  const files: ChatFile[] = []
  for (const event of events) {
    if (event.type !== 'files_delivered' || !Array.isArray(event.files)) continue
    for (const item of event.files) {
      const delivered = readDelivered(item)
      if (delivered) files.push(fileFromDelivered(delivered))
    }
  }
  return files
}

/** Plain sentences for the server's closed set of reasons (fileops/reasons.py) plus `too_large`. */
const NOT_DELIVERED_LABELS: Record<string, string> = {
  container_lost: 'The sandbox stopped before the file could be saved.',
  storage_error: 'The file could not be stored. Try again.',
  invalid_file: 'The file is not a valid file of its type.',
  type_not_allowed: 'This file type cannot be delivered.',
  invalid_format: 'The file does not match its extension.',
  zip_limits: 'The Office file has too many parts or expands too much.',
  bad_name: 'The file name is not allowed. Use a short plain name.',
  not_utf8: 'Text files must be valid UTF-8.',
  pixel_cap: 'The image has too many pixels.',
  output_cap_files: 'This run produced more files than can be delivered.',
  output_cap_bytes: 'This run produced more data than can be delivered.',
  encrypted: 'Encrypted files cannot be delivered.',
  macro_file: 'Macro-enabled files cannot be delivered.',
  too_large: 'The file is larger than can be delivered.',
}

/** A plain-words reason; a code the client does not know reads as a generic sentence, never as the code. */
export function notDeliveredLabel(reason: string): string {
  return NOT_DELIVERED_LABELS[reason] ?? 'The file could not be delivered.'
}

const DAY_MS = 24 * 60 * 60 * 1000

/** The date, or a count of days once expiry is within three days. */
export function expiryLabel(file: Pick<ChatFile, 'expires_at'>, now: Date = new Date()): string {
  const date = new Date(file.expires_at)
  const left = date.getTime() - now.getTime()
  if (left > 0 && left <= 3 * DAY_MS) {
    const days = Math.ceil(left / DAY_MS)
    return days <= 1 ? 'Expires in less than a day' : `Expires in ${days} days`
  }
  return `Expires ${date.toLocaleDateString(undefined, {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  })}`
}

export function formatBytes(size: number): string {
  if (size < 1024) return `${size} B`
  const units = ['KB', 'MB', 'GB']
  let value = size / 1024
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${value.toFixed(1)} ${units[unit]}`
}

import { describe, expect, it } from 'vitest'
import type { ChatFile } from '../api/chatFiles'
import type { ActivityEvent } from '../api/playground'
import {
  attachmentsForTurn,
  canSaveToLibrary,
  expiryLabel,
  fileFromDelivered,
  formatBytes,
  notDeliveredLabel,
  previewKindFor,
} from './filePreview'

const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
const DOCX = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
const PPTX = 'application/vnd.openxmlformats-officedocument.presentationml.presentation'

describe('previewKindFor', () => {
  it.each([
    ['image/png', 'image'],
    ['image/jpeg', 'image'],
    ['image/webp', 'image'],
    ['image/gif', 'image'],
    ['application/pdf', 'pdf'],
    ['text/plain', 'text'],
    ['text/markdown', 'text'],
    ['application/json', 'text'],
    ['text/csv', 'table'],
    [XLSX, 'table'],
    ['image/svg+xml', null],
    ['text/html', null],
    [DOCX, null],
    [PPTX, null],
    ['application/zip', null],
    ['', null],
  ])('%s -> %s', (mime, kind) => {
    expect(previewKindFor(mime)).toBe(kind)
  })
})

describe('canSaveToLibrary', () => {
  it.each([
    ['text/plain', true],
    ['text/markdown', true],
    ['text/csv', true],
    ['application/json', true],
    ['application/pdf', true],
    [DOCX, true],
    [XLSX, true],
    [PPTX, true],
    ['image/png', true],
    ['image/jpeg', true],
    ['image/webp', true],
    ['image/gif', false],
    ['text/html', false],
    ['', false],
  ])('%s -> %s', (mime, saveable) => {
    expect(canSaveToLibrary(mime)).toBe(saveable)
  })
})

const delivered = (over: Record<string, unknown> = {}) => ({
  id: 'f1',
  filename: 'a.xlsx',
  mime_type: XLSX,
  size: 10,
  category: 'document',
  expires_at: '2026-12-24T10:00:00Z',
  ...over,
})

describe('fileFromDelivered', () => {
  it('maps a delivered item to an active generated ChatFile', () => {
    const file = fileFromDelivered({ ...delivered(), category: 'document' })
    expect(file).toMatchObject({
      id: 'f1',
      filename: 'a.xlsx',
      status: 'active',
      origin: 'generated',
      previewable: 'table',
      width: null,
      height: null,
    })
    expect(fileFromDelivered({ ...delivered({ mime_type: DOCX }), category: 'document' }).previewable).toBeNull()
  })
})

describe('attachmentsForTurn', () => {
  const persisted = [{ id: 'p1' } as ChatFile]
  const event = (files: unknown[], type = 'files_delivered'): ActivityEvent =>
    ({ type, files }) as ActivityEvent

  it('prefers persisted attachments', () => {
    expect(attachmentsForTurn(persisted, [event([delivered()])])).toBe(persisted)
  })

  it('falls back to events for undefined and empty', () => {
    const events = [event([delivered({ id: 'a' })]), event([delivered({ id: 'b' })])]
    expect(attachmentsForTurn(undefined, events).map((f) => f.id)).toEqual(['a', 'b'])
    expect(attachmentsForTurn([], events).map((f) => f.id)).toEqual(['a', 'b'])
  })

  it('returns [] without files and ignores other events and malformed items', () => {
    expect(attachmentsForTurn(undefined, [])).toEqual([])
    expect(attachmentsForTurn(undefined, [event([delivered()], 'files_not_delivered')])).toEqual([])
    expect(attachmentsForTurn(undefined, [event([null, { id: 1 }, delivered()])])).toHaveLength(1)
  })
})

describe('labels', () => {
  it.each([
    ['container_lost', 'The sandbox stopped before the file could be saved.'],
    ['storage_error', 'The file could not be stored. Try again.'],
    ['invalid_file', 'The file is not a valid file of its type.'],
    ['type_not_allowed', 'This file type cannot be delivered.'],
    ['invalid_format', 'The file does not match its extension.'],
    ['zip_limits', 'The Office file has too many parts or expands too much.'],
    ['bad_name', 'The file name is not allowed. Use a short plain name.'],
    ['not_utf8', 'Text files must be valid UTF-8.'],
    ['pixel_cap', 'The image has too many pixels.'],
    ['output_cap_files', 'This run produced more files than can be delivered.'],
    ['output_cap_bytes', 'This run produced more data than can be delivered.'],
    ['encrypted', 'Encrypted files cannot be delivered.'],
    ['macro_file', 'Macro-enabled files cannot be delivered.'],
    ['too_large', 'The file is larger than can be delivered.'],
    ['weird_code', 'The file could not be delivered.'],
  ])('notDeliveredLabel(%s)', (reason, label) => {
    expect(notDeliveredLabel(reason)).toBe(label)
  })

  it('never shows a snake_case code', () => {
    for (const reason of ['too_large', 'output_cap_bytes', 'macro_file', 'brand_new_reason', '']) {
      expect(notDeliveredLabel(reason)).not.toMatch(/_/)
    }
  })

  it('expiryLabel counts the days left when expiry is close', () => {
    const now = new Date('2026-12-10T09:00:00Z')
    expect(expiryLabel({ expires_at: '2026-12-10T20:00:00Z' }, now)).toBe('Expires in less than a day')
    expect(expiryLabel({ expires_at: '2026-12-11T09:00:00Z' }, now)).toBe('Expires in less than a day')
    expect(expiryLabel({ expires_at: '2026-12-12T09:00:00Z' }, now)).toBe('Expires in 2 days')
    expect(expiryLabel({ expires_at: '2026-12-13T09:00:00Z' }, now)).toBe('Expires in 3 days')
    expect(expiryLabel({ expires_at: '2026-12-15T12:00:00Z' }, now)).toMatch(/^Expires \d/)
  })

  it('expiryLabel shows the year and day whatever the time zone', () => {
    const label = expiryLabel({ expires_at: '2026-12-15T12:00:00Z' }, new Date('2026-11-01T00:00:00Z'))
    expect(label).toMatch(/^Expires /)
    expect(label).toContain('2026')
    expect(label).toMatch(/1[56]/)
  })

  it('formatBytes', () => {
    expect(formatBytes(0)).toBe('0 B')
    expect(formatBytes(1536)).toBe('1.5 KB')
    expect(formatBytes(5 * 1024 * 1024)).toBe('5.0 MB')
  })
})

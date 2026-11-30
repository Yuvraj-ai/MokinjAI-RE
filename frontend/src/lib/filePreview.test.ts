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
    ['container_lost', 'the sandbox stopped before the file could be saved'],
    ['storage_error', 'the file could not be stored'],
    ['invalid_file', 'the file was not a valid file of its type'],
    ['type_not_allowed', 'this file type is not delivered'],
    ['weird_code', 'weird_code'],
  ])('notDeliveredLabel(%s)', (reason, label) => {
    expect(notDeliveredLabel(reason)).toBe(label)
  })

  it('expiryLabel shows the year and day whatever the time zone', () => {
    const label = expiryLabel({ expires_at: '2026-12-15T12:00:00Z' })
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

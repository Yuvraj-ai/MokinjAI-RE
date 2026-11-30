import type { ChatFile } from '../api/chatFiles'

export const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
export const DOCX = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'

/** A failure shaped like an Axios error with a response. */
export function httpError(status: number, detail?: string) {
  return { response: { status, data: { detail } } }
}

export function makeFile(overrides: Partial<ChatFile> = {}): ChatFile {
  return {
    id: 'f1',
    filename: 'photo.png',
    mime_type: 'image/png',
    size: 2048,
    category: 'image',
    width: null,
    height: null,
    origin: 'generated',
    created_at: '2026-11-01T10:00:00Z',
    expires_at: '2026-12-15T12:00:00Z',
    status: 'active',
    previewable: 'image',
    ...overrides,
  }
}

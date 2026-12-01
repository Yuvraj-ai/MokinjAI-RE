import { describe, expect, it } from 'vitest'
import type { AgentCapabilities } from '../api/agents'
import {
  ACCEPT,
  LIMITS,
  UNSUPPORTED_TYPE,
  checkNewFile,
  classifyFile,
  documentLimit,
  uploadAllowance,
  uploadProblemMessage,
  type PendingAttachment,
} from './chatUploads'

const MIB = 1024 * 1024

function file(name: string, type = '', size = 10): File {
  const f = new File(['x'], name, { type })
  Object.defineProperty(f, 'size', { value: size })
  return f
}

function pending(kind: 'image' | 'document', n: number, status: PendingAttachment['status'] = 'ready') {
  return Array.from({ length: n }, (_, i) => ({
    key: `${kind}-${i}`,
    file: file(kind === 'image' ? 'a.png' : 'a.pdf'),
    kind,
    status,
  })) as PendingAttachment[]
}

const caps = (modalities: ('text' | 'image')[]) =>
  ({ input_modalities: modalities }) as unknown as AgentCapabilities

describe('classifyFile', () => {
  it('uses the type, then the extension', () => {
    expect(classifyFile(file('x', 'image/png'))).toBe('image')
    expect(classifyFile(file('Shot.JPG', ''))).toBe('image')
    expect(classifyFile(file('plan.pdf', 'application/pdf'))).toBe('document')
    expect(classifyFile(file('notes.md'))).toBe('document')
  })

  it('refuses everything else', () => {
    expect(classifyFile(file('a.exe'))).toBeNull()
    expect(classifyFile(file('a.heic', 'image/heic'))).toBeNull()
    expect(classifyFile(file('a.svg', 'image/svg+xml'))).toBeNull()
  })

  it('has an accept list that names only supported types', () => {
    expect(ACCEPT).toContain('image/png')
    expect(ACCEPT).toContain('.pdf')
    expect(ACCEPT).not.toContain('heic')
  })
})

describe('uploadAllowance', () => {
  const imageOn = { media_upload: ['image' as const], document_upload: false, document_output: false }

  it('explains when both switches are off', () => {
    const result = uploadAllowance(null, caps(['text', 'image']), false)
    expect(result).toMatchObject({ image: false, document: false })
    expect(result.reason).toBe("Turn on Image upload or Document upload in the agent's Files settings.")
  })

  it('explains a text-only model', () => {
    const result = uploadAllowance(imageOn, caps(['text']), false)
    expect(result.image).toBe(false)
    expect(result.reason).toBe('This model cannot read images.')
  })

  it('allows images with the switch and an image model', () => {
    const result = uploadAllowance(imageOn, caps(['text', 'image']), false)
    expect(result).toMatchObject({ image: true, document: false, reason: null })
  })

  it('allows documents with Document upload alone and names why an image is refused', () => {
    const result = uploadAllowance(
      { media_upload: ['image'], document_upload: true, document_output: false },
      caps(['text']),
      false
    )
    expect(result).toMatchObject({ image: false, document: true, reason: null })
    expect(result.imageReason).toBe('This model cannot read images. You can still attach documents.')
  })

  it('closes everything for a viewer', () => {
    const result = uploadAllowance(imageOn, caps(['text', 'image']), true)
    expect(result).toMatchObject({ image: false, document: false, reason: 'Viewers cannot attach files.' })
  })
})

describe('checkNewFile', () => {
  it('refuses an unsupported type with the full sentence', () => {
    expect(checkNewFile(file('a.exe'), [])).toBe(UNSUPPORTED_TYPE)
  })

  it('caps the count per kind and ignores failed items', () => {
    expect(checkNewFile(file('b.png'), pending('image', 10))).toBe('You can attach up to 10 images per message.')
    expect(checkNewFile(file('b.pdf'), pending('document', 10))).toBe(
      'You can attach up to 10 documents per message.'
    )
    expect(checkNewFile(file('b.png'), pending('image', 10, 'error'))).toBeNull()
  })

  it('caps the size per type', () => {
    expect(checkNewFile(file('a.png', 'image/png', 11 * MIB), [])).toBe('This image is larger than 10 MB.')
    expect(checkNewFile(file('a.docx', '', 21 * MIB), [])).toBe('This document is larger than 20 MB.')
    expect(checkNewFile(file('a.pdf', '', 51 * MIB), [])).toBe('This document is larger than 50 MB.')
    expect(checkNewFile(file('a.csv', '', 11 * MIB), [])).toBe('This document is larger than 10 MB.')
    expect(checkNewFile(file('a.png', 'image/png', 5 * MIB), [])).toBeNull()
    expect(documentLimit(file('a.xlsx'))).toBe(LIMITS.ooxmlBytes)
  })
})

describe('uploadProblemMessage', () => {
  const axiosError = (detail: string) => ({ response: { data: { detail } } })
  const expected: Record<string, string> = {
    image_rejected: 'This image could not be processed.',
    image_type_not_supported: 'Only PNG, JPEG, WebP and GIF images are accepted.',
    too_many_attachments: 'You can attach up to 10 images and 10 documents per message.',
    attachment_not_found: 'Those attachments are no longer available. Attach them again.',
    media_type_not_supported: 'This model cannot read images.',
  }

  it('maps each server code from an axios error and from a thrown Error', () => {
    for (const code of [
      'image_rejected',
      'image_type_not_supported',
      'file_too_large',
      'too_many_attachments',
      'media_upload_off',
      'media_type_not_supported',
      'document_upload_off',
      'type_mismatch',
      'encrypted_file',
      'attachment_not_found',
    ]) {
      const fromAxios = uploadProblemMessage(axiosError(code))
      const fromError = uploadProblemMessage(new Error(code))
      expect(fromAxios).toBe(fromError)
      expect(fromAxios).not.toBe('The file could not be uploaded.')
      expect(fromAxios).not.toContain('_')
      if (expected[code]) expect(fromAxios).toBe(expected[code])
    }
  })

  it('falls back for anything unknown', () => {
    expect(uploadProblemMessage(new Error('boom'))).toBe('The file could not be uploaded.')
    expect(uploadProblemMessage(null)).toBe('The file could not be uploaded.')
  })
})

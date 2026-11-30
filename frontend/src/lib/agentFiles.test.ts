import { describe, expect, it } from 'vitest'
import { NO_FILES, filesPayload, readFiles } from './agentFiles'

describe('agentFiles', () => {
  it('NO_FILES is all off', () => {
    expect(NO_FILES).toEqual({ media_upload: [], document_upload: false, document_output: false })
  })

  it('reads null and undefined as all off', () => {
    expect(readFiles(null)).toEqual(NO_FILES)
    expect(readFiles(undefined)).toEqual(NO_FILES)
  })

  it('fills a partial object', () => {
    const partial = { document_upload: true } as unknown as Parameters<typeof readFiles>[0]
    expect(readFiles(partial)).toEqual({
      media_upload: [],
      document_upload: true,
      document_output: false,
    })
  })

  it('sends null for all off and the object otherwise', () => {
    expect(filesPayload(NO_FILES)).toBeNull()
    expect(filesPayload(null)).toBeNull()
    const on = { media_upload: ['image' as const], document_upload: false, document_output: false }
    expect(filesPayload(on)).toEqual(on)
  })
})

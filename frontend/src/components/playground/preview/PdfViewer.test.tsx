import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { installBlobUrlSpies } from '../../../test-utils/blobUrls'
import { makeFile } from '../../../test-utils/chatFileFixtures'

vi.mock('../../../api/chatFiles', async () => {
  const actual =
    await vi.importActual<typeof import('../../../api/chatFiles')>('../../../api/chatFiles')
  return { ...actual, fetchPreviewBlob: vi.fn() }
})

import * as api from '../../../api/chatFiles'
import PdfViewer from './PdfViewer'

const fetchBlob = vi.mocked(api.fetchPreviewBlob)
const file = makeFile({ filename: 'r.pdf', mime_type: 'application/pdf', previewable: 'pdf' })
let spies: ReturnType<typeof installBlobUrlSpies>

beforeEach(() => {
  spies = installBlobUrlSpies()
  fetchBlob.mockReset()
})
afterEach(() => {
  cleanup()
  spies.restore()
})

describe('PdfViewer', () => {
  it('test_pdf_renders_iframe_without_sandbox', async () => {
    fetchBlob.mockResolvedValue({ blob: new Blob(['%PDF']), contentType: 'application/pdf' })
    const { container } = render(<PdfViewer workspaceId="w" file={file} onProblem={() => {}} />)
    const frame = await screen.findByTitle('r.pdf')
    expect(frame.tagName).toBe('IFRAME')
    expect(frame.getAttribute('src')).toBe('blob:1')
    // The browser's PDF viewer does not run inside a sandboxed frame.
    expect(frame.hasAttribute('sandbox')).toBe(false)
    expect(container.querySelectorAll('iframe')).toHaveLength(1)
  })

  it('test_pdf_with_other_media_type_gets_no_iframe', async () => {
    fetchBlob.mockResolvedValue({ blob: new Blob(['<html>']), contentType: 'text/html' })
    const { container } = render(<PdfViewer workspaceId="w" file={file} onProblem={() => {}} />)
    expect(await screen.findByText(/could not be previewed/)).toBeTruthy()
    expect(container.querySelector('iframe')).toBeNull()
  })

  it('reports a failed load', async () => {
    fetchBlob.mockRejectedValue({ response: { status: 410 } })
    const onProblem = vi.fn()
    render(<PdfViewer workspaceId="w" file={file} onProblem={onProblem} />)
    expect(await screen.findByText(/no longer available/)).toBeTruthy()
    expect(onProblem).toHaveBeenCalledWith('gone')
  })
})

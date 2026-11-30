import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { PREVIEW_TEXT_MAX_BYTES } from '../../../lib/filePreview'
import { httpError, makeFile } from '../../../test-utils/chatFileFixtures'

vi.mock('../../../api/chatFiles', async () => {
  const actual =
    await vi.importActual<typeof import('../../../api/chatFiles')>('../../../api/chatFiles')
  return { ...actual, fetchPreviewBlob: vi.fn() }
})

import * as api from '../../../api/chatFiles'
import TextViewer from './TextViewer'

const fetchBlob = vi.mocked(api.fetchPreviewBlob)

const textFile = (mime: string, over = {}) =>
  makeFile({ filename: 'n.txt', mime_type: mime, previewable: 'text', size: 10, ...over })

function serve(text: string) {
  fetchBlob.mockResolvedValue({ blob: new Blob([text]), contentType: 'text/plain' })
}

function show(file = textFile('text/plain')) {
  return render(<TextViewer workspaceId="w" file={file} onProblem={() => {}} />)
}

beforeEach(() => {
  fetchBlob.mockReset()
})
afterEach(cleanup)

describe('TextViewer', () => {
  it('test_text_is_shown_in_pre', async () => {
    serve('hello')
    const { container } = show()
    await screen.findByText('hello')
    expect(container.querySelector('pre')?.textContent).toBe('hello')
  })

  it('test_text_with_html_is_text', async () => {
    serve('<img src=x onerror=alert(1)>')
    const { container } = show()
    await screen.findByText('<img src=x onerror=alert(1)>')
    expect(container.querySelector('img')).toBeNull()
  })

  it('test_json_is_pretty_printed_and_invalid_json_is_raw', async () => {
    serve('{"a":1}')
    const json = textFile('application/json')
    const first = show(json)
    await screen.findByText((_, el) => el?.tagName === 'PRE' && el.textContent === '{\n  "a": 1\n}')
    first.unmount()
    serve('{oops')
    const second = show(json)
    await screen.findByText('{oops')
    second.unmount()
  })

  it('test_markdown_goes_through_the_renderer', async () => {
    serve('# Title')
    show(textFile('text/markdown'))
    expect((await screen.findByRole('heading', { name: 'Title' })).tagName).toBe('H1')
  })

  it('test_markdown_raw_html_is_text', async () => {
    serve('hello <script>alert(1)</script>')
    const { container } = show(textFile('text/markdown'))
    await screen.findByText(/hello/)
    expect(container.querySelector('script')).toBeNull()
  })

  it('test_text_over_cap_is_not_fetched', () => {
    show(textFile('text/plain', { size: PREVIEW_TEXT_MAX_BYTES + 1 }))
    expect(screen.getByText(/Too large to preview/)).toBeTruthy()
    expect(fetchBlob).not.toHaveBeenCalled()
  })

  it('text at the cap is fetched', async () => {
    serve('x')
    show(textFile('text/plain', { size: PREVIEW_TEXT_MAX_BYTES }))
    await screen.findByText('x')
  })

  it('reports a failed load and offers retry for a busy preview', async () => {
    fetchBlob.mockRejectedValue(httpError(503, 'preview_busy'))
    const onProblem = vi.fn()
    render(<TextViewer workspaceId="w" file={textFile('text/plain')} onProblem={onProblem} />)
    expect(await screen.findByRole('button', { name: 'Retry' })).toBeTruthy()
    expect(onProblem).toHaveBeenCalledWith('busy')
  })
})

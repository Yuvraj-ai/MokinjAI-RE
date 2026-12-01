import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clearToasts, getToasts } from '../../lib/toast'
import { DOCX, httpError, makeFile } from '../../test-utils/chatFileFixtures'
import { installBlobUrlSpies } from '../../test-utils/blobUrls'

vi.mock('../../api/chatFiles', async () => {
  const actual = await vi.importActual<typeof import('../../api/chatFiles')>('../../api/chatFiles')
  return {
    ...actual,
    fetchPreviewBlob: vi.fn(),
    fetchTablePreview: vi.fn(),
    downloadChatFile: vi.fn(),
    saveToLibrary: vi.fn(),
  }
})

import * as api from '../../api/chatFiles'
import FilePreviewDialog from './FilePreviewDialog'

const fetchBlob = vi.mocked(api.fetchPreviewBlob)
const download = vi.mocked(api.downloadChatFile)
const save = vi.mocked(api.saveToLibrary)

let spies: ReturnType<typeof installBlobUrlSpies>
beforeEach(() => {
  spies = installBlobUrlSpies()
  fetchBlob.mockReset()
  download.mockReset()
  save.mockReset()
  fetchBlob.mockResolvedValue({ blob: new Blob(['x']), contentType: 'image/png' })
})
afterEach(() => {
  cleanup()
  spies.restore()
  clearToasts()
})

function open(props: Partial<React.ComponentProps<typeof FilePreviewDialog>> = {}) {
  return render(
    <FilePreviewDialog
      workspaceId="w"
      file={makeFile()}
      canSave
      onClose={() => undefined}
      {...props}
    />
  )
}

describe('FilePreviewDialog shell and image', () => {
  it('renders nothing without a file', () => {
    const { container } = open({ file: null })
    expect(container.innerHTML).toBe('')
  })

  it('test_image_renders_img_with_blob_url', async () => {
    open()
    const img = await screen.findByRole('img', { name: 'photo.png' })
    expect(img.getAttribute('src')).toBe('blob:1')
  })

  it('shows the size and expiry in the header', async () => {
    open()
    expect(await screen.findByText(/2\.0 KB/)).toBeTruthy()
    expect(screen.getByText(/Expires/)).toBeTruthy()
  })

  it('test_docx_has_no_viewer_and_no_fetch', () => {
    open({ file: makeFile({ mime_type: DOCX, previewable: null, filename: 'a.docx' }) })
    expect(screen.getByText(/cannot be previewed here/)).toBeTruthy()
    expect(fetchBlob).not.toHaveBeenCalled()
  })

  it('test_gone_state_hides_actions', async () => {
    fetchBlob.mockRejectedValue(httpError(410))
    open()
    expect(await screen.findByText(/no longer available/)).toBeTruthy()
    // The dialog learns of the problem from the viewer one effect later.
    await waitFor(() => expect(screen.queryByRole('button', { name: /Download/ })).toBeNull())
    expect(screen.queryByRole('button', { name: /Save to library/ })).toBeNull()
  })

  it('an expired file is shown as gone without a request', () => {
    open({ file: makeFile({ status: 'expired' }) })
    expect(screen.getByText(/no longer available/)).toBeTruthy()
    expect(fetchBlob).not.toHaveBeenCalled()
  })

  it('test_busy_state_retries', async () => {
    fetchBlob.mockRejectedValueOnce(httpError(503, 'preview_busy'))
    open()
    expect(await screen.findByText(/preview is busy/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByRole('img')).toBeTruthy()
    expect(fetchBlob).toHaveBeenCalledTimes(2)
  })

  it('test_unreadable_state', async () => {
    fetchBlob.mockRejectedValue(httpError(422, 'preview_failed'))
    open()
    expect(await screen.findByText(/could not be previewed/)).toBeTruthy()
    expect(screen.getByRole('button', { name: /Download/ })).toBeTruthy()
  })

  it('test_save_success_toasts_and_calls_on_saved', async () => {
    const item = { id: 'doc1', filename: 'photo.png' }
    save.mockResolvedValue(item as never)
    const onSaved = vi.fn()
    open({ onSaved })
    fireEvent.click(await screen.findByRole('button', { name: /Save to library/ }))
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(item))
    expect(save).toHaveBeenCalledWith('w', 'f1')
    expect(getToasts()[0]).toMatchObject({ kind: 'success', title: 'Saved to library' })
  })

  it('after saving, the button reads Saved to library and cannot be pressed again', async () => {
    save.mockResolvedValue({ id: 'doc1', filename: 'photo.png' } as never)
    open()
    fireEvent.click(await screen.findByRole('button', { name: /Save to library/ }))
    const done = (await screen.findByRole('button', { name: 'Saved to library' })) as HTMLButtonElement
    expect(done.disabled).toBe(true)
    expect(save).toHaveBeenCalledTimes(1)
  })

  it('a gone file says why and what was kept', async () => {
    open({ file: makeFile({ status: 'expired' }) })
    expect(
      screen.getByText(/It may have expired \(files are kept for 30 days\) or been deleted\./)
    ).toBeTruthy()
  })

  it.each([
    [httpError(409, 'name_taken'), 'A library file with this name already exists'],
    [
      httpError(400, 'type_not_allowed_in_library'),
      'This file type cannot be saved to the library',
    ],
    [httpError(410), 'This file is no longer available'],
    [httpError(500), 'Could not save the file'],
  ])('save failure %# toasts the reason', async (failure, title) => {
    save.mockRejectedValue(failure)
    open()
    fireEvent.click(await screen.findByRole('button', { name: /Save to library/ }))
    await waitFor(() => expect(getToasts()[0]).toMatchObject({ kind: 'error', title }))
  })

  it('test_save_hidden_for_gif_and_for_viewers', async () => {
    const { unmount } = open({
      file: makeFile({ mime_type: 'image/gif', filename: 'a.gif' }),
    })
    await screen.findByRole('img')
    expect(screen.queryByRole('button', { name: /Save to library/ })).toBeNull()
    unmount()
    open({ canSave: false })
    await screen.findByRole('img')
    expect(screen.queryByRole('button', { name: /Save to library/ })).toBeNull()
  })

  it('test_download_calls_the_api', async () => {
    download.mockResolvedValue(undefined)
    const file = makeFile()
    open({ file })
    fireEvent.click(await screen.findByRole('button', { name: /Download/ }))
    expect(download).toHaveBeenCalledWith('w', file)
  })

  it('test_close_aborts_and_revokes', async () => {
    let signal: AbortSignal | undefined
    fetchBlob.mockImplementation(async (_w, _id, s) => {
      signal = s
      return { blob: new Blob(['x']), contentType: 'image/png' }
    })
    const view = open()
    await screen.findByRole('img')
    view.rerender(
      <FilePreviewDialog workspaceId="w" file={null} canSave onClose={() => undefined} />
    )
    expect(spies.revoke).toHaveBeenCalledWith('blob:1')
    expect(signal?.aborted).toBe(true)
  })

  it('a pending request is aborted when the dialog closes before it answers', async () => {
    let signal: AbortSignal | undefined
    fetchBlob.mockImplementation((_w, _id, s) => {
      signal = s
      return new Promise(() => undefined)
    })
    const view = open()
    await act(async () => undefined)
    view.rerender(
      <FilePreviewDialog workspaceId="w" file={null} canSave onClose={() => undefined} />
    )
    expect(signal?.aborted).toBe(true)
    expect(spies.create).not.toHaveBeenCalled()
  })
})

describe('FilePreviewDialog browser storage', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('test_no_browser_storage_is_used', async () => {
    const idbOpen = vi.fn()
    const cachesOpen = vi.fn()
    vi.stubGlobal('indexedDB', { open: idbOpen })
    vi.stubGlobal('caches', { open: cachesOpen })
    const setItem = vi.spyOn(Storage.prototype, 'setItem')
    vi.mocked(api.fetchTablePreview).mockResolvedValue({
      sheets: [{ name: 'S', columns: ['a'], rows: [['1']], truncated: false }],
      note: null,
    })
    const kinds = [
      makeFile({ previewable: 'image' }),
      makeFile({ id: 'f2', previewable: 'text', mime_type: 'text/plain', filename: 't.txt' }),
      makeFile({ id: 'f3', previewable: 'table', mime_type: 'text/csv', filename: 'c.csv' }),
      makeFile({ id: 'f4', previewable: 'pdf', mime_type: 'application/pdf', filename: 'p.pdf' }),
    ]
    fetchBlob.mockImplementation(async (_w, id) => ({
      blob: new Blob(['x']),
      contentType: id === 'f4' ? 'application/pdf' : id === 'f2' ? 'text/plain' : 'image/png',
    }))
    for (const file of kinds) {
      const view = open({ file })
      await screen.findByRole('dialog')
      await waitFor(() => expect(screen.queryByText(/could not be loaded/)).toBeNull())
      view.unmount()
    }
    expect(idbOpen).not.toHaveBeenCalled()
    expect(cachesOpen).not.toHaveBeenCalled()
    expect(setItem).not.toHaveBeenCalled()
  })
})

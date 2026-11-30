import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ChatFile } from '../../api/chatFiles'
import { clearToasts, getToasts } from '../../lib/toast'
import { installBlobUrlSpies } from '../../test-utils/blobUrls'
import { DOCX, XLSX, makeFile } from '../../test-utils/chatFileFixtures'

vi.mock('../../api/chatFiles', async () => {
  const actual = await vi.importActual<typeof import('../../api/chatFiles')>('../../api/chatFiles')
  return {
    ...actual,
    fetchPreviewBlob: vi.fn(),
    downloadChatFile: vi.fn(),
    saveToLibrary: vi.fn(),
  }
})
vi.mock('./FilePreviewDialog', () => ({
  default: ({ file }: { file: ChatFile | null }) =>
    file ? <div data-testid="dialog">{`dialog:${file.filename}`}</div> : null,
}))

import * as api from '../../api/chatFiles'
import AttachmentChips from './AttachmentChips'

const fetchBlob = vi.mocked(api.fetchPreviewBlob)
const download = vi.mocked(api.downloadChatFile)
const save = vi.mocked(api.saveToLibrary)

const xlsx = makeFile({
  id: 'x1',
  filename: 'report.xlsx',
  mime_type: XLSX,
  previewable: 'table',
  category: 'document',
  size: 1536,
})

let spies: ReturnType<typeof installBlobUrlSpies>
beforeEach(() => {
  spies = installBlobUrlSpies()
  fetchBlob.mockReset()
  download.mockReset()
  save.mockReset()
})
afterEach(() => {
  cleanup()
  spies.restore()
  clearToasts()
  vi.unstubAllGlobals()
})

function show(files: ChatFile[], props: Partial<React.ComponentProps<typeof AttachmentChips>> = {}) {
  return render(
    <AttachmentChips workspaceId="w" files={files} canSave layout="chips" {...props} />
  )
}

function stubObserver() {
  let fire: () => void = () => undefined
  class FakeObserver {
    constructor(callback: (entries: Array<{ isIntersecting: boolean }>) => void) {
      fire = () => callback([{ isIntersecting: true }])
    }
    observe() {}
    disconnect() {}
  }
  vi.stubGlobal('IntersectionObserver', FakeObserver)
  return () => fire()
}

describe('AttachmentChips', () => {
  it('renders nothing for no files', () => {
    const { container } = show([])
    expect(container.innerHTML).toBe('')
  })

  it('test_active_file_shows_name_size_expiry_and_actions', () => {
    show([xlsx])
    expect(screen.getByText('report.xlsx').getAttribute('title')).toBe('report.xlsx')
    expect(screen.getByText('1.5 KB')).toBeTruthy()
    expect(screen.getByText(/^Expires /)).toBeTruthy()
    for (const name of ['Preview', 'Download', 'Save to library']) {
      expect(screen.getByRole('button', { name })).toBeTruthy()
    }
  })

  it('test_expired_and_deleted_show_no_longer_available_and_no_buttons', () => {
    show([
      makeFile({ id: 'a', filename: 'a.png', status: 'expired' }),
      makeFile({ id: 'b', filename: 'b.png', status: 'deleted' }),
    ])
    expect(screen.getAllByText('no longer available')).toHaveLength(2)
    expect(screen.queryAllByRole('button')).toHaveLength(0)
  })

  it('test_docx_has_no_preview_button', () => {
    show([makeFile({ filename: 'a.docx', mime_type: DOCX, previewable: null })])
    expect(screen.queryByRole('button', { name: 'Preview' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Download' })).toBeTruthy()
  })

  it('test_gif_has_no_save_button', () => {
    show([makeFile({ filename: 'a.gif', mime_type: 'image/gif' })])
    expect(screen.queryByRole('button', { name: 'Save to library' })).toBeNull()
  })

  it('test_viewer_has_no_save_button', () => {
    show([xlsx], { canSave: false })
    expect(screen.queryByRole('button', { name: 'Save to library' })).toBeNull()
  })

  it('test_filename_with_markup_is_text', () => {
    const { container } = show([makeFile({ filename: '<b>x</b>.csv', mime_type: 'text/csv' })])
    expect(screen.getByText('<b>x</b>.csv')).toBeTruthy()
    expect(container.querySelector('b')).toBeNull()
  })

  it('test_preview_button_opens_the_dialog_for_that_file', () => {
    show([xlsx, makeFile({ id: 'p', filename: 'p.png' })])
    fireEvent.click(screen.getAllByRole('button', { name: 'Preview' })[1])
    expect(screen.getByTestId('dialog').textContent).toBe('dialog:p.png')
  })

  it('test_download_button_calls_the_api', () => {
    download.mockResolvedValue(undefined)
    show([xlsx])
    fireEvent.click(screen.getByRole('button', { name: 'Download' }))
    expect(download).toHaveBeenCalledWith('w', xlsx)
  })

  it('test_save_button_saves_and_toasts', async () => {
    save.mockResolvedValue({ id: 'd', filename: 'report.xlsx' } as never)
    show([xlsx])
    fireEvent.click(screen.getByRole('button', { name: 'Save to library' }))
    await waitFor(() =>
      expect(getToasts()[0]).toMatchObject({ kind: 'success', title: 'Saved to library' })
    )
    expect(save).toHaveBeenCalledWith('w', 'x1')
  })

  it('a failed save names the reason', async () => {
    save.mockRejectedValue({ response: { status: 409, data: { detail: 'name_taken' } } })
    show([xlsx])
    fireEvent.click(screen.getByRole('button', { name: 'Save to library' }))
    await waitFor(() =>
      expect(getToasts()[0]).toMatchObject({
        kind: 'error',
        title: 'A library file with this name already exists',
      })
    )
  })

  it('test_thumbnails_are_lazy', async () => {
    const fire = stubObserver()
    fetchBlob.mockResolvedValue({ blob: new Blob(['x']), contentType: 'image/png' })
    show([makeFile()], { layout: 'thumbnails' })
    await act(async () => undefined)
    expect(fetchBlob).not.toHaveBeenCalled()
    act(() => fire())
    const img = await screen.findByRole('img', { name: 'photo.png' })
    expect(img.getAttribute('src')).toBe('blob:1')
  })

  it('test_thumbnail_click_opens_the_dialog', () => {
    stubObserver()
    show([makeFile()], { layout: 'thumbnails' })
    fireEvent.click(screen.getByRole('button', { name: 'Preview photo.png' }))
    expect(screen.getByTestId('dialog').textContent).toBe('dialog:photo.png')
  })

  it('test_thumbnail_error_falls_back_to_chip', async () => {
    vi.stubGlobal('IntersectionObserver', undefined)
    fetchBlob.mockRejectedValue({ response: { status: 500 } })
    show([makeFile()], { layout: 'thumbnails' })
    expect(await screen.findByRole('button', { name: 'Download' })).toBeTruthy()
    expect(screen.getByText('photo.png')).toBeTruthy()
  })

  it('test_non_image_on_a_user_message_uses_the_chip_layout', () => {
    stubObserver()
    show([xlsx], { layout: 'thumbnails' })
    expect(screen.getByRole('button', { name: 'Download' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: /^Preview report/ })).toBeNull()
  })
})

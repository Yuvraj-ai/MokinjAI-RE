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
    for (const name of [
      'Preview report.xlsx',
      'Download report.xlsx',
      'Save to library: report.xlsx',
    ]) {
      expect(screen.getByRole('button', { name })).toBeTruthy()
    }
  })

  it('names every action by its file so a list of chips is not nine identical buttons', () => {
    show([xlsx, makeFile({ id: 'p', filename: 'p.png' })])
    const names = screen.getAllByRole('button').map((b) => b.getAttribute('aria-label'))
    expect(new Set(names).size).toBe(names.length)
    expect(names).toContain('Download p.png')
  })

  it('renders the files as a labelled list', () => {
    show([xlsx, makeFile({ id: 'p', filename: 'p.png' })])
    const list = screen.getByRole('list', { name: 'Attachments' })
    expect(list.querySelectorAll('li')).toHaveLength(2)
  })

  it('picks an icon by file type', () => {
    const { container } = show([
      xlsx,
      makeFile({ id: 'i', filename: 'a.png' }),
      makeFile({ id: 'j', filename: 'a.json', mime_type: 'application/json', previewable: 'text' }),
      makeFile({ id: 'd', filename: 'a.docx', mime_type: DOCX, previewable: null }),
    ])
    const kinds = Array.from(container.querySelectorAll('li')).map((li) =>
      li.querySelector('svg[data-file-icon]')?.getAttribute('data-file-icon')
    )
    expect(kinds).toEqual(['spreadsheet', 'image', 'json', 'document'])
  })

  it('says why a type has no Preview', () => {
    show([makeFile({ filename: 'a.docx', mime_type: DOCX, previewable: null })])
    const note = screen.getByText('No preview')
    expect(note.getAttribute('title')).toBe('This file type can only be downloaded.')
  })

  it('does not say No preview for a previewable file', () => {
    show([xlsx])
    expect(screen.queryByText('No preview')).toBeNull()
  })

  it('explains the 30-day rule on an expired file', () => {
    show([makeFile({ id: 'a', filename: 'a.png', status: 'expired' })])
    expect(screen.getByText('no longer available').getAttribute('title')).toBe(
      'Files are kept for 30 days.'
    )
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
    expect(screen.queryByRole('button', { name: /^Preview/ })).toBeNull()
    expect(screen.getByRole('button', { name: 'Download a.docx' })).toBeTruthy()
  })

  it('test_gif_has_no_save_button', () => {
    show([makeFile({ filename: 'a.gif', mime_type: 'image/gif' })])
    expect(screen.queryByRole('button', { name: /^Save to library/ })).toBeNull()
  })

  it('test_viewer_has_no_save_button', () => {
    show([xlsx], { canSave: false })
    expect(screen.queryByRole('button', { name: /^Save to library/ })).toBeNull()
  })

  it('test_filename_with_markup_is_text', () => {
    const { container } = show([makeFile({ filename: '<b>x</b>.csv', mime_type: 'text/csv' })])
    expect(screen.getByText('<b>x</b>.csv')).toBeTruthy()
    expect(container.querySelector('b')).toBeNull()
  })

  it('test_preview_button_opens_the_dialog_for_that_file', () => {
    show([xlsx, makeFile({ id: 'p', filename: 'p.png' })])
    fireEvent.click(screen.getByRole('button', { name: 'Preview p.png' }))
    expect(screen.getByTestId('dialog').textContent).toBe('dialog:p.png')
  })

  it('test_download_button_calls_the_api', () => {
    download.mockResolvedValue(undefined)
    show([xlsx])
    fireEvent.click(screen.getByRole('button', { name: 'Download report.xlsx' }))
    expect(download).toHaveBeenCalledWith('w', xlsx)
  })

  it('test_save_button_saves_and_toasts', async () => {
    save.mockResolvedValue({ id: 'd', filename: 'report.xlsx' } as never)
    show([xlsx])
    fireEvent.click(screen.getByRole('button', { name: 'Save to library: report.xlsx' }))
    await waitFor(() =>
      expect(getToasts()[0]).toMatchObject({ kind: 'success', title: 'Saved to library' })
    )
    expect(save).toHaveBeenCalledWith('w', 'x1')
  })

  it('disables Save while it runs and then shows In library instead of the button', async () => {
    let finish!: (value: never) => void
    save.mockReturnValue(new Promise((resolve) => (finish = resolve as never)))
    show([xlsx])
    const button = screen.getByRole('button', { name: 'Save to library: report.xlsx' }) as HTMLButtonElement
    fireEvent.click(button)
    expect(button.disabled).toBe(true)
    fireEvent.click(button)
    expect(save).toHaveBeenCalledTimes(1)
    await act(async () => finish({ id: 'd', filename: 'report.xlsx' } as never))
    expect(screen.queryByRole('button', { name: /^Save to library/ })).toBeNull()
    expect(screen.getByText('In library')).toBeTruthy()
  })

  it('a failed save names the reason', async () => {
    save.mockRejectedValue({ response: { status: 409, data: { detail: 'name_taken' } } })
    show([xlsx])
    fireEvent.click(screen.getByRole('button', { name: 'Save to library: report.xlsx' }))
    await waitFor(() =>
      expect(getToasts()[0]).toMatchObject({
        kind: 'error',
        title: 'A library file with this name already exists',
      })
    )
    // A failed save leaves the button usable for a retry.
    expect(
      (screen.getByRole('button', { name: 'Save to library: report.xlsx' }) as HTMLButtonElement).disabled
    ).toBe(false)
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

  it('shows a placeholder tile until the thumbnail has loaded', () => {
    stubObserver()
    show([makeFile()], { layout: 'thumbnails' })
    expect(screen.getByTestId('thumb-placeholder')).toBeTruthy()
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
    expect(await screen.findByRole('button', { name: 'Download photo.png' })).toBeTruthy()
    expect(screen.getByText('photo.png')).toBeTruthy()
  })

  it('test_non_image_on_a_user_message_uses_the_chip_layout', () => {
    stubObserver()
    show([xlsx], { layout: 'thumbnails' })
    expect(screen.getByRole('button', { name: 'Download report.xlsx' })).toBeTruthy()
    expect(screen.queryByTestId('thumb-placeholder')).toBeNull()
  })
})

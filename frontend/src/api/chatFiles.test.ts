import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('./client', async () => {
  const actual = await vi.importActual<typeof import('./client')>('./client')
  return {
    ...actual,
    default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
  }
})

import apiClient from './client'
import {
  chatFileProblem,
  deleteChatFile,
  downloadChatFile,
  fetchPreviewBlob,
  fetchTablePreview,
  getChatFile,
  saveToLibrary,
  uploadChatFile,
} from './chatFiles'

const client = apiClient as unknown as {
  get: ReturnType<typeof vi.fn>
  post: ReturnType<typeof vi.fn>
  delete: ReturnType<typeof vi.fn>
}

beforeEach(() => {
  client.get.mockReset()
  client.post.mockReset()
  client.delete.mockReset()
})

describe('chat file requests', () => {
  it('test_fetch_preview_blob_returns_blob_and_content_type', async () => {
    const blob = new Blob(['x'])
    client.get.mockResolvedValue({ data: blob, headers: { 'content-type': 'application/pdf' } })
    const signal = new AbortController().signal
    const result = await fetchPreviewBlob('w', 'f1', signal)
    expect(result).toEqual({ blob, contentType: 'application/pdf' })
    expect(client.get).toHaveBeenCalledWith('/api/workspaces/w/chat-files/f1/preview', {
      responseType: 'blob',
      signal,
    })
  })

  it('test_content_type_parameters_are_dropped', async () => {
    client.get.mockResolvedValue({
      data: new Blob(['x']),
      headers: { 'content-type': 'Text/Plain; charset=utf-8' },
    })
    expect((await fetchPreviewBlob('w', 'f1')).contentType).toBe('text/plain')
  })

  it('test_fetch_table_preview_calls_preview_json', async () => {
    const body = { sheets: [], note: null }
    client.get.mockResolvedValue({ data: body })
    const signal = new AbortController().signal
    expect(await fetchTablePreview('w', 'f1', signal)).toBe(body)
    expect(client.get).toHaveBeenCalledWith('/api/workspaces/w/chat-files/f1/preview', {
      signal,
    })
  })

  it('test_get_chat_file_path', async () => {
    client.get.mockResolvedValue({ data: { id: 'f1' } })
    await getChatFile('w', 'f1')
    expect(client.get).toHaveBeenCalledWith('/api/workspaces/w/chat-files/f1')
  })

  it('test_upload_posts_form_data_to_the_session_route', async () => {
    client.post.mockResolvedValue({ data: { id: 'f1' } })
    const file = new File(['a'], 'a.txt', { type: 'text/plain' })
    await uploadChatFile('w', 's1', file)
    const [url, form] = client.post.mock.calls[0]
    expect(url).toBe('/api/workspaces/w/playground/sessions/s1/files')
    expect(form).toBeInstanceOf(FormData)
    expect((form as FormData).get('file')).toBeInstanceOf(File)
  })

  it('test_save_to_library_posts_body_and_returns_item', async () => {
    const item = { id: 'doc1' }
    client.post.mockResolvedValue({ data: item })
    expect(await saveToLibrary('w', 'f1', { name: 'x.csv' })).toBe(item)
    expect(client.post).toHaveBeenCalledWith(
      '/api/workspaces/w/chat-files/f1/save-to-library',
      { name: 'x.csv' }
    )
  })

  it('test_delete_chat_file_path', async () => {
    client.delete.mockResolvedValue({})
    await deleteChatFile('w', 'f1')
    expect(client.delete).toHaveBeenCalledWith('/api/workspaces/w/chat-files/f1')
  })
})

describe('downloadChatFile', () => {
  const originalCreate = URL.createObjectURL
  const originalRevoke = URL.revokeObjectURL
  afterEach(() => {
    URL.createObjectURL = originalCreate
    URL.revokeObjectURL = originalRevoke
    vi.restoreAllMocks()
  })

  it('test_download_creates_anchor_and_revokes', async () => {
    URL.createObjectURL = vi.fn(() => 'blob:dl')
    URL.revokeObjectURL = vi.fn()
    client.get.mockResolvedValue({ data: new Blob(['x']) })
    let downloadName = ''
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement
    ) {
      downloadName = this.download
    })
    await downloadChatFile('w', { id: 'f1', filename: 'report.xlsx' })
    expect(client.get).toHaveBeenCalledWith('/api/workspaces/w/chat-files/f1/download', {
      responseType: 'blob',
    })
    expect(downloadName).toBe('report.xlsx')
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:dl')
  })
})

describe('chatFileProblem', () => {
  const failure = (status: number, detail?: string) => ({
    response: { status, data: { detail } },
  })

  it.each([
    [failure(410), 'gone'],
    [failure(404), 'gone'],
    [failure(503, 'preview_busy'), 'busy'],
    [failure(422, 'preview_failed'), 'unreadable'],
    [failure(415, 'preview_not_available'), 'no_preview'],
    [failure(409, 'name_taken'), 'name_taken'],
    [failure(400, 'type_not_allowed_in_library'), 'type_not_allowed'],
    [failure(400, 'name_required'), 'failed'],
    [failure(500), 'failed'],
    [new Error('network'), 'failed'],
  ])('test_chat_file_problem_mapping %#', (error, expected) => {
    expect(chatFileProblem(error)).toBe(expected)
  })
})

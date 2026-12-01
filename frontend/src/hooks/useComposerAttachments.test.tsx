import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ChatFile } from '../api/chatFiles'
import { useComposerAttachments } from './useComposerAttachments'

const uploadChatFile = vi.fn()
const deleteChatFile = vi.fn()

vi.mock('../api/chatFiles', () => ({
  uploadChatFile: (...args: unknown[]) => uploadChatFile(...args),
  deleteChatFile: (...args: unknown[]) => deleteChatFile(...args),
}))

function png(name: string): File {
  return new File(['x'], name, { type: 'image/png' })
}

function chatFile(name: string): ChatFile {
  return { id: `id-${name}`, filename: name } as unknown as ChatFile
}

const created: string[] = []
const revoked: string[] = []

beforeEach(() => {
  uploadChatFile.mockReset()
  deleteChatFile.mockReset().mockResolvedValue(undefined)
  created.length = 0
  revoked.length = 0
  let n = 0
  vi.stubGlobal('URL', {
    ...URL,
    createObjectURL: vi.fn(() => {
      const url = `blob:test-${(n += 1)}`
      created.push(url)
      return url
    }),
    revokeObjectURL: vi.fn((url: string) => revoked.push(url)),
  })
})

afterEach(() => vi.unstubAllGlobals())

function setup(sessionId: string | null = 's1') {
  return renderHook(({ session }) => useComposerAttachments('ws', session), {
    initialProps: { session: sessionId },
  })
}

describe('useComposerAttachments', () => {
  it('uploads one at a time, in order', async () => {
    let running = 0
    let maxConcurrent = 0
    const order: string[] = []
    uploadChatFile.mockImplementation(async (_ws: string, _s: string, file: File) => {
      running += 1
      maxConcurrent = Math.max(maxConcurrent, running)
      order.push(file.name)
      await new Promise((resolve) => setTimeout(resolve, 5))
      running -= 1
      return chatFile(file.name)
    })
    const { result } = setup()
    act(() => result.current.add([png('f1.png'), png('f2.png'), png('f3.png')]))
    await waitFor(() => expect(result.current.busy).toBe(false))
    expect(maxConcurrent).toBe(1)
    expect(order).toEqual(['f1.png', 'f2.png', 'f3.png'])
    expect(result.current.ids).toEqual(['id-f1.png', 'id-f2.png', 'id-f3.png'])
  })

  it('does not upload an invalid file and still uploads the rest', async () => {
    uploadChatFile.mockImplementation(async (_w: string, _s: string, file: File) => chatFile(file.name))
    const { result } = setup()
    act(() => result.current.add([new File(['x'], 'run.exe'), png('ok.png')]))
    await waitFor(() => expect(result.current.busy).toBe(false))
    expect(uploadChatFile).toHaveBeenCalledTimes(1)
    expect(result.current.items[0]).toMatchObject({ status: 'error' })
    expect(result.current.items[0].error).toContain('Not supported')
    expect(result.current.ids).toEqual(['id-ok.png'])
  })

  it('shows the server message for a failed upload and continues', async () => {
    uploadChatFile.mockImplementation(async (_w: string, _s: string, file: File) => {
      if (file.name === 'f2.png') throw { response: { data: { detail: 'image_rejected' } } }
      return chatFile(file.name)
    })
    const { result } = setup()
    act(() => result.current.add([png('f1.png'), png('f2.png'), png('f3.png')]))
    await waitFor(() => expect(result.current.busy).toBe(false))
    expect(result.current.items.map((item) => item.status)).toEqual(['ready', 'error', 'ready'])
    expect(result.current.items[1].error).toBe('This image could not be processed.')
    expect(result.current.ids).toHaveLength(2)
  })

  it('removes an uploaded file on the server and revokes its URL', async () => {
    uploadChatFile.mockResolvedValue(chatFile('a.png'))
    const { result } = setup()
    act(() => result.current.add([png('a.png')]))
    await waitFor(() => expect(result.current.busy).toBe(false))
    const key = result.current.items[0].key
    await act(() => result.current.remove(key))
    expect(deleteChatFile).toHaveBeenCalledTimes(1)
    expect(deleteChatFile).toHaveBeenCalledWith('ws', 'id-a.png')
    expect(revoked).toEqual(created)
    expect(result.current.items).toEqual([])
  })

  it('removing an errored item deletes nothing', async () => {
    const { result } = setup()
    act(() => result.current.add([new File(['x'], 'run.exe')]))
    await act(() => result.current.remove(result.current.items[0].key))
    expect(deleteChatFile).not.toHaveBeenCalled()
    expect(result.current.items).toEqual([])
  })

  it('clear revokes URLs and empties without deleting', async () => {
    uploadChatFile.mockResolvedValue(chatFile('a.png'))
    const { result } = setup()
    act(() => result.current.add([png('a.png')]))
    await waitFor(() => expect(result.current.busy).toBe(false))
    act(() => result.current.clear())
    expect(deleteChatFile).not.toHaveBeenCalled()
    expect(revoked).toEqual(created)
    expect(result.current.items).toEqual([])
  })

  it('clears when the session changes', async () => {
    uploadChatFile.mockResolvedValue(chatFile('a.png'))
    const { result, rerender } = setup('s1')
    act(() => result.current.add([png('a.png')]))
    await waitFor(() => expect(result.current.busy).toBe(false))
    rerender({ session: 's2' })
    expect(result.current.items).toEqual([])
    expect(revoked).toEqual(created)
    expect(deleteChatFile).not.toHaveBeenCalled()
  })

  it('revokes URLs on unmount', async () => {
    uploadChatFile.mockResolvedValue(chatFile('a.png'))
    const { result, unmount } = setup()
    act(() => result.current.add([png('a.png')]))
    await waitFor(() => expect(result.current.busy).toBe(false))
    unmount()
    expect(revoked).toEqual(created)
  })

  it('is busy only while an upload runs', async () => {
    let release: (value: ChatFile) => void = () => undefined
    uploadChatFile.mockImplementation(() => new Promise<ChatFile>((resolve) => (release = resolve)))
    const { result } = setup()
    expect(result.current.busy).toBe(false)
    act(() => result.current.add([png('a.png')]))
    expect(result.current.busy).toBe(true)
    await waitFor(() => expect(uploadChatFile).toHaveBeenCalled())
    await act(async () => release(chatFile('a.png')))
    await waitFor(() => expect(result.current.busy).toBe(false))
  })

  it('lists only ready items in ids', async () => {
    uploadChatFile.mockImplementation(async (_w: string, _s: string, file: File) => {
      if (file.name === 'bad.png') throw new Error('image_rejected')
      if (file.name === 'slow.png') return new Promise<ChatFile>(() => undefined)
      return chatFile(file.name)
    })
    const { result } = setup()
    act(() => result.current.add([png('ok.png'), png('bad.png'), png('slow.png')]))
    await waitFor(() => expect(result.current.items[1].status).toBe('error'))
    expect(result.current.items[2].status).toBe('uploading')
    expect(result.current.ids).toEqual(['id-ok.png'])
  })
})

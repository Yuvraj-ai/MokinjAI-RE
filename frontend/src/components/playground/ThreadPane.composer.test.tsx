import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { AgentCapabilities, AgentFiles } from '../../api/agents'
import { installBlobUrlSpies } from '../../test-utils/blobUrls'
import { makeFile } from '../../test-utils/chatFileFixtures'
import ThreadPane from './ThreadPane'

// jsdom has no scrollIntoView; the thread calls it after every update.
Element.prototype.scrollIntoView = () => {}

const streamSessionChat = vi.fn()
const uploadChatFile = vi.fn()
const deleteChatFile = vi.fn()

vi.mock('../../api/playground', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api/playground')>()
  return { ...actual, streamSessionChat: (...args: unknown[]) => streamSessionChat(...args) }
})
vi.mock('../../api/chatFiles', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api/chatFiles')>()),
  uploadChatFile: (...args: unknown[]) => uploadChatFile(...args),
  deleteChatFile: (...args: unknown[]) => deleteChatFile(...args),
}))
vi.mock('./AttachmentChips', () => ({
  default: (props: { files: { id: string }[]; layout: string; canSave: boolean }) => (
    <span>{`chips:${props.layout}:${props.files.map((f) => f.id).join(',')}:save:${props.canSave}`}</span>
  ),
}))
vi.mock('./AgentResponseRenderer', () => ({
  default: (props: { onFollowUp?: (message: string) => void }) => (
    <button type="button" onClick={() => props.onFollowUp?.('next question')}>
      follow up
    </button>
  ),
}))

const session = {
  id: 's1',
  workspace_id: 'w',
  agent_id: 'a',
  title: 'Chat',
  created_by: null,
  created_at: '',
  updated_at: '',
}

const IMAGES_ONLY: AgentFiles = { media_upload: ['image'], document_upload: false, document_output: false }
const IMAGES_AND_DOCS: AgentFiles = { media_upload: ['image'], document_upload: true, document_output: false }
const DOCS_ONLY: AgentFiles = { media_upload: [], document_upload: true, document_output: false }

const caps = (modalities: ('text' | 'image')[]) =>
  ({ input_modalities: modalities }) as unknown as AgentCapabilities

let spies: ReturnType<typeof installBlobUrlSpies>
let nextId = 0

beforeEach(() => {
  spies = installBlobUrlSpies()
  streamSessionChat.mockReset()
  deleteChatFile.mockReset().mockResolvedValue(undefined)
  nextId = 0
  uploadChatFile.mockReset().mockImplementation(async (_w: string, _s: string, file: File) =>
    makeFile({ id: `up-${(nextId += 1)}`, filename: file.name })
  )
})

afterEach(() => {
  cleanup()
  spies.restore()
})

function png(name = 'a.png'): File {
  return new File(['x'], name, { type: 'image/png' })
}

function pane(over: Partial<React.ComponentProps<typeof ThreadPane>> = {}) {
  const props: React.ComponentProps<typeof ThreadPane> = {
    workspaceId: 'w',
    session,
    messages: [],
    readOnly: false,
    outputFormat: 'markdown',
    availableFormats: ['markdown'],
    capabilities: caps(['text', 'image']),
    agentFiles: IMAGES_ONLY,
    onOutputFormatChange: () => {},
    onTurnEnded: () => {},
    ...over,
  }
  const view = render(<ThreadPane {...props} />)
  return { ...view, props }
}

function chooseFiles(files: File[]) {
  const input = screen.getByTestId('composer-file-input') as HTMLInputElement
  fireEvent.change(input, { target: { files } })
}

function attachButton() {
  return screen.getByRole('button', { name: 'Attach files' }) as HTMLButtonElement
}

async function settle() {
  await waitFor(() => expect(screen.queryByLabelText('Uploading')).toBeNull())
}

describe('composer: attach, paste and drop', () => {
  it('enables the attach button and accepts only the allowed kinds', () => {
    pane()
    expect(attachButton().disabled).toBe(false)
    const accept = (screen.getByTestId('composer-file-input') as HTMLInputElement).accept
    expect(accept).toContain('image/png')
    expect(accept).not.toContain('.pdf')
  })

  it('accepts documents as well when Document upload is on', () => {
    pane({ agentFiles: IMAGES_AND_DOCS })
    const accept = (screen.getByTestId('composer-file-input') as HTMLInputElement).accept
    expect(accept).toContain('image/png')
    expect(accept).toContain('.pdf')
  })

  it('uploads chosen files and shows the strip', async () => {
    pane()
    chooseFiles([png('one.png'), png('two.png')])
    await settle()
    expect(uploadChatFile).toHaveBeenCalledTimes(2)
    expect(screen.getByRole('img', { name: 'one.png' })).toBeTruthy()
    expect(screen.getByRole('img', { name: 'two.png' })).toBeTruthy()
  })

  it('uploads a pasted image and leaves plain text paste alone', async () => {
    pane()
    const box = screen.getByPlaceholderText(/Message Chat/)
    const text = fireEvent.paste(box, { clipboardData: { files: [], getData: () => 'hello' } })
    expect(text).toBe(true)
    expect(uploadChatFile).not.toHaveBeenCalled()
    fireEvent.paste(box, { clipboardData: { files: [png('shot.png')], getData: () => '' } })
    await settle()
    expect(uploadChatFile).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('img', { name: 'shot.png' })).toBeTruthy()
  })

  it('uploads files dropped on the footer', async () => {
    const { container } = pane()
    const footer = container.querySelector('footer') as HTMLElement
    fireEvent.drop(footer, { dataTransfer: { files: [png('dropped.png')], types: ['Files'] } })
    await settle()
    expect(uploadChatFile).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('img', { name: 'dropped.png' })).toBeTruthy()
  })

  it('removes an item and deletes the upload', async () => {
    pane()
    chooseFiles([png('one.png')])
    await settle()
    fireEvent.click(screen.getByRole('button', { name: 'Remove one.png' }))
    await waitFor(() => expect(screen.queryByRole('img', { name: 'one.png' })).toBeNull())
    expect(deleteChatFile).toHaveBeenCalledWith('w', 'up-1')
  })

  it('keeps an unsupported file visible with its message and uploads nothing for it', async () => {
    pane({ agentFiles: IMAGES_AND_DOCS })
    chooseFiles([new File(['x'], 'run.exe')])
    expect(await screen.findByText(/Not supported\./)).toBeTruthy()
    expect(uploadChatFile).not.toHaveBeenCalled()
  })

  it('clears the strip when the session changes', async () => {
    const { rerender, props } = pane()
    chooseFiles([png('one.png')])
    await settle()
    rerender(<ThreadPane {...props} session={{ ...session, id: 's2' }} />)
    expect(screen.queryByRole('img', { name: 'one.png' })).toBeNull()
  })
})

describe('composer: sending', () => {
  const messageEvent = { type: 'message', user_message_id: 'u', assistant_message_id: 'a' } as const
  const done = { type: 'done', usage: null, cost_usd: 0, status: 'completed' } as const

  function script(events: unknown[]) {
    streamSessionChat.mockImplementation(async function* () {
      for (const event of events) yield event
    })
  }

  it('sends the ids with empty text when only images are attached', async () => {
    script([messageEvent, done])
    pane()
    chooseFiles([png('one.png'), png('two.png')])
    await settle()
    const send = screen.getByRole('button', { name: /Send/ }) as HTMLButtonElement
    expect(send.disabled).toBe(false)
    fireEvent.click(send)
    await waitFor(() => expect(streamSessionChat).toHaveBeenCalledTimes(1))
    const args = streamSessionChat.mock.calls[0]
    expect(args[2]).toBe('')
    expect(args[5]).toEqual(['up-1', 'up-2'])
  })

  it('keeps send disabled with no text and no attachment', () => {
    pane()
    expect((screen.getByRole('button', { name: /Send/ }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('does not send while an upload runs, by button or by Enter', async () => {
    script([messageEvent, done])
    let finish: (file: ReturnType<typeof makeFile>) => void = () => undefined
    uploadChatFile.mockImplementation(() => new Promise((resolve) => (finish = resolve)))
    pane()
    const box = screen.getByPlaceholderText(/Message Chat/)
    fireEvent.change(box, { target: { value: 'look at this' } })
    chooseFiles([png('slow.png')])
    await waitFor(() => expect(uploadChatFile).toHaveBeenCalled())
    const send = screen.getByRole('button', { name: /Send/ }) as HTMLButtonElement
    expect(send.disabled).toBe(true)
    fireEvent.keyDown(box, { key: 'Enter' })
    expect(streamSessionChat).not.toHaveBeenCalled()
    await act(async () => finish(makeFile({ id: 'late', filename: 'slow.png' })))
    await settle()
    expect(send.disabled).toBe(false)
    fireEvent.keyDown(box, { key: 'Enter' })
    await waitFor(() => expect(streamSessionChat).toHaveBeenCalledTimes(1))
    expect(streamSessionChat.mock.calls[0][5]).toEqual(['late'])
  })

  it('does not send an errored item and is not blocked by it', async () => {
    script([messageEvent, done])
    uploadChatFile.mockImplementation(async (_w: string, _s: string, file: File) => {
      if (file.name === 'bad.png') throw { response: { data: { detail: 'image_rejected' } } }
      return makeFile({ id: 'good', filename: file.name })
    })
    pane()
    chooseFiles([png('good.png'), png('bad.png')])
    await settle()
    expect(screen.getByText('This image could not be processed.')).toBeTruthy()
    const send = screen.getByRole('button', { name: /Send/ }) as HTMLButtonElement
    expect(send.disabled).toBe(false)
    fireEvent.click(send)
    await waitFor(() => expect(streamSessionChat).toHaveBeenCalledTimes(1))
    expect(streamSessionChat.mock.calls[0][5]).toEqual(['good'])
  })

  it('sends a follow-up without attachment ids', async () => {
    script([messageEvent, done])
    pane({
      messages: [
        {
          id: 'm1', session_id: 's1', role: 'assistant', content: 'pick', reasoning: null, activity: null,
          structured: null, status: 'completed', usage: null, cost_usd: null, execution_id: null,
          output_format: 'openui', openui_repair: null, created_at: '',
        },
      ],
    })
    chooseFiles([png('keep.png')])
    await settle()
    fireEvent.click(screen.getByRole('button', { name: 'follow up' }))
    await waitFor(() => expect(streamSessionChat).toHaveBeenCalledTimes(1))
    expect(streamSessionChat.mock.calls[0][2]).toBe('next question')
    expect(streamSessionChat.mock.calls[0][5]).toEqual([])
    expect(screen.getByRole('img', { name: 'keep.png' })).toBeTruthy()
  })

  it('renders no empty bubble for an image-only message', () => {
    const { container } = pane({
      messages: [
        {
          id: 'u1', session_id: 's1', role: 'user', content: '', reasoning: null, activity: null,
          structured: null, status: null, usage: null, cost_usd: null, execution_id: null,
          output_format: 'markdown', openui_repair: null, created_at: '',
          attachments: [makeFile({ id: 'img1', filename: 'photo.png' })],
        },
      ],
    })
    expect(screen.getByText('chips:thumbnails:img1:save:true')).toBeTruthy()
    expect(container.querySelectorAll('p.rounded-2xl').length).toBe(0)
  })
})

describe('composer: the strip across a send', () => {
  const messageEvent = { type: 'message', user_message_id: 'u', assistant_message_id: 'a' } as const

  function gated(events: { before: unknown[]; after: unknown[] }) {
    let release: () => void = () => undefined
    const gate = new Promise<void>((resolve) => (release = resolve))
    streamSessionChat.mockImplementation(async function* () {
      for (const event of events.before) yield event
      await gate
      for (const event of events.after) yield event
    })
    return () => release()
  }

  async function attachAndSend(text = 'look') {
    chooseFiles([png('keep.png')])
    await settle()
    const box = screen.getByPlaceholderText(/Message Chat/)
    fireEvent.change(box, { target: { value: text } })
    fireEvent.click(screen.getByRole('button', { name: /Send/ }))
    await waitFor(() => expect(streamSessionChat).toHaveBeenCalled())
  }

  const strip = () => screen.queryByRole('img', { name: 'keep.png' })

  /** A stream that fails on its first read, like a refused request. */
  function throwing(error: unknown) {
    streamSessionChat.mockImplementation(() => ({
      [Symbol.asyncIterator]() {
        return this
      },
      next: async () => {
        throw error
      },
    }))
  }

  it.each([
    ['token', { type: 'token', delta: 'Hi' }],
    ['reasoning', { type: 'reasoning', delta: 'hmm' }],
    ['activity', { type: 'activity', payload: { type: 'files_staged', names: ['a.csv'] } }],
    ['done', { type: 'done', usage: null, cost_usd: 0, status: 'completed' }],
  ])('clears the strip at the first %s event, not at the message event', async (_name, event) => {
    const release = gated({ before: [messageEvent], after: [event] })
    pane()
    await attachAndSend()
    await waitFor(() => expect(streamSessionChat).toHaveBeenCalledTimes(1))
    expect(strip()).toBeTruthy()
    await act(async () => release())
    await waitFor(() => expect(strip()).toBeNull())
    expect(deleteChatFile).not.toHaveBeenCalled()
  })

  it('keeps the strip after a sandbox_busy refusal, shows the server text and resends the same ids', async () => {
    const detail = 'The sandbox is busy. Try again in about 30 seconds.'
    const release = gated({
      before: [messageEvent],
      after: [{ type: 'error', detail, code: 'sandbox_busy', retryAfterS: 30 }],
    })
    pane()
    await attachAndSend()
    await act(async () => release())
    expect(await screen.findByText(detail)).toBeTruthy()
    expect(strip()).toBeTruthy()
    streamSessionChat.mockImplementation(async function* () {
      yield { type: 'done', usage: null, cost_usd: 0, status: 'completed' }
    })
    const box = screen.getByPlaceholderText(/Message Chat/)
    fireEvent.change(box, { target: { value: 'again' } })
    fireEvent.click(screen.getByRole('button', { name: /Send/ }))
    await waitFor(() => expect(streamSessionChat).toHaveBeenCalledTimes(2))
    expect(streamSessionChat.mock.calls[1][5]).toEqual(['up-1'])
  })

  it('keeps the strip after an error that arrives before the message event', async () => {
    streamSessionChat.mockImplementation(async function* () {
      yield { type: 'error', detail: 'media_upload_off', code: 'media_upload_off' }
    })
    pane()
    await attachAndSend()
    expect(
      await screen.findByText("Image upload is turned off in this agent's Files settings.")
    ).toBeTruthy()
    expect(strip()).toBeTruthy()
    expect(screen.queryByText('media_upload_off')).toBeNull()
  })

  it('clears the strip after an error that follows the message event (the files are linked)', async () => {
    streamSessionChat.mockImplementation(async function* () {
      yield messageEvent
      yield { type: 'error', detail: 'model: no model is set for this agent' }
    })
    pane()
    await attachAndSend()
    expect(await screen.findByText('model: no model is set for this agent')).toBeTruthy()
    await waitFor(() => expect(strip()).toBeNull())
  })

  it('maps attachment_not_found from an error event and clears the strip', async () => {
    streamSessionChat.mockImplementation(async function* () {
      yield { type: 'error', detail: 'attachment_not_found', code: 'attachment_not_found' }
    })
    pane()
    await attachAndSend()
    expect(
      await screen.findByText('Those attachments are no longer available. Attach them again.')
    ).toBeTruthy()
    await waitFor(() => expect(strip()).toBeNull())
  })

  it('maps a thrown attachment_not_found the same way and clears the strip', async () => {
    throwing(new Error('attachment_not_found'))
    pane()
    await attachAndSend()
    expect(
      await screen.findByText('Those attachments are no longer available. Attach them again.')
    ).toBeTruthy()
    await waitFor(() => expect(strip()).toBeNull())
  })

  it.each([
    ['too_many_attachments', 'You can attach up to 10 images and 10 documents per message.'],
    ['file_too_large', 'This file is larger than the allowed size.'],
    ['media_upload_off', "Image upload is turned off in this agent's Files settings."],
  ])('shows a sentence for a thrown %s and keeps the strip', async (code, sentence) => {
    throwing(new Error(code))
    pane()
    await attachAndSend()
    expect(await screen.findByText(sentence)).toBeTruthy()
    expect(screen.queryByText(code)).toBeNull()
    expect(strip()).toBeTruthy()
  })

  it('clears the strip when the turn is stopped after the message was stored', async () => {
    streamSessionChat.mockImplementation(async function* () {
      yield messageEvent
      throw new DOMException('aborted', 'AbortError')
    })
    pane()
    await attachAndSend()
    await waitFor(() => expect(strip()).toBeNull())
  })

  it('leaves the strip alone for a plain network failure before the message event', async () => {
    throwing(new Error('Failed to fetch'))
    pane()
    await attachAndSend()
    expect(await screen.findByText('Failed to fetch')).toBeTruthy()
    expect(strip()).toBeTruthy()
  })
})

describe('composer: accessibility and drag feedback', () => {
  it('keeps a polite live region for the hint line', () => {
    const { container } = pane()
    expect(container.querySelector('footer [aria-live="polite"]')).not.toBeNull()
  })

  it('gives the attach button a focus ring and a 36px hit area', () => {
    pane()
    expect(attachButton().className).toContain('focus-visible:ring-2')
    expect(attachButton().className).toMatch(/\bp-2\.5\b/)
  })

  it('highlights the footer while files are dragged over it and clears on leave and drop', () => {
    const { container } = pane()
    const footer = container.querySelector('footer') as HTMLElement
    expect(footer.getAttribute('data-dragging')).toBeNull()
    fireEvent.dragEnter(footer, { dataTransfer: { types: ['Files'] } })
    expect(footer.getAttribute('data-dragging')).toBe('true')
    fireEvent.dragLeave(footer, { dataTransfer: { types: ['Files'] } })
    expect(footer.getAttribute('data-dragging')).toBeNull()
    fireEvent.dragEnter(footer, { dataTransfer: { types: ['Files'] } })
    fireEvent.drop(footer, { dataTransfer: { files: [png('d.png')], types: ['Files'] } })
    expect(footer.getAttribute('data-dragging')).toBeNull()
  })

  it('does not highlight when attaching is off', () => {
    const { container } = pane({ agentFiles: null })
    const footer = container.querySelector('footer') as HTMLElement
    fireEvent.dragEnter(footer, { dataTransfer: { types: ['Files'] } })
    expect(footer.getAttribute('data-dragging')).toBeNull()
  })

  it('explains the disabled button without a session in its title', () => {
    pane({ session: null, agentFiles: null })
    expect(attachButton().title).toBe('Select a session to attach files.')
  })
})

describe('composer: disabled with a reason', () => {
  it('says to turn on the switches when the agent has no Files settings', () => {
    pane({ agentFiles: null })
    expect(attachButton().disabled).toBe(true)
    expect(screen.getByText("Turn on Image upload or Document upload in the agent's Files settings.")).toBeTruthy()
  })

  it('says the model cannot read images when only Image upload is on', () => {
    pane({ capabilities: caps(['text']) })
    expect(attachButton().disabled).toBe(true)
    expect(screen.getByText('This model cannot read images.')).toBeTruthy()
  })

  it('tells a viewer they cannot attach files', () => {
    pane({ readOnly: true })
    expect(attachButton().disabled).toBe(true)
    expect(screen.getByText('Viewers cannot attach files.')).toBeTruthy()
  })

  it('disables the button without a session and shows no reason line', () => {
    pane({ session: null, agentFiles: null })
    expect(attachButton().disabled).toBe(true)
    expect(screen.queryByText(/Turn on Image upload/)).toBeNull()
  })

  it('takes documents with a text-only model and refuses an image inline', async () => {
    pane({ agentFiles: IMAGES_AND_DOCS, capabilities: caps(['text']) })
    const accept = (screen.getByTestId('composer-file-input') as HTMLInputElement).accept
    expect(accept).toContain('.pdf')
    expect(accept).not.toContain('image/png')
    chooseFiles([png('photo.png')])
    expect(
      await screen.findByText('This model cannot read images. You can still attach documents.')
    ).toBeTruthy()
    expect(uploadChatFile).not.toHaveBeenCalled()
  })

  it('names the document switch when a document is refused', async () => {
    pane({ agentFiles: IMAGES_ONLY })
    chooseFiles([new File(['x'], 'plan.pdf', { type: 'application/pdf' })])
    expect(await screen.findByText("Turn on Document upload in the agent's Files settings.")).toBeTruthy()
    expect(uploadChatFile).not.toHaveBeenCalled()
  })

  it('works for documents alone', async () => {
    pane({ agentFiles: DOCS_ONLY, capabilities: caps(['text']) })
    expect(attachButton().disabled).toBe(false)
    chooseFiles([new File(['x'], 'plan.pdf', { type: 'application/pdf' })])
    await settle()
    expect(uploadChatFile).toHaveBeenCalledTimes(1)
  })
})


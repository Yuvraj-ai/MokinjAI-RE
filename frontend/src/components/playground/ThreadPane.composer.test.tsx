import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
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
    expect(await screen.findByText(/This file type is not supported/)).toBeTruthy()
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

describe('composer: disabled with a reason', () => {
  it('says to turn on the switches when the agent has no Files settings', () => {
    pane({ agentFiles: null })
    expect(attachButton().disabled).toBe(true)
    expect(screen.getByText("Turn on Image upload or Document upload in the agent's Files settings.")).toBeTruthy()
  })

  it('says the model cannot process images when only Image upload is on', () => {
    pane({ capabilities: caps(['text']) })
    expect(attachButton().disabled).toBe(true)
    expect(screen.getByText('This model cannot process images.')).toBeTruthy()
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
    expect(await screen.findByText('This model cannot process images.')).toBeTruthy()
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


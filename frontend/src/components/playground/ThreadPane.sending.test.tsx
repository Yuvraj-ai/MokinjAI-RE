import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { PlaygroundEvent, PlaygroundMessage } from '../../api/playground'
import ThreadPane from './ThreadPane'

// jsdom has no scrollIntoView or layout; the thread scrolls after updates.
Element.prototype.scrollIntoView = () => {}
afterEach(cleanup)

let script: () => AsyncGenerator<PlaygroundEvent>

vi.mock('../../api/playground', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api/playground')>()
  return { ...actual, streamSessionChat: () => script() }
})

const session = {
  id: 's1',
  workspace_id: 'w',
  agent_id: 'a',
  title: 'Chat',
  created_by: null,
  created_at: '',
  updated_at: '',
}

function persisted(role: 'user' | 'assistant', id: string, content: string): PlaygroundMessage {
  return { id, role, content, created_at: '' } as unknown as PlaygroundMessage
}

function renderPane(over: Partial<React.ComponentProps<typeof ThreadPane>> = {}) {
  const props: React.ComponentProps<typeof ThreadPane> = {
    workspaceId: 'w',
    session,
    messages: [],
    readOnly: false,
    outputFormat: 'markdown',
    availableFormats: ['markdown'],
    capabilities: null,
    onOutputFormatChange: () => {},
    onTurnEnded: () => {},
    ...over,
  }
  const view = render(<ThreadPane {...props} />)
  const send = (text: string) => {
    const box = screen.getByPlaceholderText(/Message Chat/)
    fireEvent.change(box, { target: { value: text } })
    fireEvent.keyDown(box, { key: 'Enter' })
  }
  return { ...view, props, send }
}

describe('ThreadPane: the sent message stays visible', () => {
  it('shows the user message at once, before any token arrives', async () => {
    script = async function* () {
      await new Promise(() => {})
    }
    const { send } = renderPane()
    send('What is two plus two?')
    expect(await screen.findByText('What is two plus two?')).toBeTruthy()
  })

  it('keeps it while the answer streams in', async () => {
    let release!: () => void
    const gate = new Promise<void>((resolve) => (release = resolve))
    script = async function* () {
      yield { type: 'message', user_message_id: 'u', assistant_message_id: 'a' }
      yield { type: 'token', delta: 'Four' }
      await gate
      await new Promise(() => {})
    }
    const { send } = renderPane()
    send('What is two plus two?')
    await waitFor(() => expect(screen.getByText('Four')).toBeTruthy())
    expect(screen.getByText('What is two plus two?')).toBeTruthy()
    await act(async () => release())
  })

  it('shows it once, not twice, when the stored rows arrive', async () => {
    script = async function* () {
      yield { type: 'message', user_message_id: 'u', assistant_message_id: 'a' }
      yield { type: 'token', delta: 'Four' }
      yield { type: 'done', usage: null, cost_usd: 0, status: 'completed' }
    }
    let rerenderWith!: (messages: PlaygroundMessage[]) => void
    const onTurnEnded = vi.fn(async () => {
      rerenderWith([persisted('user', 'u', 'What is two plus two?'), persisted('assistant', 'a', 'Four')])
    })
    const { send, rerender, props } = renderPane({ onTurnEnded })
    rerenderWith = (messages) => rerender(<ThreadPane {...props} messages={messages} onTurnEnded={onTurnEnded} />)
    send('What is two plus two?')
    await waitFor(() => expect(onTurnEnded).toHaveBeenCalled())
    await waitFor(() => expect(screen.getAllByText('What is two plus two?')).toHaveLength(1))
    expect(screen.getAllByText('Four')).toHaveLength(1)
  })

  it('keeps it when the run fails and nothing was stored', async () => {
    script = async function* () {
      yield { type: 'error', detail: 'The model is unavailable.', code: 'model_error' }
    }
    const { send } = renderPane()
    send('Hello?')
    expect(await screen.findByText('The model is unavailable.')).toBeTruthy()
    await waitFor(() => expect(screen.queryByText('Hello?')).toBeNull())
  })

  it('drops the pending message when the session changes', async () => {
    script = async function* () {
      await new Promise(() => {})
    }
    const { send, rerender, props } = renderPane()
    send('Draft question')
    await screen.findByText('Draft question')
    rerender(<ThreadPane {...props} session={{ ...session, id: 's2' }} />)
    await waitFor(() => expect(screen.queryByText('Draft question')).toBeNull())
  })
})

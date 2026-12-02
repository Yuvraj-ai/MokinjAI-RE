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
      yield* [] as PlaygroundEvent[]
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
    const stored = [persisted('user', 'u', 'What is two plus two?'), persisted('assistant', 'a', 'Four')]
    const later: { rerenderWith: ((messages: PlaygroundMessage[]) => void) | null } = { rerenderWith: null }
    const onTurnEnded = vi.fn(async () => {
      later.rerenderWith?.(stored)
    })
    const { send, rerender, props } = renderPane({ onTurnEnded })
    later.rerenderWith = (messages) =>
      rerender(<ThreadPane {...props} messages={messages} onTurnEnded={onTurnEnded} />)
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
      yield* [] as PlaygroundEvent[]
      await new Promise(() => {})
    }
    const { send, rerender, props } = renderPane()
    send('Draft question')
    await screen.findByText('Draft question')
    rerender(<ThreadPane {...props} session={{ ...session, id: 's2' }} />)
    await waitFor(() => expect(screen.queryByText('Draft question')).toBeNull())
  })
})

/** Give the thread's scroll box fixed metrics and record what the pane writes to scrollTop. */
function instrument(thread: HTMLElement, start: number) {
  const metrics = { scrollHeight: 2000, clientHeight: 400, scrollTop: start }
  const writes: number[] = []
  Object.defineProperty(thread, 'scrollHeight', { get: () => metrics.scrollHeight })
  Object.defineProperty(thread, 'clientHeight', { get: () => metrics.clientHeight })
  Object.defineProperty(thread, 'scrollTop', {
    get: () => metrics.scrollTop,
    set: (value: number) => {
      writes.push(value)
      metrics.scrollTop = value
    },
  })
  return { metrics, writes }
}

const frame = () => new Promise((resolve) => requestAnimationFrame(() => resolve(null)))

describe('ThreadPane: scrolling while an answer streams', () => {
  function streaming() {
    let queue: string[] = []
    let wake: (() => void) | null = null
    const push = (delta: string) => {
      queue.push(delta)
      wake?.()
    }
    script = async function* () {
      yield { type: 'message', user_message_id: 'u', assistant_message_id: 'a' }
      for (;;) {
        while (queue.length === 0) await new Promise<void>((resolve) => (wake = resolve))
        const next = queue
        queue = []
        for (const delta of next) yield { type: 'token', delta }
      }
    }
    return push
  }

  it('does not pull a reader who scrolled up back to the bottom', async () => {
    const push = streaming()
    const { send } = renderPane()
    const thread = screen.getByTestId('thread-scroll')
    const { metrics, writes } = instrument(thread, 1600)
    send('Tell me a long story')
    await screen.findByText('Tell me a long story')

    // The reader scrolls up to re-read.
    metrics.scrollTop = 300
    fireEvent.scroll(thread)
    writes.length = 0

    push('Once upon a time')
    await screen.findByText('Once upon a time')
    metrics.scrollHeight = 2600
    push(' there was a very long answer')
    await screen.findByText(/there was a very long answer/)
    await act(async () => {
      await frame()
      await frame()
    })
    expect(writes).toEqual([])
    expect(metrics.scrollTop).toBe(300)
  })

  it('keeps following while the reader stays at the bottom, and again after they come back', async () => {
    const push = streaming()
    const { send } = renderPane()
    const thread = screen.getByTestId('thread-scroll')
    const { metrics, writes } = instrument(thread, 1600)
    send('Go')
    await screen.findByText('Go')

    push('first')
    await screen.findByText('first')
    await waitFor(() => expect(writes.length).toBeGreaterThan(0))
    expect(writes[writes.length - 1]).toBe(metrics.scrollHeight)

    metrics.scrollTop = 200
    fireEvent.scroll(thread)
    writes.length = 0
    push(' second')
    await screen.findByText(/second/)
    await act(async () => {
      await frame()
    })
    expect(writes).toEqual([])

    // Back at the bottom: following resumes.
    metrics.scrollHeight = 3000
    metrics.scrollTop = 3000 - 400 - 5
    fireEvent.scroll(thread)
    push(' third')
    await screen.findByText(/third/)
    await waitFor(() => expect(writes.length).toBeGreaterThan(0))
    expect(writes[writes.length - 1]).toBe(3000)
  })

  it('jumps to the bottom when the reader sends a new message', async () => {
    streaming()
    const { send } = renderPane()
    const thread = screen.getByTestId('thread-scroll')
    const { metrics, writes } = instrument(thread, 1600)
    metrics.scrollTop = 100
    fireEvent.scroll(thread)
    send('A new question')
    await screen.findByText('A new question')
    await waitFor(() => expect(writes.length).toBeGreaterThan(0))
    expect(writes[writes.length - 1]).toBe(metrics.scrollHeight)
  })
})

describe('ThreadPane: the waiting state', () => {
  it('shows the Thinking shimmer, not dots, until the answer starts', async () => {
    let release!: () => void
    const gate = new Promise<void>((resolve) => (release = resolve))
    script = async function* () {
      yield { type: 'message', user_message_id: 'u', assistant_message_id: 'a' }
      await gate
      yield { type: 'token', delta: 'Done' }
      await new Promise(() => {})
    }
    const { send } = renderPane()
    send('Hi')
    expect(await screen.findByRole('status', { name: 'Thinking' })).toBeTruthy()
    expect(screen.queryByText('…')).toBeNull()
    await act(async () => release())
    await screen.findByText('Done')
    expect(screen.queryByRole('status', { name: 'Thinking' })).toBeNull()
  })

  it('shows the queue position as text while waiting for a sandbox slot', async () => {
    script = async function* () {
      yield { type: 'queued', position: 3 }
      await new Promise(() => {})
    }
    const { send } = renderPane()
    send('Hi')
    expect(await screen.findByText('Waiting for a sandbox slot (position 3)…')).toBeTruthy()
    expect(screen.queryByRole('status', { name: 'Thinking' })).toBeNull()
  })

  it('shows the shimmer on the live thinking card while reasoning streams', async () => {
    script = async function* () {
      yield { type: 'reasoning', delta: 'Let me think' }
      await new Promise(() => {})
    }
    const { send } = renderPane()
    send('Hi')
    // The live card replaces the plain "Thinking…" label; the answer has not started.
    expect(await screen.findAllByRole('status', { name: 'Thinking' })).toHaveLength(1)
    expect(screen.queryByText('Thinking…')).toBeNull()
  })
})

describe('ThreadPane: a retried model attempt', () => {
  it('attempt_reset drops the failed attempt text and thinking', async () => {
    script = async function* () {
      yield { type: 'message', user_message_id: 'u', assistant_message_id: 'a' }
      yield { type: 'reasoning', delta: 'old' }
      yield { type: 'reasoning', delta: 'bad' }
      yield { type: 'token', delta: 'partial' }
      yield { type: 'attempt_reset', reasoningLength: 3, contentLength: 0 }
      yield { type: 'token', delta: 'final' }
      await new Promise(() => {})
    }
    const { send } = renderPane()
    send('Hi')
    await waitFor(() => expect(screen.getByText('final')).toBeTruthy())
    expect(screen.queryByText(/partial/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /Thinking|Thought/ }))
    expect(screen.getByText('old')).toBeTruthy()
    expect(screen.queryByText(/bad/)).toBeNull()
  })
})

import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import type { ChatFile } from '../../api/chatFiles'
import type { PlaygroundEvent, PlaygroundMessage } from '../../api/playground'
import { XLSX, makeFile } from '../../test-utils/chatFileFixtures'
import ThreadPane from './ThreadPane'

// jsdom has no scrollIntoView; the thread calls it after every update.
Element.prototype.scrollIntoView = () => {}
afterEach(cleanup)

let script: () => AsyncGenerator<PlaygroundEvent>

vi.mock('../../api/playground', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api/playground')>()
  return { ...actual, streamSessionChat: () => script() }
})
vi.mock('../../api/chatFiles', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api/chatFiles')>()),
  fetchPreviewBlob: vi.fn(),
}))
vi.mock('./AttachmentChips', () => ({
  default: (props: { files: ChatFile[]; layout: string; canSave: boolean }) => (
    <span>{`chips:${props.layout}:${props.files.map((f) => f.id).join(',')}:save:${props.canSave}`}</span>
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

function message(over: Partial<PlaygroundMessage>): PlaygroundMessage {
  return {
    id: 'm',
    session_id: 's1',
    role: 'assistant',
    content: 'done',
    reasoning: null,
    activity: null,
    structured: null,
    status: 'completed',
    usage: null,
    cost_usd: null,
    execution_id: null,
    output_format: 'markdown',
    openui_repair: null,
    created_at: '',
    ...over,
  }
}

function renderPane(messages: PlaygroundMessage[], readOnly = false) {
  render(
    <ThreadPane
      workspaceId="w"
      session={session}
      messages={messages}
      readOnly={readOnly}
      outputFormat="markdown"
      availableFormats={['markdown']}
      capabilities={null}
      onOutputFormatChange={() => {}}
      onTurnEnded={() => new Promise(() => {})}
    />
  )
}

const generated = makeFile({ id: 'g1', filename: 'r.xlsx', mime_type: XLSX, previewable: 'table' })
const delivered = {
  type: 'files_delivered' as const,
  files: [
    {
      id: 'e1',
      filename: 'live.csv',
      mime_type: 'text/csv',
      size: 3,
      category: 'document',
      expires_at: '2026-12-15T12:00:00Z',
    },
  ],
}

describe('ThreadPane attachments', () => {
  it('test_persisted_assistant_message_shows_chips', () => {
    renderPane([message({ id: 'a1', attachments: [generated] })])
    expect(screen.getByText('chips:chips:g1:save:true')).toBeTruthy()
  })

  it('test_live_files_delivered_event_shows_chips_before_reload', async () => {
    script = async function* () {
      yield { type: 'activity', payload: delivered }
      yield { type: 'token', delta: 'Here it is' }
      await new Promise(() => {})
    }
    renderPane([])
    const box = screen.getByPlaceholderText(/Message Chat/)
    fireEvent.change(box, { target: { value: 'make a csv' } })
    fireEvent.keyDown(box, { key: 'Enter' })
    expect(await screen.findByText('chips:chips:e1:save:true')).toBeTruthy()
  })

  it('test_user_message_shows_thumbnails', () => {
    renderPane([
      message({ id: 'u1', role: 'user', content: 'look', attachments: [makeFile({ id: 'i1' })] }),
    ])
    expect(screen.getByText('look')).toBeTruthy()
    expect(screen.getByText('chips:thumbnails:i1:save:true')).toBeTruthy()
  })

  it('test_message_without_attachments_field_renders', () => {
    renderPane([
      message({ id: 'u1', role: 'user', content: 'old question' }),
      message({ id: 'a1', content: 'old answer' }),
    ])
    expect(screen.getByText('old question')).toBeTruthy()
    expect(screen.getByText('old answer')).toBeTruthy()
    expect(screen.queryByText(/^chips:/)).toBeNull()
  })

  it('test_viewer_gets_canSave_false', () => {
    renderPane(
      [
        message({ id: 'u1', role: 'user', attachments: [makeFile({ id: 'i1' })] }),
        message({ id: 'a1', attachments: [generated] }),
      ],
      true
    )
    expect(screen.getByText('chips:thumbnails:i1:save:false')).toBeTruthy()
    expect(screen.getByText('chips:chips:g1:save:false')).toBeTruthy()
  })

  it('test_persisted_attachments_win_over_events', () => {
    renderPane([message({ id: 'a1', activity: [delivered], attachments: [generated] })])
    expect(screen.getByText('chips:chips:g1:save:true')).toBeTruthy()
  })

  it('an old row without attachments falls back to its files_delivered events', () => {
    renderPane([message({ id: 'a1', activity: [delivered] })])
    expect(screen.getByText('chips:chips:e1:save:true')).toBeTruthy()
  })
})

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import AgentConfigDialog from './AgentConfigDialog'
import type { Agent, AgentCapabilities, AgentFiles, AgentOptions } from '../../api/agents'
import { updateAgent } from '../../api/agents'
import { clearToasts, getToasts } from '../../lib/toast'

vi.mock('../../api/agents', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api/agents')>()),
  updateAgent: vi.fn(),
  createAgent: vi.fn(),
}))
vi.mock('../../api/prompts', () => ({ listPrompts: vi.fn().mockResolvedValue({ prompts: [] }) }))
vi.mock('../../api/files', () => ({
  listFolders: vi.fn().mockResolvedValue([]),
  listDocuments: vi.fn().mockResolvedValue({ documents: [], total: 0 }),
}))
vi.mock('../../api/searchCredentials', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api/searchCredentials')>()),
  listSearchCredentials: vi.fn().mockResolvedValue([]),
}))
vi.mock('../../api/externalDatabases', () => ({
  listExternalDatabases: vi.fn().mockResolvedValue([]),
}))
vi.mock('./LlmPicker', () => ({ default: () => null }))
vi.mock('./FilePicker', () => ({ default: () => null }))
vi.mock('./DataSourcePicker', () => ({ default: () => null }))
vi.mock('./SkillPicker', () => ({ default: () => null }))
vi.mock('./MultiSelect', () => ({ default: () => null }))

const EMPTY_OPTIONS: AgentOptions = {
  llm_profiles: [],
  structured_outputs: [],
  skills: [],
  connectors: [],
  tools: [],
  agents: [],
}

function capsWith(modalities: ('text' | 'image')[]): AgentCapabilities {
  return {
    provider: 'openai',
    model_id: 'm',
    max_output_tokens: 4096,
    max_output_source: 'fallback',
    temperature: { supported: true, minimum: 0, maximum: 2 },
    reasoning: { supported: false, levels: [], default: null },
    advanced: { top_p: false, seed: false, stop: false },
    native_web_search: false,
    structured_output: false,
    tool_calling: true,
    input_modalities: modalities,
  } as AgentCapabilities
}

function makeAgent(files: AgentFiles | null): Agent {
  return {
    id: 'a1',
    workspace_id: 'w',
    name: 'Helper',
    description: null,
    llm_profile_id: 'p1',
    system_prompt: 'Be brief.',
    source_prompt_id: null,
    params: { streaming: false },
    structured_output_id: null,
    web_search: null,
    files,
    skill_ids: [],
    tool_ids: [],
    folders: [],
    documents: [],
    data_sources: [],
    connector_ids: [],
    subagent_ids: [],
    resolved: { skills: [], tools: [] },
    capabilities: null,
    status: 'ready',
    issues: [],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  } as Agent
}

function show(agent: Agent, options: AgentOptions = EMPTY_OPTIONS, onSaved = vi.fn()) {
  render(
    <AgentConfigDialog
      workspaceId="w"
      options={options}
      agent={agent}
      initialName=""
      initialDescription=""
      onClose={vi.fn()}
      onSaved={onSaved}
      onDeleted={vi.fn()}
    />,
  )
  return onSaved
}

const checked = (name: string) =>
  screen.getByRole('switch', { name }).getAttribute('aria-checked') === 'true'

const saveButton = async () => {
  const button = (await screen.findByRole('button', { name: 'Save changes' })) as HTMLButtonElement
  await waitFor(() => expect(button.disabled).toBe(false))
  return button
}

beforeEach(() => {
  clearToasts()
  vi.mocked(updateAgent).mockReset()
})
afterEach(cleanup)

describe('AgentConfigDialog file switches', () => {
  it('loads the stored switches', () => {
    show(makeAgent({ media_upload: ['image'], document_upload: true, document_output: false }))
    expect(checked('Image upload')).toBe(true)
    expect(checked('Document upload')).toBe(true)
    expect(checked('Document output')).toBe(false)
  })

  it('sends files in the update payload and toasts', async () => {
    const agent = makeAgent({ media_upload: ['image'], document_upload: true, document_output: false })
    const saved = makeAgent({ media_upload: ['image'], document_upload: true, document_output: true })
    vi.mocked(updateAgent).mockResolvedValue(saved)
    const onSaved = show(agent)
    fireEvent.click(screen.getByRole('switch', { name: 'Document output' }))
    fireEvent.click(await saveButton())
    await waitFor(() => expect(updateAgent).toHaveBeenCalled())
    const payload = vi.mocked(updateAgent).mock.calls[0][2]
    expect(payload.files).toEqual({
      media_upload: ['image'],
      document_upload: true,
      document_output: true,
    })
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(saved))
    expect(getToasts().some((t) => t.kind === 'success')).toBe(true)
  })

  it('sends null when everything is off', async () => {
    vi.mocked(updateAgent).mockResolvedValue(makeAgent(null))
    show(makeAgent(null))
    fireEvent.click(await saveButton())
    await waitFor(() => expect(updateAgent).toHaveBeenCalled())
    expect(vi.mocked(updateAgent).mock.calls[0][2].files).toBeNull()
  })

  it.each([
    ['a text-only model', ['text'] as ('text' | 'image')[]],
    ['an image model', ['text', 'image'] as ('text' | 'image')[]],
  ])('keeps Image on with no note for %s', (_name, modalities) => {
    const options: AgentOptions = {
      ...EMPTY_OPTIONS,
      llm_profiles: [
        { id: 'p1', name: 'Model', capabilities: capsWith(modalities) },
      ],
    }
    show(
      makeAgent({ media_upload: ['image'], document_upload: false, document_output: false }),
      options,
    )
    const image = screen.getByRole('switch', { name: 'Image upload' }) as HTMLButtonElement
    expect(image.getAttribute('aria-checked')).toBe('true')
    expect(image.disabled).toBe(false)
    expect(document.body.textContent).not.toMatch(/cannot|not support|text-only|unsupported/i)
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('shows a server error under the switches', async () => {
    vi.mocked(updateAgent).mockRejectedValue({
      response: {
        data: { detail: [{ loc: ['body', 'files.media_upload'], msg: 'accepts only image' }] },
      },
    })
    show(makeAgent({ media_upload: ['image'], document_upload: false, document_output: false }))
    fireEvent.click(await saveButton())
    expect(await screen.findByText('accepts only image')).toBeTruthy()
    expect(getToasts().some((t) => t.kind === 'error')).toBe(true)
  })
})

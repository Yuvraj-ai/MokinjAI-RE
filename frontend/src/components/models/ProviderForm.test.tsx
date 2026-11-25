import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import ProviderForm from './ProviderForm'
import type { ProviderTestResponse } from '../../api/llmProviders'

vi.hoisted(() => {
  window.matchMedia ??= ((query: string) =>
    ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList)
})

const api = vi.hoisted(() => ({ testProvider: vi.fn(), lookupContextWindow: vi.fn() }))
vi.mock('../../api/llmProviders', () => ({ testProvider: api.testProvider }))
vi.mock('../../api/llmProfiles', () => ({ lookupContextWindow: api.lookupContextWindow }))

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

const partial: ProviderTestResponse = {
  saved: false,
  connection: { ok: true, field: null, error: null },
  models: [{ index: 0, id: null, model_id: 'gpt-4o', ok: false, error: 'nope' }],
  provider: null,
}

function fillBasics() {
  fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: 'Prod' } })
  fireEvent.change(screen.getByLabelText('Model ID'), { target: { value: 'gpt-4o' } })
  fireEvent.change(screen.getByLabelText('Display name'), { target: { value: 'GPT-4o' } })
}

describe('ProviderForm', () => {
  it('disables the inputs and the button while a test is in flight', async () => {
    api.testProvider.mockReturnValue(new Promise(() => {}))
    render(<ProviderForm workspaceId="w" provider={null} onClose={() => {}} onSaved={() => {}} />)
    fillBasics()
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /Test connection/ }))
    })
    expect(screen.getByLabelText(/^Name/).matches(':disabled')).toBe(true)
    expect(screen.getByLabelText('Model ID').matches(':disabled')).toBe(true)
    expect((screen.getByRole('button', { name: /Testing/ }) as HTMLButtonElement).disabled).toBe(true)
  })

  it('ignores a late context-window lookup once results are shown and keeps Save anyway', async () => {
    let resolveLookup!: (v: unknown) => void
    api.lookupContextWindow.mockReturnValue(new Promise((r) => (resolveLookup = r)))
    api.testProvider.mockResolvedValue(partial)
    render(<ProviderForm workspaceId="w" provider={null} onClose={() => {}} onSaved={() => {}} />)
    fillBasics()
    fireEvent.blur(screen.getByLabelText('Model ID'))
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /Test connection/ }))
    })
    expect(screen.getByRole('button', { name: /Save anyway/ })).toBeTruthy()
    await act(async () => {
      resolveLookup({ known: true, max_input_tokens: 128000 })
    })
    expect(screen.getByRole('button', { name: /Save anyway/ })).toBeTruthy()
    expect((screen.getByLabelText('Context window') as HTMLInputElement).value).toBe('')
  })

  it('fills the context window from a lookup before any test', async () => {
    api.lookupContextWindow.mockResolvedValue({ known: true, max_input_tokens: 128000 })
    render(<ProviderForm workspaceId="w" provider={null} onClose={() => {}} onSaved={() => {}} />)
    fillBasics()
    await act(async () => {
      fireEvent.blur(screen.getByLabelText('Model ID'))
    })
    expect((screen.getByLabelText('Context window') as HTMLInputElement).value).toBe('128000')
  })
})

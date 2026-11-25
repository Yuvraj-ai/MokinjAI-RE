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
  it('focuses the Name field on open and returns focus to the opener on close', () => {
    const opener = document.createElement('button')
    document.body.appendChild(opener)
    opener.focus()
    const { unmount } = render(<ProviderForm workspaceId="w" provider={null} onClose={() => {}} onSaved={() => {}} />)
    expect(document.activeElement).toBe(screen.getByLabelText(/^Name/))
    unmount()
    expect(document.activeElement).toBe(opener)
    opener.remove()
  })

  it('closes on Escape when idle', () => {
    const onClose = vi.fn()
    render(<ProviderForm workspaceId="w" provider={null} onClose={onClose} onSaved={() => {}} />)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledOnce()
  })

  it('ignores Escape while a test is running', async () => {
    api.testProvider.mockReturnValue(new Promise(() => {}))
    const onClose = vi.fn()
    render(<ProviderForm workspaceId="w" provider={null} onClose={onClose} onSaved={() => {}} />)
    fillBasics()
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /Test connection/ }))
    })
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).not.toHaveBeenCalled()
  })

  it('announces how many models are available in a polite live region', async () => {
    api.testProvider.mockResolvedValue(partial)
    render(<ProviderForm workspaceId="w" provider={null} onClose={() => {}} onSaved={() => {}} />)
    fillBasics()
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /Test connection/ }))
    })
    const live = screen.getByText('0 of 1 models available')
    expect(live.getAttribute('aria-live')).toBe('polite')
  })

  it('shows an unreadable stored key error in the banner', async () => {
    api.testProvider.mockRejectedValue({
      isAxiosError: true,
      response: { status: 400, data: { detail: 'The stored API key cannot be read; enter the key again' } },
    })
    render(<ProviderForm workspaceId="w" provider={null} onClose={() => {}} onSaved={() => {}} />)
    fillBasics()
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /Test connection/ }))
    })
    expect(screen.getByRole('alert').textContent).toContain('The stored API key cannot be read')
  })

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

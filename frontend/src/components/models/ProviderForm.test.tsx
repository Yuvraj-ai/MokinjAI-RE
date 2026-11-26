import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import ProviderForm from './ProviderForm'
import type { Provider, ProviderTestResponse } from '../../api/llmProviders'

vi.hoisted(() => {
  window.matchMedia ??= ((query: string) =>
    ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList)
})

const api = vi.hoisted(() => ({ testProvider: vi.fn(), syncProvider: vi.fn(), lookupContextWindow: vi.fn() }))
vi.mock('../../api/llmProviders', () => ({ testProvider: api.testProvider, syncProvider: api.syncProvider }))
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
  fireEvent.change(screen.getByLabelText('Provider'), { target: { value: 'custom' } })
  fireEvent.change(screen.getByLabelText(/^Base URL/), { target: { value: 'https://x.test/v1' } })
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

  const hostedProvider: Provider = {
    id: 'p1',
    workspace_id: 'w',
    name: 'OA',
    provider: 'openai',
    base_url: null,
    has_api_key: true,
    status: 'verified',
    last_error: null,
    created_at: '',
    updated_at: '',
    models: [
      {
        id: 'm1',
        model_id: 'gpt-x',
        name: 'GPT X',
        provider: 'openai',
        context_window: 120000,
        compaction_at_tokens: 96000,
        max_output_tokens: null,
        input_price_per_million: 1,
        output_price_per_million: 2,
        cache_price_per_million: 0,
        status: 'verified',
        last_error: null,
        usable: true,
        sources: { limits: 'openrouter' },
        default_window: false,
      },
    ],
  }

  it('hosted new connection has no model rows and shows the helper text', () => {
    render(<ProviderForm workspaceId="w" provider={null} onClose={() => {}} onSaved={() => {}} />)
    expect(screen.queryByLabelText('Model ID')).toBeNull()
    expect(screen.queryByRole('button', { name: /Add model/ })).toBeNull()
    expect(screen.getByText('Models are added from your key when you test the connection.')).toBeTruthy()
  })

  it('hosted new connection omits models when testing', async () => {
    api.testProvider.mockResolvedValue({ ...partial, saved: true, models: [], provider: hostedProvider, defaulted: [] })
    render(<ProviderForm workspaceId="w" provider={null} onClose={() => {}} onSaved={() => {}} />)
    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: 'Prod' } })
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /Test connection/ }))
    })
    expect('models' in api.testProvider.mock.calls[0][2]).toBe(false)
  })

  it('Sync models calls the API and replaces the rows', async () => {
    api.syncProvider.mockResolvedValue({
      ...hostedProvider,
      models: [{ ...hostedProvider.models[0], id: 'm2', model_id: 'gpt-y', name: 'GPT Y' }],
      added: 1,
      retired: 0,
    })
    render(<ProviderForm workspaceId="w" provider={hostedProvider} onClose={() => {}} onSaved={() => {}} />)
    expect(screen.getByLabelText('Expand GPT X')).toBeTruthy()
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Sync models' }))
    })
    expect(api.syncProvider).toHaveBeenCalledWith('w', 'p1')
    expect(screen.queryByLabelText('Expand GPT X')).toBeNull()
    expect(screen.getByLabelText('Expand GPT Y')).toBeTruthy()
  })

  const syncedResult = () => ({
    ...hostedProvider,
    models: [{ ...hostedProvider.models[0], id: 'm2', model_id: 'gpt-y', name: 'GPT Y' }],
    added: 1,
    retired: 0,
  })

  function editRow() {
    fireEvent.click(screen.getByLabelText('Expand GPT X'))
    fireEvent.change(screen.getByLabelText('Display name'), { target: { value: 'Renamed' } })
  }

  it('Sync asks for confirmation when rows have unsaved edits and cancel does nothing', async () => {
    api.syncProvider.mockResolvedValue(syncedResult())
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    render(<ProviderForm workspaceId="w" provider={hostedProvider} onClose={() => {}} onSaved={() => {}} />)
    editRow()
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Sync models' }))
    })
    expect(confirm).toHaveBeenCalledWith(
      'Syncing replaces the model list with the provider’s. Your unsaved changes to models will be lost. Sync anyway?'
    )
    expect(api.syncProvider).not.toHaveBeenCalled()
    expect((screen.getByLabelText('Display name') as HTMLInputElement).value).toBe('Renamed')
    confirm.mockRestore()
  })

  it('Sync does not ask when rows are untouched', async () => {
    api.syncProvider.mockResolvedValue(syncedResult())
    const confirm = vi.spyOn(window, 'confirm')
    render(<ProviderForm workspaceId="w" provider={hostedProvider} onClose={() => {}} onSaved={() => {}} />)
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Sync models' }))
    })
    expect(confirm).not.toHaveBeenCalled()
    expect(api.syncProvider).toHaveBeenCalled()
    confirm.mockRestore()
  })

  it('confirmed Sync replaces rows, refreshes the page list and clears test chips', async () => {
    api.syncProvider.mockResolvedValue(syncedResult())
    api.testProvider.mockResolvedValue({
      ...partial,
      models: [{ index: 0, id: 'm1', model_id: 'gpt-x', ok: false, error: 'boom-error' }],
    })
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
    const onSynced = vi.fn()
    render(
      <ProviderForm workspaceId="w" provider={hostedProvider} onClose={() => {}} onSaved={() => {}} onSynced={onSynced} />
    )
    editRow()
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /Test connection/ }))
    })
    expect(screen.getByText('1 of 1 models available'.replace('1 of 1', '0 of 1'))).toBeTruthy()
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Sync models' }))
    })
    expect(api.syncProvider).toHaveBeenCalledOnce()
    expect(onSynced).toHaveBeenCalledOnce()
    expect(screen.getByLabelText('Expand GPT Y')).toBeTruthy()
    expect(screen.queryByText('0 of 1 models available')).toBeNull()
    confirm.mockRestore()
  })

  it('keeps the header and footer fixed and scrolls only the body', () => {
    render(<ProviderForm workspaceId="w" provider={null} onClose={() => {}} onSaved={() => {}} />)
    const dialog = screen.getByRole('dialog')
    expect(dialog.className).toContain('flex-col')
    expect(dialog.className).toContain('max-h-[90vh]')
    const body = screen.getByTestId('provider-form-body')
    expect(body.className).toContain('min-h-0')
    expect(body.className).toContain('flex-1')
    expect(body.className).toContain('overflow-y-auto')
  })

  it('hosted edit omits models when no row changed', async () => {
    api.testProvider.mockResolvedValue({ ...partial, saved: true, models: [], provider: hostedProvider, defaulted: [] })
    render(<ProviderForm workspaceId="w" provider={hostedProvider} onClose={() => {}} onSaved={() => {}} />)
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /Test connection/ }))
    })
    expect('models' in api.testProvider.mock.calls[0][2]).toBe(false)
  })
})

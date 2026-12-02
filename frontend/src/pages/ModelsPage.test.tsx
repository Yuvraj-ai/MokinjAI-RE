import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import ModelsPage from './ModelsPage'
import type { Provider, ProviderModel } from '../api/llmProviders'

vi.hoisted(() => {
  window.matchMedia ??= ((query: string) =>
    ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList)
})

const api = vi.hoisted(() => ({ listWorkspaces: vi.fn(), listProviders: vi.fn(), deleteProvider: vi.fn() }))
vi.mock('../api/workspaces', () => ({ listWorkspaces: api.listWorkspaces }))
vi.mock('../api/llmProviders', () => ({ listProviders: api.listProviders, deleteProvider: api.deleteProvider }))

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

function model(i: number): ProviderModel {
  return {
    id: `m${i}`,
    model_id: `model-${i}`,
    name: `Model ${i}`,
    provider: 'openai',
    context_window: 1000,
    compaction_at_tokens: 800,
    max_output_tokens: null,
    input_price_per_million: 0,
    output_price_per_million: 0,
    cache_price_per_million: 0,
    status: 'verified',
    last_error: null,
    usable: true,
    sources: {},
    default_window: false,
    input_modalities: ['text'],
    inputs_unconfirmed: false,
    reasoning_levels: null,
  }
}

function provider(count: number): Provider {
  return {
    id: 'p1',
    workspace_id: 'w',
    name: 'Main',
    provider: 'openai',
    base_url: null,
    has_api_key: true,
    status: 'verified',
    last_error: null,
    created_at: '',
    updated_at: '',
    models: Array.from({ length: count }, (_, i) => model(i + 1)),
  }
}

async function renderPage(count: number) {
  api.listWorkspaces.mockResolvedValue([{ id: 'w' }])
  api.listProviders.mockResolvedValue([provider(count)])
  render(<ModelsPage />)
  await waitFor(() => expect(screen.getByText('Main')).toBeTruthy())
}

describe('ModelsPage connection card', () => {
  it('shows at most 8 model chips and a "+N more" chip', async () => {
    await renderPage(12)
    expect(screen.getByText('Model 8')).toBeTruthy()
    expect(screen.queryByText('Model 9')).toBeNull()
    expect(screen.getByText('+4 more')).toBeTruthy()
  })

  it('shows every chip and no "+N more" for 8 models', async () => {
    await renderPage(8)
    expect(screen.getByText('Model 8')).toBeTruthy()
    expect(screen.queryByText(/more$/)).toBeNull()
  })
})

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { clearToasts, getToasts } from '../lib/toast'

// jsdom has no matchMedia; the theme store reads it on import, so stub it first.
vi.hoisted(() => {
  window.matchMedia ??= ((query: string) =>
    ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList)
})

const row = {
  id: 'k1',
  workspace_id: 'w1',
  name: 'Chatbot Key',
  prefix: 'mk_abc',
  description: null,
  status: 'active',
  credit_limit_usd: null,
  credit_reset_period: null,
  spend_window_started_at: null,
  created_at: '2026-01-01T00:00:00Z',
  created_by: 'u1',
  expires_at: null,
  last_used_at: null,
  agent_access: { mode: 'all', agent_ids: [] },
}

const api = vi.hoisted(() => ({ updateApiKey: vi.fn() }))

vi.mock('../api/workspaces', () => ({ listWorkspaces: async () => [{ id: 'w1' }] }))
vi.mock('../api/agents', () => ({ listAgents: async () => [{ id: 'a1', name: 'Helper', description: null, llm_profile_id: null, status: 'ready', updated_at: '2026-01-01T00:00:00Z' }] }))
vi.mock('../api/apiKeys', () => ({
  getApiKey: async () => row,
  getApiKeyUsage: async () => null,
  getApiKeyLogs: async () => [],
  updateApiKey: api.updateApiKey,
  disableApiKey: vi.fn(),
  enableApiKey: vi.fn(),
  revokeApiKey: vi.fn(),
  rotateApiKey: vi.fn(),
}))

import ApiKeysDetailPage from './ApiKeysDetailPage'

function renderPage() {
  render(
    <MemoryRouter initialEntries={['/keys/k1']}>
      <Routes>
        <Route path="/keys/:keyId" element={<ApiKeysDetailPage />} />
      </Routes>
    </MemoryRouter>
  )
}

beforeEach(() => {
  clearToasts()
  api.updateApiKey.mockReset()
})
afterEach(cleanup)

async function changeAccess() {
  const radios = await screen.findAllByRole('radio')
  fireEvent.click(radios[1])
  fireEvent.click(await screen.findByRole('checkbox'))
  fireEvent.click(await screen.findByRole('button', { name: 'Save access' }))
}

describe('API key access save', () => {
  it('confirms with a success toast', async () => {
    api.updateApiKey.mockResolvedValue({ ...row, agent_access: { mode: 'selected', agent_ids: [] } })
    renderPage()
    await changeAccess()
    await waitFor(() => expect(getToasts().some((t) => t.kind === 'success' && t.title === 'Agent access saved')).toBe(true))
  })

  it('reports a failed save with an error toast', async () => {
    api.updateApiKey.mockRejectedValue(new Error('boom'))
    renderPage()
    await changeAccess()
    await waitFor(() => expect(getToasts().some((t) => t.kind === 'error')).toBe(true))
  })
})

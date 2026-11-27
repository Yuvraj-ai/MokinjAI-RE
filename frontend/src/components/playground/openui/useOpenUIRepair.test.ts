import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { OpenUIRepair, PlaygroundMessage } from '../../../api/playground'
import { useOpenUIRepair } from './useOpenUIRepair'

const repairOpenUI = vi.fn()
vi.mock('../../../api/playground', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api/playground')>()),
  repairOpenUI: (...args: unknown[]) => repairOpenUI(...args),
}))

function message(repair: OpenUIRepair | null = null): PlaygroundMessage {
  return {
    id: 'm1',
    session_id: 's1',
    role: 'assistant',
    content: 'root = Card([])',
    reasoning: null,
    activity: null,
    structured: null,
    status: 'completed',
    usage: null,
    cost_usd: null,
    execution_id: null,
    output_format: 'openui',
    openui_repair: repair,
    created_at: '2026-01-01T00:00:00Z',
  }
}

const returned: OpenUIRepair = { attempts: 1, status: 'returned', statements: 't2 = X()', error: null, execution_id: 'e1' }

function conflict(detail: string) {
  return { response: { status: 409, data: { detail } } }
}

describe('useOpenUIRepair', () => {
  beforeEach(() => {
    repairOpenUI.mockReset()
  })

  it('makes one API call when request is called twice quickly', async () => {
    let resolve: (value: OpenUIRepair) => void = () => {}
    repairOpenUI.mockReturnValue(new Promise<OpenUIRepair>((r) => (resolve = r)))
    const { result } = renderHook(() =>
      useOpenUIRepair({ workspaceId: 'w1', message: message(), auto: false, enabled: true })
    )
    act(() => {
      result.current.request(['a'])
      result.current.request(['a'])
    })
    expect(repairOpenUI).toHaveBeenCalledTimes(1)
    expect(repairOpenUI).toHaveBeenCalledWith('w1', 'm1', ['a'])
    expect(result.current.state).toBe('running')
    await act(async () => resolve(returned))
    expect(result.current.statements).toBe('t2 = X()')
    expect(result.current.state).toBe('idle')
  })

  it('treats 409 repair_in_progress as running', async () => {
    repairOpenUI.mockImplementation(async () => {
      throw conflict('repair_in_progress')
    })
    const { result } = renderHook(() =>
      useOpenUIRepair({ workspaceId: 'w1', message: message(), auto: false, enabled: true })
    )
    await act(async () => result.current.request(['a']))
    await waitFor(() => expect(repairOpenUI).toHaveBeenCalled())
    await waitFor(() => expect(result.current.state).toBe('running'))
  })

  it('treats 409 repair_attempts_exhausted as exhausted', async () => {
    repairOpenUI.mockImplementation(async () => {
      throw conflict('repair_attempts_exhausted')
    })
    const { result } = renderHook(() =>
      useOpenUIRepair({ workspaceId: 'w1', message: message(), auto: false, enabled: true })
    )
    await act(async () => result.current.request(['a']))
    await waitFor(() => expect(result.current.state).toBe('exhausted'))
  })

  it('starts exhausted when three attempts are stored', () => {
    const { result } = renderHook(() =>
      useOpenUIRepair({
        workspaceId: 'w1',
        message: message({ ...returned, attempts: 3 }),
        auto: false,
        enabled: true,
      })
    )
    expect(result.current.state).toBe('exhausted')
    act(() => result.current.request(['a']))
    expect(repairOpenUI).not.toHaveBeenCalled()
  })

  it('makes no request when disabled', () => {
    const { result } = renderHook(() =>
      useOpenUIRepair({ workspaceId: 'w1', message: message(), auto: true, enabled: false })
    )
    act(() => result.current.request(['a']))
    expect(repairOpenUI).not.toHaveBeenCalled()
  })

  it('reports failed when the model call failed', async () => {
    repairOpenUI.mockResolvedValue({ ...returned, status: 'failed', statements: null, error: 'boom' })
    const { result } = renderHook(() =>
      useOpenUIRepair({ workspaceId: 'w1', message: message(), auto: false, enabled: true })
    )
    await act(async () => result.current.request(['a']))
    await waitFor(() => expect(result.current.state).toBe('failed'))
  })
})

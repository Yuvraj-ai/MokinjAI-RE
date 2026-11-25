import { describe, expect, it, vi } from 'vitest'
import { act, renderHook } from '@testing-library/react'
import { useProviderTest } from './useProviderTest'
import type { ProviderTestResponse } from '../../api/llmProviders'

const conn = { ok: true, field: null, error: null }
function res(over: Partial<ProviderTestResponse>): ProviderTestResponse {
  return { saved: false, connection: conn, models: [], provider: null, ...over }
}
const m = (index: number, ok: boolean) => ({
  index,
  id: null,
  model_id: `m${index}`,
  ok,
  error: ok ? null : 'nope',
})

describe('useProviderTest', () => {
  it('starts idle with the Test connection label', () => {
    const { result } = renderHook(() => useProviderTest(vi.fn()))
    expect(result.current.phase).toBe('idle')
    expect(result.current.label).toBe('Test connection')
  })

  it('shows Testing… while the request is in flight, then saved when all pass', async () => {
    let resolve!: (r: ProviderTestResponse) => void
    const execute = vi.fn(() => new Promise<ProviderTestResponse>((r) => (resolve = r)))
    const { result } = renderHook(() => useProviderTest(execute))
    let pending!: Promise<unknown>
    act(() => {
      pending = result.current.run()
    })
    expect(result.current.label).toBe('Testing…')
    await act(async () => {
      resolve(res({ saved: true, models: [m(0, true)] }))
      await pending
    })
    expect(result.current.phase).toBe('saved')
  })

  it('becomes Save anyway when some models fail', async () => {
    const execute = vi.fn().mockResolvedValue(res({ models: [m(0, true), m(1, false)] }))
    const { result } = renderHook(() => useProviderTest(execute))
    await act(async () => {
      await result.current.run()
    })
    expect(result.current.phase).toBe('needsSaveAnyway')
    expect(result.current.label).toBe('Save anyway')
    expect(result.current.allFailed).toBe(false)
    expect(result.current.failedCount).toBe(1)
    expect(result.current.rowResults[1]).toEqual({ ok: false, error: 'nope' })
  })

  it('sets allFailed when every model fails', async () => {
    const execute = vi.fn().mockResolvedValue(res({ models: [m(0, false), m(1, false)] }))
    const { result } = renderHook(() => useProviderTest(execute))
    await act(async () => {
      await result.current.run()
    })
    expect(result.current.allFailed).toBe(true)
  })

  it('reports a failed connection field and keeps the Test connection label', async () => {
    const execute = vi
      .fn()
      .mockResolvedValue(res({ connection: { ok: false, field: 'api_key', error: 'bad key' } }))
    const { result } = renderHook(() => useProviderTest(execute))
    await act(async () => {
      await result.current.run()
    })
    expect(result.current.phase).toBe('connectionFailed')
    expect(result.current.label).toBe('Test connection')
    expect(result.current.connectionField).toBe('api_key')
    expect(result.current.connectionError).toBe('bad key')
  })

  it('reset returns to idle and clears results', async () => {
    const execute = vi.fn().mockResolvedValue(res({ models: [m(0, false)] }))
    const { result } = renderHook(() => useProviderTest(execute))
    await act(async () => {
      await result.current.run()
    })
    act(() => result.current.reset())
    expect(result.current.phase).toBe('idle')
    expect(result.current.rowResults).toEqual({})
    expect(result.current.label).toBe('Test connection')
  })

  it('save anyway passes the flag and ends saved', async () => {
    const execute = vi
      .fn()
      .mockResolvedValueOnce(res({ models: [m(0, false)] }))
      .mockResolvedValueOnce(res({ saved: true, models: [m(0, false)] }))
    const { result } = renderHook(() => useProviderTest(execute))
    await act(async () => {
      await result.current.run()
    })
    await act(async () => {
      await result.current.run(true)
    })
    expect(execute).toHaveBeenLastCalledWith(true)
    expect(result.current.phase).toBe('saved')
  })

  it('keeps the previous phase and exposes the message on a 409', async () => {
    const execute = vi
      .fn()
      .mockResolvedValueOnce(res({ models: [m(0, false)] }))
      .mockRejectedValueOnce({ response: { data: { detail: 'Model in use' } } })
    const { result } = renderHook(() => useProviderTest(execute))
    await act(async () => {
      await result.current.run()
    })
    await act(async () => {
      await result.current.run(true)
    })
    expect(result.current.phase).toBe('needsSaveAnyway')
    expect(result.current.requestError).toBe('Model in use')
  })
  it('still treats a response with saved=true as saved after a reset mid-flight', async () => {
    let resolve!: (r: ProviderTestResponse) => void
    const execute = vi.fn(() => new Promise<ProviderTestResponse>((r) => (resolve = r)))
    const { result } = renderHook(() => useProviderTest(execute))
    let pending!: Promise<ProviderTestResponse | null>
    act(() => {
      pending = result.current.run()
    })
    act(() => result.current.reset())
    let out: ProviderTestResponse | null = null
    await act(async () => {
      resolve(res({ saved: true, models: [m(0, true)] }))
      out = await pending
    })
    expect(out).not.toBeNull()
    expect(result.current.phase).toBe('saved')
  })

  it('drops a saved=false response that arrives after a reset', async () => {
    let resolve!: (r: ProviderTestResponse) => void
    const execute = vi.fn(() => new Promise<ProviderTestResponse>((r) => (resolve = r)))
    const { result } = renderHook(() => useProviderTest(execute))
    let pending!: Promise<ProviderTestResponse | null>
    act(() => {
      pending = result.current.run()
    })
    act(() => result.current.reset())
    await act(async () => {
      resolve(res({ models: [m(0, false)] }))
      await pending
    })
    expect(result.current.phase).toBe('idle')
  })

  it('marks every row untested when the connection failed', async () => {
    const execute = vi.fn().mockResolvedValue(
      res({
        connection: { ok: false, field: 'api_key', error: 'bad key' },
        models: [{ ...m(0, false), error: 'Not tested because the connection failed' }],
      })
    )
    const { result } = renderHook(() => useProviderTest(execute))
    await act(async () => {
      await result.current.run()
    })
    expect(result.current.rowResults[0].untested).toBe(true)
  })
})

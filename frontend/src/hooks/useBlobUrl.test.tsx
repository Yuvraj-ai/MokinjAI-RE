import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { FetchedBlob } from '../api/chatFiles'
import { installBlobUrlSpies } from '../test-utils/blobUrls'
import { useBlobUrl } from './useBlobUrl'

let spies: ReturnType<typeof installBlobUrlSpies>
beforeEach(() => {
  spies = installBlobUrlSpies()
})
afterEach(() => {
  spies.restore()
  vi.unstubAllGlobals()
})

function deferred() {
  let resolve!: (value: FetchedBlob) => void
  let reject!: (error: unknown) => void
  const promise = new Promise<FetchedBlob>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

const png = (): FetchedBlob => ({ blob: new Blob(['x']), contentType: 'image/png' })

describe('useBlobUrl', () => {
  it('test_creates_url_from_typed_blob', async () => {
    const { result } = renderHook(() => useBlobUrl(async () => png(), ['a']))
    await waitFor(() => expect(result.current.state).toBe('ready'))
    expect(result.current.url).toBe('blob:1')
    expect(result.current.contentType).toBe('image/png')
    const made = spies.create.mock.calls[0][0] as Blob
    expect(made.type).toBe('image/png')
  })

  it('test_revokes_on_unmount', async () => {
    const { result, unmount } = renderHook(() => useBlobUrl(async () => png(), ['a']))
    await waitFor(() => expect(result.current.url).toBe('blob:1'))
    unmount()
    expect(spies.revoke).toHaveBeenCalledTimes(1)
    expect(spies.revoke).toHaveBeenCalledWith('blob:1')
  })

  it('test_revokes_old_url_when_deps_change', async () => {
    const { result, rerender } = renderHook(({ id }) => useBlobUrl(async () => png(), [id]), {
      initialProps: { id: 'a' },
    })
    await waitFor(() => expect(result.current.url).toBe('blob:1'))
    rerender({ id: 'b' })
    await waitFor(() => expect(result.current.url).toBe('blob:2'))
    expect(spies.revoke).toHaveBeenCalledWith('blob:1')
    expect(spies.revoke.mock.invocationCallOrder[0]).toBeLessThan(
      spies.create.mock.invocationCallOrder[1]
    )
  })

  it('test_abort_creates_no_url', async () => {
    const pending = deferred()
    let signal: AbortSignal | undefined
    const { unmount } = renderHook(() =>
      useBlobUrl((s) => {
        signal = s
        return pending.promise
      }, ['a'])
    )
    unmount()
    expect(signal?.aborted).toBe(true)
    await act(async () => {
      pending.resolve(png())
      await pending.promise
    })
    expect(spies.create).not.toHaveBeenCalled()
  })

  it('test_error_sets_state_and_error', async () => {
    const failure = new Error('boom')
    const { result } = renderHook(() =>
      useBlobUrl(() => Promise.reject(failure), ['a'])
    )
    await waitFor(() => expect(result.current.state).toBe('error'))
    expect(result.current.error).toBe(failure)
    expect(result.current.url).toBeNull()
  })

  it('test_lazy_waits_for_the_observer', async () => {
    let fire: (entries: Array<{ isIntersecting: boolean }>) => void = () => undefined
    class FakeObserver {
      constructor(callback: (entries: Array<{ isIntersecting: boolean }>) => void) {
        fire = callback
      }
      observe() {}
      disconnect() {}
    }
    vi.stubGlobal('IntersectionObserver', FakeObserver)
    const load = vi.fn(async () => png())
    const { result } = renderHook(() => useBlobUrl(load, ['a'], { lazy: true }))
    act(() => result.current.ref(document.createElement('div')))
    expect(load).not.toHaveBeenCalled()
    expect(result.current.state).toBe('idle')
    act(() => fire([{ isIntersecting: true }]))
    await waitFor(() => expect(result.current.state).toBe('ready'))
    expect(load).toHaveBeenCalledTimes(1)
  })

  it('test_lazy_without_observer_loads_at_once', async () => {
    vi.stubGlobal('IntersectionObserver', undefined)
    const load = vi.fn(async () => png())
    const { result } = renderHook(() => useBlobUrl(load, ['a'], { lazy: true }))
    await waitFor(() => expect(result.current.state).toBe('ready'))
    expect(load).toHaveBeenCalledTimes(1)
  })
})

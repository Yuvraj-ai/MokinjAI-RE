import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { toast, getToasts, pauseTimers, resumeTimers, clearToasts } from './toast'

beforeEach(() => {
  vi.useFakeTimers()
  clearToasts()
})

afterEach(() => {
  resumeTimers()
  clearToasts()
  vi.useRealTimers()
})

describe('toast store', () => {
  it('returns an id and lists the toast', () => {
    const id = toast.success('Saved')
    expect(typeof id).toBe('number')
    expect(getToasts()[0]).toMatchObject({ id, kind: 'success', title: 'Saved' })
  })

  it('keeps the body when given', () => {
    toast.info('Heads up', 'More detail')
    expect(getToasts()[0].body).toBe('More detail')
  })

  it('lists the newest first', () => {
    toast.success('first')
    toast.error('second')
    expect(getToasts().map((t) => t.title)).toEqual(['second', 'first'])
  })

  it('dismiss removes a toast', () => {
    const a = toast.success('a')
    toast.success('b')
    toast.dismiss(a)
    expect(getToasts().map((t) => t.title)).toEqual(['b'])
  })

  it('auto-dismisses by kind', () => {
    toast.success('s')
    toast.info('i')
    toast.warning('w')
    toast.error('e')
    vi.advanceTimersByTime(4999)
    expect(getToasts()).toHaveLength(4)
    vi.advanceTimersByTime(1)
    expect(getToasts().map((t) => t.kind)).toEqual(['error', 'warning'])
    vi.advanceTimersByTime(3000)
    expect(getToasts().map((t) => t.kind)).toEqual(['error'])
    vi.advanceTimersByTime(1999)
    expect(getToasts()).toHaveLength(1)
    vi.advanceTimersByTime(1)
    expect(getToasts()).toHaveLength(0)
  })

  it('pauses timers and resumes with the remaining time', () => {
    toast.success('s')
    toast.error('e')
    vi.advanceTimersByTime(2000)
    pauseTimers()
    vi.advanceTimersByTime(20000)
    expect(getToasts()).toHaveLength(2)
    resumeTimers()
    vi.advanceTimersByTime(2999)
    expect(getToasts()).toHaveLength(2)
    vi.advanceTimersByTime(1)
    expect(getToasts().map((t) => t.kind)).toEqual(['error'])
    vi.advanceTimersByTime(8000)
    expect(getToasts()).toHaveLength(0)
  })

  it('starts a toast pushed while paused only after resume', () => {
    pauseTimers()
    toast.success('s')
    vi.advanceTimersByTime(20000)
    expect(getToasts()).toHaveLength(1)
    resumeTimers()
    vi.advanceTimersByTime(5000)
    expect(getToasts()).toHaveLength(0)
  })

  it('keeps the newest 20 of 25', () => {
    for (let i = 0; i < 25; i++) toast.success(`t${i}`)
    const list = getToasts()
    expect(list).toHaveLength(20)
    expect(list[0].title).toBe('t24')
    expect(list[19].title).toBe('t5')
  })
})

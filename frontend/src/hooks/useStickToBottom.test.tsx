import { useEffect } from 'react'
import { cleanup, fireEvent, render } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { STICK_THRESHOLD_PX, isNearBottom, useStickToBottom } from './useStickToBottom'

afterEach(cleanup)

describe('isNearBottom', () => {
  it('is true at the bottom and within the threshold', () => {
    expect(isNearBottom({ scrollHeight: 1000, scrollTop: 600, clientHeight: 400 })).toBe(true)
    expect(
      isNearBottom({ scrollHeight: 1000, scrollTop: 600 - STICK_THRESHOLD_PX, clientHeight: 400 })
    ).toBe(true)
  })

  it('is false once the user is further up than the threshold', () => {
    expect(
      isNearBottom({ scrollHeight: 1000, scrollTop: 600 - STICK_THRESHOLD_PX - 1, clientHeight: 400 })
    ).toBe(false)
    expect(isNearBottom({ scrollHeight: 1000, scrollTop: 0, clientHeight: 400 })).toBe(false)
  })

  it('is true when the content does not overflow', () => {
    expect(isNearBottom({ scrollHeight: 300, scrollTop: 0, clientHeight: 400 })).toBe(true)
  })
})

type Stick = ReturnType<typeof useStickToBottom<HTMLDivElement>>
const api: { current: Stick | null } = { current: null }

/** A scroll box whose metrics and scrollTop writes the test controls. */
function Harness() {
  const { ref, onScroll, follow, resume } = useStickToBottom<HTMLDivElement>()
  useEffect(() => {
    api.current = { ref, onScroll, follow, resume }
  })
  return <div data-testid="box" ref={ref} onScroll={onScroll} />
}

function setup() {
  api.current = null
  const view = render(<Harness />)
  const box = view.getByTestId('box')
  const metrics = { scrollHeight: 1000, clientHeight: 400, scrollTop: 600 }
  const writes: number[] = []
  Object.defineProperty(box, 'scrollHeight', { get: () => metrics.scrollHeight })
  Object.defineProperty(box, 'clientHeight', { get: () => metrics.clientHeight })
  Object.defineProperty(box, 'scrollTop', {
    get: () => metrics.scrollTop,
    set: (value: number) => {
      writes.push(value)
      metrics.scrollTop = value
    },
  })
  const scrollTo = (top: number) => {
    metrics.scrollTop = top
    fireEvent.scroll(box)
  }
  return { api, box, metrics, writes, scrollTo }
}

describe('useStickToBottom', () => {
  it('follows new content while the user is at the bottom', () => {
    const { api, metrics, writes } = setup()
    metrics.scrollHeight = 1200
    api.current!.follow()
    expect(writes).toEqual([1200])
  })

  it('stops following once the user scrolls up', () => {
    const { api, metrics, writes, scrollTo } = setup()
    scrollTo(100)
    metrics.scrollHeight = 1400
    api.current!.follow()
    expect(writes).toEqual([])
    expect(metrics.scrollTop).toBe(100)
  })

  it('resumes when the user returns to the bottom', () => {
    const { api, metrics, writes, scrollTo } = setup()
    scrollTo(100)
    api.current!.follow()
    expect(writes).toEqual([])
    metrics.scrollHeight = 1400
    scrollTo(1400 - 400 - 10)
    api.current!.follow()
    expect(writes).toEqual([1400])
  })

  it('does not lose the bottom when content grows between scroll events', () => {
    const { api, metrics, writes } = setup()
    metrics.scrollHeight = 5000
    api.current!.follow()
    expect(writes).toEqual([5000])
  })

  it('resume() makes it follow again after the user had scrolled away', () => {
    const { api, metrics, writes, scrollTo } = setup()
    scrollTo(0)
    api.current!.resume()
    metrics.scrollHeight = 1300
    api.current!.follow()
    expect(writes).toEqual([1300])
  })
})

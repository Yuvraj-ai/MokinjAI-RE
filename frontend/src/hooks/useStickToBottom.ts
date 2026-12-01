import { useCallback, useRef } from 'react'

/** How far from the end still counts as "at the bottom", in pixels. */
export const STICK_THRESHOLD_PX = 48

export function isNearBottom(
  el: Pick<HTMLElement, 'scrollHeight' | 'scrollTop' | 'clientHeight'>,
  threshold: number = STICK_THRESHOLD_PX
): boolean {
  return el.scrollHeight - el.scrollTop - el.clientHeight <= threshold
}

/**
 * Stick-to-bottom for a scrolling thread. The reader's position is judged only from
 * scroll events: growing content does not change scrollTop, so a reader at the bottom
 * keeps following, and one who scrolled up is left alone until they come back down.
 */
export function useStickToBottom<T extends HTMLElement>() {
  const ref = useRef<T | null>(null)
  const following = useRef(true)

  const onScroll = useCallback(() => {
    const el = ref.current
    if (el) following.current = isNearBottom(el)
  }, [])

  /** Scroll to the end if the reader is following. */
  const follow = useCallback(() => {
    const el = ref.current
    if (el && following.current) el.scrollTop = el.scrollHeight
  }, [])

  /** Follow again from now on (a message was sent, or another session opened). */
  const resume = useCallback(() => {
    following.current = true
  }, [])

  return { ref, onScroll, follow, resume }
}

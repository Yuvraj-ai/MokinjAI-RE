import { useCallback, useEffect, useState } from 'react'
import type { FetchedBlob } from '../api/chatFiles'

type BlobState = 'idle' | 'loading' | 'ready' | 'error'

interface BlobUrlResult {
  url: string | null
  contentType: string | null
  state: BlobState
  error: unknown
  /** Attach to the element that should trigger a `lazy` load; unused otherwise. */
  ref: (element: Element | null) => void
}

interface Loaded {
  url: string | null
  contentType: string | null
  state: BlobState
  error: unknown
}

const IDLE: Loaded = { url: null, contentType: null, state: 'idle', error: null }

/**
 * An object URL for bytes fetched through the authenticated client. The URL is revoked
 * when the component unmounts, when `deps` change and when the request is aborted, and
 * the request is aborted on unmount, so no URL outlives its viewer. With `lazy` the
 * request starts once the element is near the viewport.
 */
export function useBlobUrl(
  load: (signal: AbortSignal) => Promise<FetchedBlob>,
  deps: unknown[],
  options: { lazy?: boolean } = {}
): BlobUrlResult {
  const lazy = options.lazy === true
  const [element, setElement] = useState<Element | null>(null)
  const [visible, setVisible] = useState(!lazy || typeof IntersectionObserver === 'undefined')
  const [loaded, setLoaded] = useState<Loaded>(IDLE)

  const ref = useCallback((el: Element | null) => setElement(el), [])

  useEffect(() => {
    if (visible || !element || typeof IntersectionObserver === 'undefined') return
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setVisible(true)
          observer.disconnect()
        }
      },
      { rootMargin: '200px' }
    )
    observer.observe(element)
    return () => observer.disconnect()
  }, [visible, element])

  useEffect(() => {
    if (!visible) return
    const controller = new AbortController()
    let created: string | null = null
    setLoaded({ ...IDLE, state: 'loading' })
    load(controller.signal)
      .then(({ blob, contentType }) => {
        if (controller.signal.aborted) return
        created = URL.createObjectURL(new Blob([blob], { type: contentType }))
        setLoaded({ url: created, contentType, state: 'ready', error: null })
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return
        setLoaded({ ...IDLE, state: 'error', error })
      })
    return () => {
      controller.abort()
      if (created) URL.revokeObjectURL(created)
    }
    // `load` is a new closure each render; `deps` says when the content really changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visible, ...deps])

  return { ...loaded, ref }
}

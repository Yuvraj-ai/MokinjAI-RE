/* Adapted from Bencho Toast stack (MIT, bencho.dev/licence). */
import { type CSSProperties, useEffect, useRef, useState } from 'react'
import { motion } from 'framer-motion'
import { CircleCheck, CircleX, Info, TriangleAlert, X, type LucideIcon } from 'lucide-react'
import { pauseTimers, resumeTimers, toast, useToasts, type Toast, type ToastKind } from '../../lib/toast'
import './ToastStack.css'

/* ══ Toast stack ══════════════════════════════════════════
   Three toasts, always: the newest in front, the two before it
   tucked behind with a sliver of each showing above it, a step
   smaller each and a barely-there grey (the reference's tones). Point at the stack and it
   fans out into a list; move away and it gathers back up.
   (Fewer than three are queued: the stack is as tall as what is
   there. More than three: the older ones wait their turn.)

   ── ONE SPRING, THREE PLACES ────────────────────────────
   A toast's place is worked out from how far back it is and
   whether the stack is open, and Framer springs it there. Opening,
   closing, a toast leaving and the next arriving are all the same
   move — every toast heading for its new place on the same spring,
   a touch under critical so it settles with a hint of give.

   ── HOVER IS THE WHOLE FRAME ────────────────────────────
   The stack opens about its middle, so the front toast moves when
   it opens. Hovering the toasts themselves would let the list slide
   out from under the pointer and close again; the frame is the
   list's own size, so hovering it is hovering the list. Pointer
   over/out with a containment test rather than enter/leave, so the
   wall's demonstration — which dispatches its own pointer events,
   and leaves with no relatedTarget — opens and closes it too (the
   tilt card's note has the long version).

   ── A DISMISSED TOAST IS GONE ───────────────────────────
   Dismiss one and it slides away for good; the next one waiting in
   the queue rises in at the back of the stack, so the stack stays
   at three for as long as there are three to show. Nothing is
   recycled: when the queue is empty the stack simply gets shorter.
   While the stack is open (pointer or focus) the toasts' own
   auto-dismiss timers are paused, and they carry on when it closes. */

const ICON: Record<ToastKind, LucideIcon> = {
  success: CircleCheck,
  info: Info,
  error: CircleX,
  warning: TriangleAlert,
}

const W = 300
const H = 64
const SHOWN = 3
/* a touch under critical: it settles with a hint of give, no wobble */
const SPRING = { type: 'spring', stiffness: 380, damping: 34, mass: 1 } as const

export function ToastStack({
  toasts,
  onDismiss,
  peek = 14,
  gap = 10,
  corner = 14,
}: {
  toasts: Toast[]
  onDismiss: (id: number) => void
  peek?: number
  gap?: number
  corner?: number
}) {
  /* front first; ids count up so a returning toast is a new element */
  const stack = toasts.slice(0, SHOWN)
  const n = stack.length
  const [leaving, setLeaving] = useState<number | null>(null)
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement | null>(null)

  /* auto-dismiss waits while the stack is open, and never outlives it */
  useEffect(() => {
    if (open) pauseTimers()
    else resumeTimers()
  }, [open])
  useEffect(() => resumeTimers, [])

  /* the frame is the open list's size; both states sit in its middle */
  const listH = n * H + (n - 1) * gap
  const stackH = H + (n - 1) * peek
  const FH = Math.max(listH, 0)

  const place = (k: number) => {
    if (open) {
      /* the list: front at the bottom, the rest above it */
      const top = (FH - listH) / 2
      return { y: top + (n - 1 - k) * (H + gap), scale: 1 }
    }
    /* the stack: front at the bottom, each one behind a peek higher
       and a step smaller, hanging from its top edge */
    const top = (FH - stackH) / 2
    const d = Math.min(k, n - 1)
    return { y: top + (n - 1 - d) * peek, scale: 1 - d * 0.05 }
  }

  const dismiss = (id: number) => {
    if (leaving !== null) return
    setLeaving(id)
    window.setTimeout(() => {
      onDismiss(id)
      setLeaving(null)
      /* a focused dismiss button unmounts without a blur, so close once the
         removal has rendered, unless focus or the pointer is still inside */
      window.setTimeout(() => {
        const el = root.current
        if (el && !el.contains(document.activeElement) && !el.matches(':hover')) setOpen(false)
      }, 0)
    }, 220)
  }

  return (
    <div
      ref={root}
      className="tst"
      data-stroke="on"
      role="region"
      aria-label="Notifications"
      data-open={open || undefined}
      style={{ width: W, height: FH, ['--tst-r' as string]: `${corner}px` } as CSSProperties}
      onPointerOver={() => setOpen(true)}
      onPointerOut={(e) => {
        const to = e.relatedTarget as Node | null
        if (!to || !root.current?.contains(to)) setOpen(false)
      }}
      onFocus={() => setOpen(true)}
      onBlur={(e) => { if (!root.current?.contains(e.relatedTarget as Node | null)) setOpen(false) }}
    >
      {stack.map((t, k) => {
        const Icon = ICON[t.kind]
        const out = leaving === t.id
        const p = place(k)
        const front = k === 0
        return (
          <motion.div
            key={t.id}
            className="tst-toast"
            data-kind={t.kind}
            data-front={front || undefined}
            style={{ height: H, zIndex: SHOWN - k }}
            /* a new one rises in from below the front */
            initial={{ y: place(0).y + 24, scale: 1, opacity: 0, x: 0 }}
            animate={out
              ? { y: p.y, scale: p.scale, opacity: 0, x: 60 }
              : { y: p.y, scale: p.scale, opacity: 1, x: 0 }}
            transition={out ? { duration: 0.22, ease: [0.4, 0, 1, 1] } : SPRING}
            aria-hidden={!open && !front ? true : undefined}
          >
            <span className="tst-icon"><Icon size={18} strokeWidth={2} aria-hidden="true" /></span>
            <span className="tst-text">
              <b>{t.title}</b>
              {t.body && <span>{t.body}</span>}
            </span>
            <button
              type="button"
              className="tst-x"
              aria-label={`Dismiss ${t.title}`}
              tabIndex={open || front ? 0 : -1}
              onClick={() => dismiss(t.id)}
            >
              <X size={16} strokeWidth={2} aria-hidden="true" />
            </button>
          </motion.div>
        )
      })}
    </div>
  )
}

/* Fixed top right, under the 48 px header and above dialogs (z-50). The
   wrapper lets clicks through; only the stack itself takes them. */
export function ToastViewport() {
  const toasts = useToasts()
  const newest = toasts[0]
  const text = newest ? `${newest.kind}: ${newest.title}` : ''
  /* The live regions stay mounted so the first toast is announced; a region
     inserted already holding text is often silent. */
  return (
    <>
      <div className="sr-only" role="status" aria-live="polite" aria-atomic="true">
        {newest && newest.kind !== 'error' ? text : ''}
      </div>
      <div className="sr-only" role="alert" aria-atomic="true">
        {newest && newest.kind === 'error' ? text : ''}
      </div>
      {toasts.length > 0 && (
        <div style={{ position: 'fixed', top: 56, right: 16, zIndex: 70, pointerEvents: 'none' }}>
          <div style={{ pointerEvents: 'auto' }}>
            <ToastStack toasts={toasts} onDismiss={toast.dismiss} />
          </div>
        </div>
      )}
    </>
  )
}

export default ToastViewport

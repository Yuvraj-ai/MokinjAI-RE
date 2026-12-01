import { useEffect, useId, useRef } from 'react'
import { X } from 'lucide-react'
import { cn } from '../../lib/utils'

export interface ModalProps {
  open: boolean
  onClose?: () => void
  title: string
  description?: string
  /** Right-aligned footer content (usually secondary + primary buttons). */
  footer?: React.ReactNode
  width?: 'sm' | 'md' | 'lg' | 'xl'
  children: React.ReactNode
}

const widths = { sm: 'max-w-sm', md: 'max-w-lg', lg: 'max-w-2xl', xl: 'max-w-5xl' }

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

function focusableIn(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
    (el) => !el.hasAttribute('hidden') && el.getAttribute('aria-hidden') !== 'true'
  )
}

export default function Modal({ open, onClose, title, description, footer, width = 'md', children }: ModalProps) {
  const dialogRef = useRef<HTMLDivElement | null>(null)
  const openerRef = useRef<HTMLElement | null>(null)
  const descriptionId = useId()

  // The opener is read while rendering: a child with autoFocus takes focus during the
  // commit, before any effect of this component could see where focus was.
  if (open && openerRef.current === null && typeof document !== 'undefined') {
    openerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
  }

  useEffect(() => {
    if (!open) return
    const dialog = dialogRef.current
    if (dialog && !dialog.contains(document.activeElement)) dialog.focus()
    return () => {
      const opener = openerRef.current
      openerRef.current = null
      if (opener && opener.isConnected) opener.focus()
    }
  }, [open])

  function trapTab(event: React.KeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'Tab') return
    const dialog = dialogRef.current
    if (!dialog) return
    const stops = focusableIn(dialog)
    if (stops.length === 0) {
      event.preventDefault()
      dialog.focus()
      return
    }
    const first = stops[0]
    const last = stops[stops.length - 1]
    const active = document.activeElement
    if (!dialog.contains(active) || active === dialog) {
      event.preventDefault()
      ;(event.shiftKey ? last : first).focus()
    } else if (event.shiftKey && active === first) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && active === last) {
      event.preventDefault()
      first.focus()
    }
  }

  useEffect(() => {
    if (!open || !onClose) return
    function onKey(event: KeyboardEvent) {
      if (event.key === 'Escape') onClose?.()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onClose])

  if (!open) return null

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div
        className="absolute inset-0 bg-black/40 dark:bg-black/60"
        onClick={onClose}
        aria-hidden
      />
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        aria-describedby={description ? descriptionId : undefined}
        tabIndex={-1}
        onKeyDown={trapTab}
        className={cn(
          'relative bg-surface border border-line rounded-2xl shadow-drawer w-full animate-scale-in',
          'max-h-[85vh] flex flex-col focus:outline-none',
          widths[width],
        )}
      >
        <div className="flex items-start justify-between px-6 pt-5 pb-1">
          <div>
            <h2 className="text-base font-semibold text-ink">{title}</h2>
            {description && (
              <p id={descriptionId} className="mt-1 text-sm text-ink-muted">
                {description}
              </p>
            )}
          </div>
          {onClose && (
            <button
              onClick={onClose}
              aria-label="Close"
              className="p-1 rounded-md text-ink-subtle hover:text-ink hover:bg-surface-muted transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
            >
              <X className="w-4 h-4" />
            </button>
          )}
        </div>
        <div className="px-6 py-4 overflow-y-auto">{children}</div>
        {footer && (
          <div className="flex items-center justify-end gap-2 px-6 py-4 border-t border-line">
            {footer}
          </div>
        )}
      </div>
    </div>
  )
}

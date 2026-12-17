import type { KeyboardEvent, MouseEvent, ReactNode, SyntheticEvent } from 'react'
import { useAuthStore } from '../../store/authStore'
import { toast } from '../../lib/toast'

export function useDemo() {
  return useAuthStore((state) => state.user?.demo_expires_at ? state.user : null)
}

/** The default public demo is a read-only recorded walkthrough. */
export function useRecordedDemo() {
  const demo = useDemo()
  return demo && !demo.demo_live ? demo : null
}

export function showDemoLock() {
  toast.info('Demo mode', 'This setting is available to signed-in users.')
}

export function DemoReadOnly({ locked, children }: { locked: boolean; children: ReactNode }) {
  if (!locked) return <>{children}</>

  const stop = (event: SyntheticEvent) => {
    event.preventDefault()
    event.stopPropagation()
    showDemoLock()
  }
  const isSetting = (target: EventTarget) => target instanceof Element &&
    !target.closest('[data-demo-view]') &&
    target.closest('input, textarea, select, button, label, [role="button"], [role="checkbox"], [contenteditable]')

  return (
    <div className="contents"
      onClickCapture={(event: MouseEvent) => { if (isSetting(event.target)) stop(event) }}
      onKeyDownCapture={(event: KeyboardEvent) => {
        if (isSetting(event.target) && !event.ctrlKey && !event.metaKey &&
            (event.key.length === 1 || ['Enter', 'Backspace', 'Delete', 'ArrowUp', 'ArrowDown'].includes(event.key))) {
          stop(event)
        }
      }}
      onBeforeInputCapture={(event) => { if (isSetting(event.target)) stop(event) }}
      onPasteCapture={(event) => { if (isSetting(event.target)) stop(event) }}
      onDropCapture={(event) => { if (isSetting(event.target)) stop(event) }}
    >
      {children}
    </div>
  )
}

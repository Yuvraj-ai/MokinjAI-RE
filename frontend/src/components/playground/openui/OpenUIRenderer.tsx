import './noDevtools'
import { useEffect, useMemo, useRef } from 'react'
import { Renderer, type ActionEvent } from '@openuidev/react-lang'
import { ThemeProvider } from '@openuidev/react-ui'
import '@openuidev/react-ui/components.css'
import { useThemeStore } from '../../../store/themeStore'
import { playgroundLibrary } from './library'
import { inspectOpenUI, prepareOpenUI, splitLeadIn, type PreparedOpenUI } from './inspect'
import type { UseOpenUIRepairResult } from './useOpenUIRepair'

/** The repair hook's result plus whether this reply may be repaired without a click. */
export type OpenUIRepairControl = UseOpenUIRepairResult & { auto: boolean }

export interface OpenUIRendererProps {
  content: string
  streaming: boolean
  /** Sends a follow-up message, as if the user typed it. Absent when chatting is not allowed. */
  onFollowUp?: (message: string) => void
  /** Shown instead of the UI when the reply cannot be rendered. */
  onInvalid: (reason: string) => React.ReactNode
  /** Model repair for a stored reply. Absent while streaming, for viewers and for other formats. */
  repair?: OpenUIRepairControl
}

const SCOPE = 'mk-openui'

function safeHttpUrl(raw: unknown): string | null {
  if (typeof raw !== 'string') return null
  try {
    const url = new URL(raw)
    return url.protocol === 'https:' || url.protocol === 'http:' ? url.href : null
  } catch {
    return null
  }
}

function flattenFormState(state: Record<string, unknown> | undefined): Record<string, unknown> | null {
  // OpenUI keys form state as { formName: { field: { value } } }; the model
  // only needs field -> value.
  if (!state) return null
  const values: Record<string, unknown> = {}
  for (const fields of Object.values(state)) {
    if (!fields || typeof fields !== 'object') continue
    for (const [name, field] of Object.entries(fields as Record<string, unknown>)) {
      values[name] =
        field && typeof field === 'object' && 'value' in field ? (field as { value: unknown }).value : field
    }
  }
  return Object.keys(values).length > 0 ? values : null
}

/**
 * Renders an OpenUI reply with Mokinjay's trimmed component library.
 *
 * The generated UI gets no tools, data access or credentials: there is no
 * `toolProvider`, so Query/Mutation statements stay inert. Of the actions,
 * only two reach the app and both are re-checked here, not trusted from the
 * model: a follow-up message (sent through the normal chat path, and only
 * when idle) and opening an http(s) link after the user confirms it.
 */
export default function OpenUIRenderer({ content, streaming, onFollowUp, onInvalid, repair }: OpenUIRendererProps) {
  const dark = useThemeStore((state) => state.dark)
  const statements = repair?.statements ?? null
  const { leadIn, program, placed, repaired, inspection } = useMemo((): PreparedOpenUI => {
    if (!streaming) return prepareOpenUI(content, statements)
    const split = splitLeadIn(content)
    return { ...split, placed: [], dropped: [], repaired: [], inspection: inspectOpenUI(split.program, true) }
  }, [content, streaming, statements])

  // The automatic attempt happens once per mount; the hook's own guard stops
  // a second call across remounts and React strict mode.
  const autoTried = useRef(false)
  const issues = inspection.issues
  useEffect(() => {
    if (!repair || !repair.auto || streaming || autoTried.current) return
    if (inspection.status !== 'ok' || issues.length === 0) return
    if (repair.state !== 'idle' || repair.statements !== null) return
    autoTried.current = true
    repair.request(issues)
  }, [repair, streaming, inspection.status, issues])

  if (inspection.status === 'invalid') return <>{onInvalid(inspection.reason ?? 'Invalid OpenUI.')}</>

  const handleAction = (event: ActionEvent) => {
    if (event.type === 'continue_conversation') {
      const label = (event.humanFriendlyMessage ?? '').trim()
      const values = flattenFormState(event.formState)
      // Form answers travel as plain text in the user's turn; the model never
      // sees OpenUI's stored-message markers.
      const message = values ? `${label}\n\nForm values: ${JSON.stringify(values)}` : label
      if (message && onFollowUp && !streaming) onFollowUp(message)
      return
    }
    if (event.type === 'open_url') {
      const url = safeHttpUrl((event.params as { url?: unknown } | undefined)?.url)
      if (url && window.confirm(`Open this link in a new tab?\n\n${url}`)) {
        window.open(url, '_blank', 'noopener,noreferrer')
      }
    }
    // Anything else (custom actions) is ignored: the library defines none.
  }

  return (
    <div className={SCOPE}>
      {leadIn && (
        <p className="mb-1.5 whitespace-pre-wrap px-1 text-[13px] text-ink-muted" data-testid="openui-lead-in">
          {leadIn}
        </p>
      )}
      <ThemeProvider mode={dark ? 'dark' : 'light'} cssSelector={`.${SCOPE}`}>
        <Renderer
          library={playgroundLibrary}
          response={program}
          isStreaming={streaming}
          onAction={handleAction}
          onError={() => {}}
        />
      </ThemeProvider>
      {placed.length > 0 && (
        <details className="mt-1 text-[11px] text-ink-subtle" data-testid="openui-placed">
          <summary className="cursor-pointer">
            {placed.length === 1
              ? '1 part was placed under its heading by Mokinjay'
              : `${placed.length} parts were placed under their headings by Mokinjay`}
          </summary>
          <p className="mt-1 text-ink-muted">
            The reply defined these but did not include them in the layout: {placed.join(', ')}. The Raw view shows
            the reply as written.
          </p>
        </details>
      )}
      {repaired.length > 0 && (
        <details className="mt-1 text-[11px] text-ink-subtle" data-testid="openui-repaired">
          <summary className="cursor-pointer">
            {repaired.length === 1
              ? '1 part was repaired by Mokinjay'
              : `${repaired.length} parts were repaired by Mokinjay`}
          </summary>
          <p className="mt-1 text-ink-muted">
            The model rewrote these parts of the reply: {repaired.join(', ')}. The Raw view shows the reply as
            written.
          </p>
        </details>
      )}
      {inspection.issues.length > 0 && (
        <details className="mt-1 text-[11px] text-status-warning">
          <summary className="cursor-pointer">
            {inspection.issues.length === 1
              ? '1 part was skipped'
              : `${inspection.issues.length} parts were skipped`}
          </summary>
          <ul className="mt-1 list-disc pl-4 text-ink-muted">
            {inspection.issues.map((issue, index) => (
              <li key={index}>{issue}</li>
            ))}
          </ul>
        </details>
      )}
      {repair && inspection.issues.length > 0 && repair.state === 'running' && (
        <p className="mt-1 text-[11px] text-ink-subtle" data-testid="openui-repairing">
          {inspection.issues.length === 1 ? 'Fixing 1 part…' : `Fixing ${inspection.issues.length} parts…`}
        </p>
      )}
      {repair && inspection.issues.length > 0 && (repair.state === 'idle' || repair.state === 'failed') && (
        <button
          type="button"
          className="mt-1 text-[11px] text-ink-muted underline underline-offset-2 hover:text-ink"
          onClick={() => repair.request(inspection.issues)}
        >
          Retry repair
        </button>
      )}
    </div>
  )
}

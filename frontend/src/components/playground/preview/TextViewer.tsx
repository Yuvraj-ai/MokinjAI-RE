import { useEffect, useState } from 'react'
import { chatFileProblem, fetchPreviewBlob, type ChatFileProblem } from '../../../api/chatFiles'
import { PREVIEW_TEXT_MAX_BYTES } from '../../../lib/filePreview'
import MarkdownRenderer from '../MarkdownRenderer'
import Spinner from '../../ui/Spinner'
import ProblemNotice from './ProblemNotice'
import type { ViewerProps } from './types'

type TextState =
  | { status: 'loading' }
  | { status: 'ready'; text: string }
  | { status: 'error'; problem: ChatFileProblem }

/** Pretty-printed when it parses; the raw text when it does not. */
function formatJson(text: string): string {
  try {
    return JSON.stringify(JSON.parse(text), null, 2)
  } catch {
    return text
  }
}

/**
 * Plain text, JSON and Markdown. The content is untrusted: it reaches the page only as
 * React text nodes, or through the unchanged MarkdownRenderer (no raw HTML).
 */
export default function TextViewer({ workspaceId, file, onProblem }: ViewerProps) {
  const tooLarge = file.size > PREVIEW_TEXT_MAX_BYTES
  const [attempt, setAttempt] = useState(0)
  const [state, setState] = useState<TextState>({ status: 'loading' })

  useEffect(() => {
    if (tooLarge) return
    const controller = new AbortController()
    async function run() {
      try {
        const { blob } = await fetchPreviewBlob(workspaceId, file.id, controller.signal)
        const text = await blob.text()
        if (controller.signal.aborted) return
        setState({ status: 'ready', text })
      } catch (error: unknown) {
        if (controller.signal.aborted) return
        const problem = chatFileProblem(error)
        setState({ status: 'error', problem })
        onProblem(problem)
      }
    }
    void run()
    return () => controller.abort()
  }, [workspaceId, file.id, tooLarge, attempt, onProblem])

  if (tooLarge) {
    return (
      <p className="py-10 text-center text-sm text-ink-muted">
        Too large to preview. Download for the full file.
      </p>
    )
  }
  if (state.status === 'error') {
    return (
      <ProblemNotice
        problem={state.problem}
        onRetry={() => {
          setState({ status: 'loading' })
          setAttempt((n) => n + 1)
        }}
      />
    )
  }
  if (state.status === 'loading') {
    return (
      <div className="flex justify-center py-10">
        <Spinner />
      </div>
    )
  }
  if (file.mime_type === 'text/markdown') {
    return (
      <div className="text-sm">
        <MarkdownRenderer content={state.text} />
      </div>
    )
  }
  const shown = file.mime_type === 'application/json' ? formatJson(state.text) : state.text
  return (
    <pre className="whitespace-pre-wrap break-words rounded-lg border border-line bg-surface-muted p-3 font-mono text-[12.5px] text-ink">
      {shown}
    </pre>
  )
}

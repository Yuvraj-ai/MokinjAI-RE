import { useEffect, useState } from 'react'
import {
  chatFileProblem,
  fetchTablePreview,
  type ChatFileProblem,
  type TablePreview,
} from '../../../api/chatFiles'
import { Tabs } from '../../ui/Tabs'
import Spinner from '../../ui/Spinner'
import ProblemNotice from './ProblemNotice'
import type { ViewerProps } from './types'

type TableState =
  | { status: 'loading' }
  | { status: 'ready'; preview: TablePreview }
  | { status: 'error'; problem: ChatFileProblem }

/**
 * CSV and XLSX as the server's capped JSON preview. Every header, cell and sheet name
 * is a React text node; a formula string is shown, never evaluated.
 */
export default function TableViewer({ workspaceId, file, onProblem }: ViewerProps) {
  const [attempt, setAttempt] = useState(0)
  const [state, setState] = useState<TableState>({ status: 'loading' })
  const [active, setActive] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    async function run() {
      try {
        const preview = await fetchTablePreview(workspaceId, file.id, controller.signal)
        if (controller.signal.aborted) return
        setState({ status: 'ready', preview })
      } catch (error: unknown) {
        if (controller.signal.aborted) return
        const problem = chatFileProblem(error)
        setState({ status: 'error', problem })
        onProblem(problem)
      }
    }
    void run()
    return () => controller.abort()
  }, [workspaceId, file.id, attempt, onProblem])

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

  const { sheets, note } = state.preview
  const sheet = sheets[Math.min(active, sheets.length - 1)]
  return (
    <div className="flex flex-col gap-3">
      {sheets.length > 1 && (
        <Tabs
          tabs={sheets.map((s, i) => ({ id: String(i), label: s.name }))}
          active={String(active)}
          onChange={(id) => setActive(Number(id))}
        />
      )}
      {note && <p className="text-[11.5px] text-ink-subtle">{note}</p>}
      {!sheet || sheet.columns.length === 0 || sheet.rows.length === 0 ? (
        <p className="py-6 text-center text-sm text-ink-muted">This sheet has no values.</p>
      ) : (
        <div className="max-h-[60vh] overflow-auto rounded-lg border border-line">
          <table className="w-full border-collapse text-left text-[12.5px]">
            <thead className="sticky top-0 bg-surface-muted">
              <tr>
                {sheet.columns.map((column, i) => (
                  <th key={i} className="border-b border-line px-2 py-1.5 font-medium text-ink">
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {sheet.rows.map((row, r) => (
                <tr key={r} className="border-b border-line last:border-b-0">
                  {row.map((cell, c) => (
                    <td key={c} className="whitespace-pre-wrap px-2 py-1 align-top text-ink-muted">
                      {cell}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {sheet?.truncated && (
        <p className="text-[11.5px] text-ink-subtle">
          Preview truncated. Download for the full file.
        </p>
      )}
    </div>
  )
}

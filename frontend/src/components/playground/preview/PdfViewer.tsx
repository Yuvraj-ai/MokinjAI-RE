import { useEffect, useState } from 'react'
import { chatFileProblem, fetchPreviewBlob } from '../../../api/chatFiles'
import { PDF_TYPE } from '../../../lib/filePreview'
import { useBlobUrl } from '../../../hooks/useBlobUrl'
import Spinner from '../../ui/Spinner'
import ProblemNotice from './ProblemNotice'
import type { ViewerProps } from './types'

/**
 * The frame has no `sandbox` attribute because the browser's built-in PDF viewer does
 * not run in a sandboxed frame. That is only safe for real PDFs, so the frame is
 * rendered only when the response's media type is exactly application/pdf.
 */
export default function PdfViewer({ workspaceId, file, onProblem }: ViewerProps) {
  const [attempt, setAttempt] = useState(0)
  const { url, contentType, state, error } = useBlobUrl(
    (signal) => fetchPreviewBlob(workspaceId, file.id, signal),
    [workspaceId, file.id, attempt]
  )
  const problem = state === 'error' ? chatFileProblem(error) : null

  useEffect(() => {
    if (problem) onProblem(problem)
  }, [problem, onProblem])

  if (problem) return <ProblemNotice problem={problem} onRetry={() => setAttempt((n) => n + 1)} />
  if (state !== 'ready' || !url) {
    return (
      <div className="flex justify-center py-10">
        <Spinner />
      </div>
    )
  }
  if (contentType !== PDF_TYPE) return <ProblemNotice problem="unreadable" />
  return <iframe src={url} title={file.filename} className="h-[70vh] w-full rounded-lg border border-line" />
}

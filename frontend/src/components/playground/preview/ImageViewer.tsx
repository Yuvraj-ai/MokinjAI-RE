import { useEffect, useState } from 'react'
import { chatFileProblem, fetchPreviewBlob } from '../../../api/chatFiles'
import { useBlobUrl } from '../../../hooks/useBlobUrl'
import Spinner from '../../ui/Spinner'
import ProblemNotice from './ProblemNotice'
import type { ViewerProps } from './types'

export default function ImageViewer({ workspaceId, file, onProblem }: ViewerProps) {
  const [attempt, setAttempt] = useState(0)
  const { url, state, error } = useBlobUrl(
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
  return (
    <div className="flex justify-center">
      <img src={url} alt={file.filename} className="max-h-[65vh] max-w-full rounded-lg" />
    </div>
  )
}

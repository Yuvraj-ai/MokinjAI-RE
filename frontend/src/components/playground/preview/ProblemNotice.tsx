import type { ChatFileProblem } from '../../../api/chatFiles'
import Button from '../../ui/Button'

const MESSAGES: Record<ChatFileProblem, string> = {
  gone: 'This file is no longer available. It may have expired (files are kept for 30 days) or been deleted.',
  busy: 'The preview is busy. Try again in a moment.',
  unreadable: 'This file could not be previewed.',
  no_preview: 'This file type cannot be previewed here. Download it to open it.',
  name_taken: 'The preview could not be loaded.',
  type_not_allowed: 'The preview could not be loaded.',
  failed: 'The preview could not be loaded.',
}

/** Busy and failed states can be retried; the others will not change. */
const RETRYABLE: ChatFileProblem[] = ['busy', 'failed']

export default function ProblemNotice({
  problem,
  onRetry,
}: {
  problem: ChatFileProblem
  onRetry?: () => void
}) {
  return (
    <div className="flex flex-col items-center gap-3 py-10 text-center text-sm text-ink-muted">
      <p>{MESSAGES[problem]}</p>
      {onRetry && RETRYABLE.includes(problem) && (
        <Button variant="secondary" size="sm" onClick={onRetry}>
          Retry
        </Button>
      )}
    </div>
  )
}

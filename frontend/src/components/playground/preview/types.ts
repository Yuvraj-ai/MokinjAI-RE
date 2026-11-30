import type { ChatFile, ChatFileProblem } from '../../../api/chatFiles'

/** What every viewer receives. A viewer reports a failed load through `onProblem`. */
export interface ViewerProps {
  workspaceId: string
  file: ChatFile
  onProblem: (problem: ChatFileProblem) => void
}

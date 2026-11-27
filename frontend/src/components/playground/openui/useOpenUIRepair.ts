import { useCallback, useRef, useState } from 'react'
import { axiosDetail } from '../../../api/client'
import { repairOpenUI, type OpenUIRepair, type PlaygroundMessage } from '../../../api/playground'

/** Same cap as the server: three attempts per message. */
export const MAX_REPAIR_ATTEMPTS = 3

export type RepairState = 'idle' | 'running' | 'failed' | 'exhausted'

export interface UseOpenUIRepairArgs {
  workspaceId: string
  message: PlaygroundMessage
  /** Whether the reply may be repaired without a click (read by the renderer). */
  auto: boolean
  /** False means no requests at all (viewers, non-OpenUI rows). */
  enabled: boolean
}

export interface UseOpenUIRepairResult {
  statements: string | null
  state: RepairState
  request: (issues: string[]) => void
}

function stateOf(repair: OpenUIRepair | null): RepairState {
  if (!repair) return 'idle'
  if (repair.attempts >= MAX_REPAIR_ATTEMPTS) return 'exhausted'
  if (repair.status === 'failed') return 'failed'
  return 'idle'
}

/**
 * Asks the server for OpenUI repair statements for one message. A ref guards
 * the call so a double click or React strict mode makes one request.
 */
export function useOpenUIRepair({ workspaceId, message, enabled }: UseOpenUIRepairArgs): UseOpenUIRepairResult {
  const [latest, setLatest] = useState<OpenUIRepair | null>(null)
  const [override, setOverride] = useState<RepairState | null>(null)
  const [running, setRunning] = useState(false)
  const busy = useRef(false)

  // A refetched row carries the stored repair; whichever has more attempts is newer.
  const stored = message.openui_repair ?? null
  const repair = latest && (!stored || latest.attempts >= stored.attempts) ? latest : stored
  const attempts = repair?.attempts ?? 0

  const request = useCallback(
    (issues: string[]) => {
      if (!enabled || busy.current || attempts >= MAX_REPAIR_ATTEMPTS) return
      busy.current = true
      setRunning(true)
      setOverride(null)
      repairOpenUI(workspaceId, message.id, issues)
        .then((result) => setLatest(result))
        .catch((error: unknown) => {
          const detail = axiosDetail(error)
          if (detail === 'repair_in_progress') setOverride('running')
          else if (detail === 'repair_attempts_exhausted' || detail === 'not_repairable') setOverride('exhausted')
          else setOverride('failed')
        })
        .finally(() => {
          busy.current = false
          setRunning(false)
        })
    },
    [enabled, attempts, workspaceId, message.id]
  )

  const state: RepairState = running ? 'running' : (override ?? stateOf(repair))
  return { statements: repair?.status === 'returned' ? repair.statements : null, state, request }
}

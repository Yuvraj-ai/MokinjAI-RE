import type { LogRow } from '../api/activity'

/** Playground URL of the session holding the reply a repair run fixed. */
export function repairSessionPath(row: Pick<LogRow, 'repair' | 'agent_id'>): string | null {
  if (!row.repair || !row.agent_id) return null
  const query = new URLSearchParams({ agent: row.agent_id, session: row.repair.session_id })
  return `/playground?${query.toString()}`
}

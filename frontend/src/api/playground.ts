import apiClient from './client'
import { handleAuthFailure, refreshAccessToken } from './authSession'
import type { OutputFormat } from './agents'
import type { ChatFile } from './chatFiles'

/**
 * Playground chat: server-owned sessions. The client sends only the new
 * message; history is loaded from the backend and replayed as it streamed.
 */

export interface PlaygroundSession {
  id: string
  workspace_id: string
  agent_id: string
  title: string
  created_by: string | null
  created_at: string
  updated_at: string
}

export interface ActivityEvent {
  type:
    | 'tool_start'
    | 'tool_end'
    | 'files_staged'
    | 'unavailable'
    | 'files_delivered'
    | 'files_not_delivered'
    | 'answer_confirmed'
  id?: string
  /** Only present when a tool call needed more than one attempt. */
  attempts?: number
  name?: string
  kind?: 'sql' | 'code' | 'skill' | 'mcp' | 'web' | 'subagent' | 'tool'
  args?: unknown
  result?: unknown
  error?: string
  duration_ms?: number | null
  names?: string[]
  /** files_delivered / files_not_delivered payload; read defensively in lib/filePreview. */
  files?: Array<Record<string, unknown>>
}

export interface OpenUIRepair {
  attempts: number
  status: 'running' | 'returned' | 'failed'
  statements: string | null
  error: string | null
  execution_id: string
}

export interface PlaygroundMessage {
  id: string
  session_id: string
  role: 'user' | 'assistant'
  content: string
  reasoning: string | null
  activity: ActivityEvent[] | null
  structured: Record<string, unknown> | null
  status: 'completed' | 'stopped' | 'failed' | null
  usage: { input_tokens?: number; output_tokens?: number; total_tokens?: number } | null
  cost_usd: number | null
  execution_id: string | null
  /** How the reply was generated; older rows come back as 'markdown'. */
  output_format?: OutputFormat
  /** Model-written corrections for an OpenUI reply; null until a repair was tried. */
  openui_repair: OpenUIRepair | null
  /** Chat files linked to this message; absent on older responses. */
  attachments?: ChatFile[]
  created_at: string
}

export interface PlaygroundSessionDetail {
  session: PlaygroundSession
  messages: PlaygroundMessage[]
}

export type PlaygroundEvent =
  | { type: 'message'; user_message_id: string; assistant_message_id: string }
  | { type: 'token'; delta: string }
  | { type: 'content_reset' }
  /** A model attempt failed and is being retried: keep only what came before it. */
  | { type: 'attempt_reset'; reasoningLength: number; contentLength: number }
  | { type: 'reasoning'; delta: string }
  | { type: 'activity'; payload: ActivityEvent }
  | { type: 'done'; usage: PlaygroundMessage['usage']; cost_usd: number; status: string }
  | { type: 'queued'; position: number }
  | { type: 'error'; detail: string; code?: string; retryAfterS?: number }

export async function listSessions(workspaceId: string, agentId?: string): Promise<PlaygroundSession[]> {
  const query = agentId ? `?agent_id=${encodeURIComponent(agentId)}` : ''
  const response = await apiClient.get<{ sessions: PlaygroundSession[]; total: number }>(
    `/api/workspaces/${workspaceId}/playground/sessions${query}`
  )
  return response.data.sessions
}

export async function createSession(workspaceId: string, agentId: string): Promise<PlaygroundSession> {
  const response = await apiClient.post<PlaygroundSession>(
    `/api/workspaces/${workspaceId}/playground/sessions`,
    { agent_id: agentId }
  )
  return response.data
}

export async function getSession(
  workspaceId: string,
  sessionId: string
): Promise<PlaygroundSessionDetail> {
  const response = await apiClient.get<PlaygroundSession & { messages: PlaygroundMessage[] }>(
    `/api/workspaces/${workspaceId}/playground/sessions/${sessionId}`
  )
  const { messages, ...session } = response.data
  return { session, messages: messages ?? [] }
}

export async function renameSession(
  workspaceId: string,
  sessionId: string,
  title: string
): Promise<PlaygroundSession> {
  const response = await apiClient.patch<PlaygroundSession>(
    `/api/workspaces/${workspaceId}/playground/sessions/${sessionId}`,
    { title }
  )
  return response.data
}

export async function deleteSession(workspaceId: string, sessionId: string): Promise<void> {
  await apiClient.delete(`/api/workspaces/${workspaceId}/playground/sessions/${sessionId}`)
}

interface RawSseEvent {
  event: string
  data: Record<string, unknown>
}

function openStream(
  workspaceId: string,
  sessionId: string,
  content: string,
  outputFormat: OutputFormat,
  signal?: AbortSignal,
  attachmentIds: string[] = []
): Promise<Response> {
  const base = import.meta.env.VITE_API_URL || ''
  const token = localStorage.getItem('access_token')
  return fetch(
    `${base}/api/workspaces/${workspaceId}/playground/sessions/${sessionId}/chat`,
    {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify({
        content,
        output_format: outputFormat,
        ...(attachmentIds.length > 0 ? { attachment_ids: attachmentIds } : {}),
      }),
      signal,
    }
  )
}

function parseEvent(block: string): RawSseEvent | null {
  let event = ''
  let data = ''
  for (const line of block.split('\n')) {
    if (line.startsWith('event: ')) event = line.slice(7).trim()
    else if (line.startsWith('data: ')) data += line.slice(6)
  }
  if (!event) return null
  try {
    return { event, data: JSON.parse(data) as Record<string, unknown> }
  } catch {
    return null
  }
}

/**
 * Split complete SSE blocks off the front of `buffer`.
 *
 * Returns the parsed events and the unfinished tail to keep for the next
 * chunk. Comment blocks (the backend's ": ping" keep-alive) and malformed
 * blocks are skipped. Every pass consumes one block, so the loop always ends:
 * the earlier inline loop skipped a non-event block without finding the next
 * boundary, which spun forever on the first ping and froze the tab.
 */
export function drainSseBuffer(buffer: string): { events: RawSseEvent[]; rest: string } {
  const events: RawSseEvent[] = []
  let rest = buffer
  let boundary = rest.indexOf('\n\n')
  while (boundary !== -1) {
    const event = parseEvent(rest.slice(0, boundary))
    rest = rest.slice(boundary + 2)
    if (event) events.push(event)
    boundary = rest.indexOf('\n\n')
  }
  return { events, rest }
}

/**
 * SSE over `fetch` — Axios cannot read a stream. The body carries only the
 * new message content; the backend owns the history. A 401 gets one shared
 * refresh attempt and a stream retry; a dead session signs out exactly once.
 * (This path used to hard-redirect to /login without clearing anything,
 * which let the login page bounce the user straight back into the app.)
 */
export async function* streamSessionChat(
  workspaceId: string,
  sessionId: string,
  content: string,
  outputFormat: OutputFormat = 'markdown',
  signal?: AbortSignal,
  attachmentIds: string[] = []
): AsyncGenerator<PlaygroundEvent> {
  let response = await openStream(workspaceId, sessionId, content, outputFormat, signal, attachmentIds)
  if (response.status === 401) {
    if (await refreshAccessToken()) {
      response = await openStream(
        workspaceId,
        sessionId,
        content,
        outputFormat,
        signal,
        attachmentIds
      )
    }
  }
  if (response.status === 401) {
    handleAuthFailure()
    throw new Error('Your session has ended. Sign in again to continue.')
  }

  if (!response.ok || !response.body) {
    let detail = 'The chat could not be started.'
    try {
      const body = (await response.json()) as { detail?: unknown }
      if (typeof body.detail === 'string') detail = body.detail
    } catch {
      // A non-JSON error body keeps the default message.
    }
    throw new Error(detail)
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true })
    const drained = drainSseBuffer(buffer)
    buffer = drained.rest
    for (const event of drained.events) {
      const d = event.data
      if (event.event === 'message')
        yield {
          type: 'message',
          user_message_id: String(d.user_message_id),
          assistant_message_id: String(d.assistant_message_id),
        }
      else if (event.event === 'token') yield { type: 'token', delta: String(d.delta ?? '') }
      else if (event.event === 'content_reset') yield { type: 'content_reset' }
      else if (event.event === 'attempt_reset')
        yield {
          type: 'attempt_reset',
          reasoningLength: Number(d.reasoning_length ?? 0),
          contentLength: Number(d.content_length ?? 0),
        }
      else if (event.event === 'reasoning')
        yield { type: 'reasoning', delta: String(d.delta ?? '') }
      else if (event.event === 'activity')
        yield { type: 'activity', payload: d as unknown as ActivityEvent }
      else if (event.event === 'done')
        yield {
          type: 'done',
          usage: d.usage as PlaygroundMessage['usage'],
          cost_usd: Number(d.cost_usd ?? 0),
          status: String(d.status ?? 'completed'),
        }
      else if (event.event === 'queued')
        yield { type: 'queued', position: Number(d.position ?? 1) }
      else if (event.event === 'error')
        yield {
          type: 'error',
          detail: String(d.detail ?? 'The turn failed.'),
          ...(typeof d.code === 'string' ? { code: d.code } : {}),
          ...(typeof d.retry_after_s === 'number' ? { retryAfterS: d.retry_after_s } : {}),
        }
    }
  }
}

/**
 * Ask the model for corrected OpenUI statements for one reply. A failed model
 * call still answers 200 with status 'failed'. A 409 carries one of
 * 'repair_in_progress', 'repair_attempts_exhausted' or 'not_repairable'.
 */
export async function repairOpenUI(
  workspaceId: string,
  messageId: string,
  issues: string[]
): Promise<OpenUIRepair> {
  const response = await apiClient.post<OpenUIRepair>(
    `/api/workspaces/${workspaceId}/playground/messages/${messageId}/openui-repair`,
    { issues }
  )
  return response.data
}

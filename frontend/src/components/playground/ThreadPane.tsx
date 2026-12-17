import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Bot, ChevronDown, Paperclip, Send, Square, StopCircle, User, CircleAlert } from 'lucide-react'
import type { AgentCapabilities, AgentFiles, OutputFormat } from '../../api/agents'
import type { ChatFile } from '../../api/chatFiles'
import { useComposerAttachments } from '../../hooks/useComposerAttachments'
import { useStickToBottom } from '../../hooks/useStickToBottom'
import {
  ACCEPT,
  ACCEPT_DOCUMENTS,
  ACCEPT_IMAGES,
  ATTACHMENT_NOT_FOUND,
  classifyFile,
  knownProblem,
  problemCode,
  uploadAllowance,
} from '../../lib/chatUploads'
import { attachmentsForTurn } from '../../lib/filePreview'
import { duration } from '../../lib/format'
import { cn } from '../../lib/utils'
import {
  streamSessionChat,
  type ActivityEvent,
  type PlaygroundMessage,
  type PlaygroundSession,
} from '../../api/playground'
import ActivityCard from './ActivityCard'
import AgentResponseRenderer from './AgentResponseRenderer'
import AttachmentChips from './AttachmentChips'
import ComposerAttachments from './ComposerAttachments'
import OutputFormatSelector from './OutputFormatSelector'
import TextShimmer from '../ui/TextShimmer'
import ThinkingCard from './ThinkingCard'
import type { OpenUIRepairControl } from './openui/OpenUIRenderer'
import { useOpenUIRepair } from './openui/useOpenUIRepair'

interface ThreadPaneProps {
  workspaceId: string | null
  session: PlaygroundSession | null
  messages: PlaygroundMessage[]
  readOnly: boolean
  readOnlyMessage?: string
  /** What the next message asks the model to generate. */
  outputFormat: OutputFormat
  availableFormats: OutputFormat[]
  capabilities: AgentCapabilities | null
  /** The agent's Files switches; they decide which attachments the message box takes. */
  agentFiles?: AgentFiles | null
  onOutputFormatChange: (format: OutputFormat) => void
  onTurnEnded: () => void
}

/** What both a fetched row and a streaming turn render through (spec §8). */
interface RenderedAssistant {
  content: string
  reasoning: string
  events: ActivityEvent[]
  status: 'completed' | 'stopped' | 'failed'
  usage: PlaygroundMessage['usage']
  cost_usd: number | null
  format: OutputFormat
  /** Persisted chat files of the reply; a live turn has none and reads its events. */
  attachments?: ChatFile[]
  /** Position in the sandbox wait line; set only while the run is queued. */
  queuedPosition?: number | null
  persistedAnswer?: boolean
}

function fromPersisted(message: PlaygroundMessage): RenderedAssistant {
  return {
    content: message.content,
    reasoning: message.reasoning ?? '',
    events: message.activity ?? [],
    status: message.status ?? 'completed',
    usage: message.usage,
    cost_usd: message.cost_usd,
    format: message.output_format ?? 'markdown',
    attachments: message.attachments,
    persistedAnswer: (message.status ?? 'completed') === 'completed',
  }
}

/**
 * One card per tool call, not two: the start and end events share a run id,
 * so the end event (result/error + duration) replaces its start ("Calling…")
 * and a start with no end yet stays live. Files-staged events pass through.
 */
function collapseEvents(events: ActivityEvent[]): ActivityEvent[] {
  const ended = new Set(
    events.filter((event) => event.type === 'tool_end').map((event) => event.id)
  )
  return events.filter(
    (event) => event.type !== 'tool_start' || !ended.has(event.id)
  )
}

/** One user message: its text (if any) and its attached files. Stored rows and the just-sent turn share it. */
function UserTurn({
  content,
  attachments,
  workspaceId,
  canSave,
}: {
  content: string
  attachments?: ChatFile[]
  workspaceId: string | null
  canSave: boolean
}) {
  return (
    <div className="flex justify-end gap-2">
      <div className="flex min-w-0 max-w-[80%] flex-col items-end gap-1">
        {content.trim() && (
          <p className="max-w-full whitespace-pre-wrap rounded-2xl rounded-br-md bg-surface-muted px-3.5 py-2 text-[13px] text-ink">
            {content}
          </p>
        )}
        {workspaceId && attachments && attachments.length > 0 && (
          <AttachmentChips
            workspaceId={workspaceId}
            files={attachments}
            canSave={canSave}
            layout="thumbnails"
          />
        )}
      </div>
      <User className="mt-1 h-4 w-4 shrink-0 text-ink-subtle" aria-hidden />
    </div>
  )
}

const AssistantTurn = memo(function AssistantTurn({
  turn,
  streaming,
  onFollowUp,
  repair,
  workspaceId,
  canSave,
}: {
  turn: RenderedAssistant
  streaming: boolean
  onFollowUp?: (message: string) => void
  repair?: OpenUIRepairControl
  workspaceId: string | null
  canSave: boolean
}) {
  const confirmation = turn.events.find((event) => event.type === 'answer_confirmed')
  const hasAnswer = Boolean(turn.content.trim() && (confirmation || turn.persistedAnswer))
  const steps = collapseEvents(turn.events).filter(
    (event) =>
      event.type !== 'answer_confirmed' &&
      event.type !== 'files_delivered' &&
      event.type !== 'files_not_delivered'
  )
  const process = (
    <>
      {turn.reasoning && <ThinkingCard reasoning={turn.reasoning} live={streaming && !turn.content} />}
      {steps.map((event, index) => (
        <ActivityCard key={`${event.type}-${event.id ?? index}`} event={event} />
      ))}
    </>
  )
  const files = attachmentsForTurn(turn.attachments, turn.events)
  return (
    <div className="flex min-w-0 max-w-[85%] flex-col">
      {hasAnswer && (turn.reasoning || steps.length > 0) ? (
        <details className="group mb-1.5">
          <summary className="flex cursor-pointer list-none items-center gap-2 px-1 py-1.5 text-[11.5px] text-ink-muted focus-visible:rounded focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring [&::-webkit-details-marker]:hidden">
            <span>
              {confirmation?.duration_ms != null
                ? `Thought for ${duration(confirmation.duration_ms)}`
                : 'Thought while answering'}
            </span>
            <span className="h-px min-w-5 flex-1 bg-line" aria-hidden />
            <ChevronDown className="h-3 w-3 shrink-0 group-open:rotate-180" aria-hidden />
          </summary>
          {process}
        </details>
      ) : process}
      {turn.content ? (
        <AgentResponseRenderer
          format={turn.format}
          content={turn.content}
          streaming={streaming}
          onFollowUp={onFollowUp}
          repair={repair}
        />
      ) : streaming ? (
        <p className="px-1 py-1 text-[13px] text-ink-subtle">
          {turn.queuedPosition ? (
            `Waiting for a sandbox slot (position ${turn.queuedPosition})…`
          ) : (
            <TextShimmer className="text-[13px]" />
          )}
        </p>
      ) : null}
      {turn.events.filter((event) => event.type === 'files_not_delivered').map((event, index) => (
        <ActivityCard key={index} event={event} />
      ))}
      {workspaceId && files.length > 0 && (
        <AttachmentChips workspaceId={workspaceId} files={files} canSave={canSave} layout="chips" />
      )}
      {turn.status === 'stopped' && (
        <span className="mx-1 flex items-center gap-1 text-[10.5px] text-ink-subtle">
          <StopCircle className="h-3 w-3" aria-hidden /> stopped
        </span>
      )}
      {turn.status === 'failed' && (
        <span className="mx-1 flex items-center gap-1 text-[10.5px] text-status-error">
          <CircleAlert className="h-3 w-3" aria-hidden /> failed
        </span>
      )}
      {!streaming && turn.usage && turn.usage.total_tokens ? (
        <p className="mx-1 font-mono text-[10.5px] text-ink-subtle">
          {turn.usage.total_tokens} tokens
          {turn.cost_usd != null ? ` · $${turn.cost_usd.toFixed(6)}` : ''}
        </p>
      ) : null}
    </div>
  )
})

/**
 * A persisted turn never changes while a new one streams, so it is memoised on
 * the stable message row. Without this, every token re-rendered the entire
 * history, including every activity card. `onFollowUp` must be stable too.
 */
const PersistedTurn = memo(function PersistedTurn({
  message,
  onFollowUp,
  workspaceId,
  canRepair,
  autoRepair,
  canSave,
}: {
  message: PlaygroundMessage
  onFollowUp?: (message: string) => void
  workspaceId: string | null
  /** False for viewers: the hook then makes no requests and no repair controls show. */
  canRepair: boolean
  /** True only for the reply that arrived after a message sent in this browser. */
  autoRepair: boolean
  /** Editors and above may save a chat file to the library. */
  canSave: boolean
}) {
  const repairable =
    canRepair && !!workspaceId && message.output_format === 'openui' && message.status === 'completed'
  const { statements, state, request } = useOpenUIRepair({
    workspaceId: workspaceId ?? '',
    message,
    auto: autoRepair,
    enabled: repairable,
  })
  const auto = autoRepair && !message.openui_repair
  const repair = useMemo<OpenUIRepairControl | undefined>(
    () => (repairable ? { statements, state, request, auto } : undefined),
    [repairable, statements, state, request, auto]
  )
  const turn = useMemo(() => fromPersisted(message), [message])
  return (
    <AssistantTurn
      turn={turn}
      streaming={false}
      onFollowUp={onFollowUp}
      repair={repair}
      workspaceId={workspaceId}
      canSave={canSave}
    />
  )
})

export default function ThreadPane({
  workspaceId,
  session,
  messages,
  readOnly,
  readOnlyMessage,
  outputFormat,
  availableFormats,
  capabilities,
  agentFiles = null,
  onOutputFormatChange,
  onTurnEnded,
}: ThreadPaneProps) {
  const [input, setInput] = useState('')
  const [sending, setSending] = useState(false)
  const [inflight, setInflight] = useState<RenderedAssistant | null>(null)
  // The message just sent. The stored rows only arrive when the turn ends, so without this
  // the thread shows no user message until the whole answer is done.
  const [pendingUser, setPendingUser] = useState<{ content: string; files: ChatFile[] } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const abortRef = useRef<AbortController | null>(null)
  // The assistant row of the last turn sent from this browser: only that reply
  // is repaired without a click. Rows from reopened sessions get a button.
  const [autoRepairId, setAutoRepairId] = useState<string | null>(null)
  const thread = useStickToBottom<HTMLDivElement>()
  const { follow, resume } = thread
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const attachments = useComposerAttachments(workspaceId, session?.id ?? null)
  const allowance = uploadAllowance(agentFiles, capabilities, readOnly)
  const canAttach = !!session && (allowance.image || allowance.document)
  // Why a chosen file was refused (kind switched off, or a model without images).
  const [attachNote, setAttachNote] = useState<string | null>(null)
  // True while files are dragged over the footer, so the drop target can be seen.
  const [dragging, setDragging] = useState(false)
  const accept =
    allowance.image && allowance.document ? ACCEPT : allowance.image ? ACCEPT_IMAGES : ACCEPT_DOCUMENTS

  const addFiles = (files: File[]) => {
    setAttachNote(null)
    if (!canAttach || sending || files.length === 0) return
    const allowed: File[] = []
    for (const file of files) {
      const kind = classifyFile(file)
      if (kind === 'image' && !allowance.image) setAttachNote(allowance.imageReason)
      else if (kind === 'document' && !allowance.document) setAttachNote(allowance.documentReason)
      else allowed.push(file)
    }
    if (allowed.length > 0) attachments.add(allowed)
  }

  useEffect(() => {
    // One jump per frame at most. It only follows a reader who is at the bottom: scrolling
    // up to re-read stops it until they come back down.
    const frame = requestAnimationFrame(follow)
    return () => cancelAnimationFrame(frame)
  }, [messages, inflight, pendingUser, follow])

  useEffect(() => () => abortRef.current?.abort(), [])

  // Switching sessions must not inherit the previous thread's in-flight
  // turn, draft or error banner.
  useEffect(() => {
    abortRef.current?.abort()
    setInflight(null)
    setPendingUser(null)
    setError(null)
    setInput('')
    setSending(false)
    setAutoRepairId(null)
    setAttachNote(null)
    resume()
  }, [session?.id, resume])

  const send = async (followUp?: string) => {
    // A follow-up from generated UI carries no attachments and leaves the strip alone.
    const sendIds = followUp === undefined ? attachments.ids : []
    const content = (followUp ?? input).trim()
    if ((!content && sendIds.length === 0) || !workspaceId || !session || sending || readOnly) return
    // A message must not silently leave out an image that is still uploading.
    if (followUp === undefined && attachments.busy) return

    setSending(true)
    setError(null)
    resume()
    setPendingUser({
      content,
      files:
        followUp === undefined
          ? attachments.items.flatMap((item) => (item.chatFile ? [item.chatFile] : []))
          : [],
    })
    setInflight({
      content: '',
      reasoning: '',
      events: [],
      status: 'completed',
      usage: null,
      cost_usd: null,
      format: outputFormat,
    })
    if (followUp === undefined) setInput('')

    const controller = new AbortController()
    abortRef.current = controller

    // Coalesce streamed deltas into ~20 renders/second. One setState per token
    // on a long tool-heavy turn is what turns a fast model into a frozen tab.
    let pendingContent = ''
    let pendingReasoning = ''
    let flushTimer: number | null = null
    const flush = () => {
      if (flushTimer !== null) {
        window.clearTimeout(flushTimer)
        flushTimer = null
      }
      if (!pendingContent && !pendingReasoning) return
      const content = pendingContent
      const reasoning = pendingReasoning
      pendingContent = ''
      pendingReasoning = ''
      setInflight((current) =>
        current
          ? {
              ...current,
              content: current.content + content,
              reasoning: current.reasoning + reasoning,
            }
          : current
      )
    }
    const scheduleFlush = () => {
      if (flushTimer === null) flushTimer = window.setTimeout(flush, 50)
    }

    // The files are linked to the stored message once its `message` event arrives, but a
    // `sandbox_busy` refusal still unlinks them, so the strip is emptied only when the run
    // has really started (first token, reasoning or activity, or done).
    let messageSeen = false
    let stripCleared = false
    const clearStrip = () => {
      if (stripCleared || sendIds.length === 0) return
      stripCleared = true
      attachments.clear()
    }
    // A refused send keeps the strip so a retry reuses the ids, except when the ids cannot
    // work again: they are gone (`attachment_not_found`) or the message was stored with them.
    const fail = (key: string | null, fallback: string) => {
      const busy = key === 'sandbox_busy'
      setError((!busy && key ? knownProblem(new Error(key)) : null) ?? fallback)
      if (key === ATTACHMENT_NOT_FOUND || (messageSeen && !busy)) clearStrip()
    }

    try {
      let queued = false
      const leaveQueue = () => {
        if (!queued) return
        queued = false
        setInflight((current) => (current ? { ...current, queuedPosition: null } : current))
      }
      for await (const event of streamSessionChat(
        workspaceId,
        session.id,
        content,
        outputFormat,
        controller.signal,
        sendIds
      )) {
        if (event.type === 'message') {
          messageSeen = true
          setAutoRepairId(event.assistant_message_id)
        } else if (event.type === 'queued') {
          queued = true
          setInflight((current) =>
            current ? { ...current, queuedPosition: event.position } : current
          )
        } else if (event.type === 'token') {
          leaveQueue()
          clearStrip()
          pendingContent += event.delta
          scheduleFlush()
        } else if (event.type === 'content_reset') {
          // Text before a tool call was narration; the saved reply is only
          // the final step, so the live bubble drops it too.
          pendingContent = ''
          setInflight((current) => (current ? { ...current, content: '' } : current))
        } else if (event.type === 'attempt_reset') {
          // The model call failed and is retried; its partial output is not part of the reply.
          flush()
          setInflight((current) =>
            current
              ? {
                  ...current,
                  content: current.content.slice(0, event.contentLength),
                  reasoning: current.reasoning.slice(0, event.reasoningLength),
                }
              : current
          )
        } else if (event.type === 'reasoning') {
          leaveQueue()
          clearStrip()
          pendingReasoning += event.delta
          scheduleFlush()
        } else if (event.type === 'activity') {
          leaveQueue()
          clearStrip()
          flush()
          setInflight((current) =>
            current ? { ...current, events: [...current.events, event.payload] } : current
          )
        } else if (event.type === 'done') {
          clearStrip()
          flush()
          setInflight((current) =>
            current
              ? { ...current, status: event.status as RenderedAssistant['status'], usage: event.usage, cost_usd: event.cost_usd }
              : current
          )
        } else if (event.type === 'error') {
          flush()
          fail(event.code ?? event.detail, event.detail)
        }
      }
    } catch (caught) {
      if ((caught as Error).name === 'AbortError') {
        if (messageSeen) clearStrip()
      } else {
        fail(problemCode(caught), (caught as Error).message)
      }
    } finally {
      flush()
      setSending(false)
      abortRef.current = null
      // Wait for the persisted rows to be refetched before dropping the
      // in-flight copy, so the turn never renders twice.
      await Promise.resolve(onTurnEnded())
      setInflight(null)
      setPendingUser(null)
    }
  }

  const stop = () => abortRef.current?.abort()

  // Follow-ups come from buttons inside generated UI. The callback is stable so
  // memoised history rows do not re-render on every keystroke or token.
  const sendRef = useRef(send)
  useEffect(() => {
    sendRef.current = send
  })
  const followUp = useCallback((message: string) => void sendRef.current(message), [])
  const canFollowUp = !readOnly && !!session

  const totalCost = messages.reduce(
    (sum, message) => sum + (message.cost_usd ?? 0),
    0
  )

  return (
    <div className="flex h-full min-w-0 flex-1 flex-col">
      <header className="flex items-center justify-between border-b border-line px-4 py-2.5">
        <h2 className="truncate text-[14px] font-semibold text-ink">
          {session ? session.title : 'No session selected'}
        </h2>
        {totalCost > 0 && (
          <span className="font-mono text-[10.5px] text-ink-subtle">
            session · ${totalCost.toFixed(4)}
          </span>
        )}
      </header>

      <div
        ref={thread.ref}
        onScroll={thread.onScroll}
        data-testid="thread-scroll"
        className="flex-1 space-y-3 overflow-y-auto px-4 py-4"
      >
        {messages.length === 0 && !inflight && !pendingUser && (
          <p className="text-[13px] text-ink-subtle">
            {session ? 'Send a message to start this session.' : 'Pick an agent and a session.'}
          </p>
        )}
        {messages.map((message) =>
          message.role === 'user' ? (
            <UserTurn
              key={message.id}
              content={message.content}
              attachments={message.attachments}
              workspaceId={workspaceId}
              canSave={!readOnly}
            />
          ) : (
            <div key={message.id} className="flex justify-start gap-2">
              <Bot className="mt-1 h-4 w-4 shrink-0 text-ink-subtle" aria-hidden />
              <PersistedTurn
                message={message}
                onFollowUp={canFollowUp ? followUp : undefined}
                workspaceId={workspaceId}
                canRepair={!readOnly}
                autoRepair={message.id === autoRepairId}
                canSave={!readOnly}
              />
            </div>
          )
        )}
        {pendingUser && (
          <UserTurn
            content={pendingUser.content}
            attachments={pendingUser.files}
            workspaceId={workspaceId}
            canSave={!readOnly}
          />
        )}
        {inflight && (
          <div className="flex justify-start gap-2">
            <Bot className="mt-1 h-4 w-4 shrink-0 text-ink-subtle" aria-hidden />
            <AssistantTurn
              turn={inflight}
              streaming={sending}
              workspaceId={workspaceId}
              canSave={!readOnly}
            />
          </div>
        )}
        {error && (
          <p className="rounded-lg bg-status-error-soft px-3 py-2 text-[13px] text-status-error">
            {error}
          </p>
        )}
      </div>

      <footer
        className={cn(
          'border-t border-line p-3 transition-colors',
          dragging && 'bg-surface-muted outline-dashed outline-2 -outline-offset-4 outline-ring'
        )}
        data-dragging={dragging ? 'true' : undefined}
        onDragEnter={(event) => {
          if (canAttach && !sending && event.dataTransfer?.types?.includes('Files')) setDragging(true)
        }}
        onDragOver={(event) => {
          if (canAttach && event.dataTransfer?.types?.includes('Files')) event.preventDefault()
        }}
        onDragLeave={(event) => {
          // Moving between children fires dragleave on the footer too; only leaving it counts.
          if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false)
        }}
        onDrop={(event) => {
          setDragging(false)
          const files = Array.from(event.dataTransfer?.files ?? [])
          if (files.length === 0) return
          event.preventDefault()
          addFiles(files)
        }}
      >
        <ComposerAttachments
          items={attachments.items}
          onRemove={(key) => void attachments.remove(key)}
          disabled={sending}
        />
        <div className="flex items-end gap-2">
          <input
            ref={fileInputRef}
            type="file"
            multiple
            hidden
            accept={accept}
            data-testid="composer-file-input"
            onChange={(event) => {
              addFiles(Array.from(event.target.files ?? []))
              event.target.value = ''
            }}
          />
          <button
            type="button"
            aria-label="Attach files"
            title={
              canAttach
                ? 'Attach files'
                : !session
                  ? 'Select a session to attach files.'
                  : (allowance.reason ?? undefined)
            }
            disabled={!canAttach || sending}
            onClick={() => fileInputRef.current?.click()}
            className="rounded-lg border border-line p-2.5 text-ink-muted hover:bg-surface-muted hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
          >
            <Paperclip className="h-4 w-4" aria-hidden />
          </button>
          <textarea
            value={input}
            rows={2}
            disabled={!session || sending}
            onChange={(event) => setInput(event.target.value)}
            onPaste={(event) => {
              const files = Array.from(event.clipboardData?.files ?? [])
              if (files.length === 0) return
              // A pasted screenshot has no text; text pasted with a file keeps its default.
              if (!event.clipboardData?.getData?.('text/plain')) event.preventDefault()
              addFiles(files)
            }}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault()
                void send()
              }
            }}
            placeholder={
              readOnly
                ? (readOnlyMessage ?? 'Viewers can read but not chat.')
                : session
                  ? `Message ${session.title}…`
                  : 'Select a session to chat…'
            }
            className="flex-1 resize-none rounded-lg border border-line bg-surface px-3 py-2 text-[13px] text-ink placeholder:text-ink-subtle focus:outline-none focus:ring-2 focus:ring-ring disabled:opacity-60"
          />
          {sending ? (
            <button
              onClick={stop}
              className="flex items-center gap-1 rounded-lg border border-line px-3 py-2 text-[12.5px] text-ink-muted hover:bg-surface-muted hover:text-ink"
            >
              <Square className="h-3 w-3" aria-hidden /> Stop
            </button>
          ) : (
            <button
              onClick={() => void send()}
              disabled={
                readOnly ||
                (!input.trim() && attachments.ids.length === 0) ||
                !session ||
                attachments.busy
              }
              className="flex items-center gap-1 rounded-lg bg-primary px-3 py-2 text-[12.5px] text-primary-fg disabled:opacity-50"
            >
              <Send className="h-3 w-3" aria-hidden /> Send
            </button>
          )}
        </div>
        {/* Always in the page so a screen reader announces the text when it appears. */}
        <p aria-live="polite" className="mt-1 text-[11px] text-ink-muted empty:mt-0">
          {session && (attachNote || (!canAttach && allowance.reason))
            ? (attachNote ?? allowance.reason)
            : null}
        </p>
        <div className="mt-2">
          <OutputFormatSelector
            value={outputFormat}
            available={availableFormats}
            capabilities={capabilities}
            disabled={sending || readOnly}
            onChange={onOutputFormatChange}
          />
        </div>
      </footer>
    </div>
  )
}

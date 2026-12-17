import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  getAgent,
  listAgents,
  type AgentCapabilities,
  type AgentFiles,
  type AgentListItem,
  type OutputFormat,
} from '../api/agents'
import { availableFormats, DEFAULT_OUTPUT_FORMAT, preferredFormat, reconcileFormat } from '../lib/outputFormat'
import { listWorkspaces } from '../api/workspaces'
import { Spinner } from '../components/ui/Feedback'
import { showDemoLock, useDemo, useRecordedDemo } from '../components/demo/DemoAccess'
import {
  createSession,
  deleteSession,
  getSession,
  listSessions,
  renameSession,
  type PlaygroundMessage,
  type PlaygroundSession,
} from '../api/playground'
import AgentPane from '../components/playground/AgentPane'
import SessionPane from '../components/playground/SessionPane'
import ThreadPane from '../components/playground/ThreadPane'

const QUICK_ANSWERS = 'Quick Answers'

export default function PlaygroundPage() {
  const demo = useDemo()
  const recorded = Boolean(useRecordedDemo())
  const isDemo = Boolean(demo && demo.demo_live)
  const [searchParams, setSearchParams] = useSearchParams()
  const [workspaceId, setWorkspaceId] = useState<string | null>(null)
  const [role, setRole] = useState<string>('viewer')
  const [agents, setAgents] = useState<AgentListItem[]>([])
  const [sessions, setSessions] = useState<PlaygroundSession[]>([])
  const [sampleSessions, setSampleSessions] = useState<PlaygroundSession[]>([])
  const [messages, setMessages] = useState<PlaygroundMessage[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [capabilities, setCapabilities] = useState<AgentCapabilities | null>(null)
  const [agentFiles, setAgentFiles] = useState<AgentFiles | null>(null)
  const [outputFormat, setOutputFormat] = useState<OutputFormat>(DEFAULT_OUTPUT_FORMAT)

  const agentId = searchParams.get('agent')
  const sessionId = searchParams.get('session')

  useEffect(() => {
    listWorkspaces()
      .then((workspaces) => {
        if (workspaces.length > 0) {
          setWorkspaceId(workspaces[0].id)
          setRole(workspaces[0].role ?? 'viewer')
        }
      })
      .catch(() => setError('Could not load workspaces.'))
  }, [])

  const readOnly = role === 'viewer' || recorded

  useEffect(() => {
    if (!workspaceId) return
    listAgents(workspaceId)
      .then((rows) => {
        setAgents(rows)
        setLoading(false)
        if (rows.length > 0 && !searchParams.get('agent')) {
          const quickAnswers = isDemo ? rows.find((agent) => agent.name === QUICK_ANSWERS) : undefined
          setSearchParams({ agent: (quickAnswers ?? rows[0]).id }, { replace: true })
        }
      })
      .catch(() => {
        setError('Could not load agents.')
        setLoading(false)
      })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspaceId, isDemo])

  const refreshSessions = useCallback(
    (targetAgent: string) => {
      if (!workspaceId) return
      listSessions(workspaceId, targetAgent)
        .then(setSessions)
        .catch(() => setError('Could not load sessions.'))
    },
    [workspaceId]
  )

  useEffect(() => {
    if (workspaceId && agentId) refreshSessions(agentId)
  }, [workspaceId, agentId, refreshSessions])

  useEffect(() => {
    if (!workspaceId || !recorded) return
    listSessions(workspaceId)
      .then((rows) => setSampleSessions(rows))
      .catch(() => {})
  }, [workspaceId, recorded])

  // In the recorded demo, open the first recorded example for the selected agent.
  useEffect(() => {
    if (!recorded || !workspaceId || !agentId || sampleSessions.length === 0) return
    const forAgent = sampleSessions.filter((sample) => sample.agent_id === agentId)
    if (forAgent.length > 0 && !forAgent.some((sample) => sample.id === sessionId)) {
      setSearchParams({ agent: agentId, session: forAgent[0].id }, { replace: true })
    }
  }, [recorded, workspaceId, agentId, sessionId, sampleSessions, setSearchParams])

  // Eligibility follows the agent's current model. Re-read on every agent
  // switch; while loading (or on failure) only Markdown is offered. Each
  // agent starts on OpenUI when its model supports it; the toggle still
  // switches to Markdown for the rest of the visit.
  useEffect(() => {
    if (!workspaceId || !agentId) return
    let cancelled = false
    getAgent(workspaceId, agentId)
      .then((agent) => {
        if (cancelled) return
        setCapabilities(agent.capabilities)
        setAgentFiles(agent.files ?? null)
        const quickAnswers = isDemo && agent.name === QUICK_ANSWERS
        setOutputFormat(quickAnswers || recorded ? DEFAULT_OUTPUT_FORMAT : preferredFormat(availableFormats(agent.capabilities)))
      })
      .catch(() => {
        if (!cancelled) {
          setCapabilities(null)
          setAgentFiles(null)
        }
      })
    return () => {
      cancelled = true
      setCapabilities(null)
      setAgentFiles(null)
    }
  }, [workspaceId, agentId, isDemo, recorded])

  // A model without OpenUI falls back to Markdown.
  useEffect(() => {
    if (capabilities && !availableFormats(capabilities).includes(outputFormat)) {
      setOutputFormat(DEFAULT_OUTPUT_FORMAT)
    }
  }, [capabilities, outputFormat])

  useEffect(() => {
    if (!workspaceId || !sessionId) {
      setMessages([])
      return
    }
    setBusy(true)
    getSession(workspaceId, sessionId)
      .then((detail) => setMessages(detail.messages))
      .catch(() => setError('Could not load the session.'))
      .finally(() => setBusy(false))
  }, [workspaceId, sessionId])

  const selectedAgent = agents.find((agent) => agent.id === agentId) ?? null
  const activeSession = sessions.find((session) => session.id === sessionId) ?? null
  const formats = availableFormats(capabilities)
  const effectiveFormat = reconcileFormat(outputFormat, formats)

  const handleTurnEnded = useCallback(async () => {
    const jobs: Promise<void>[] = []
    if (workspaceId && agentId) {
      jobs.push(
        listSessions(workspaceId, agentId)
          .then(setSessions)
          .catch(() => {})
      )
    }
    if (workspaceId && sessionId) {
      jobs.push(
        getSession(workspaceId, sessionId)
          .then((detail) => setMessages(detail.messages))
          .catch(() => {})
      )
    }
    await Promise.all(jobs)
  }, [workspaceId, agentId, sessionId, refreshSessions])

  const handleCreate = async () => {
    if (recorded) return showDemoLock()
    if (!workspaceId || !agentId) return
    setBusy(true)
    setError(null)
    try {
      const session = await createSession(workspaceId, agentId)
      setSessions((current) => [session, ...current])
      setSearchParams({ agent: agentId, session: session.id })
    } catch {
      setError('Could not create the session.')
    } finally {
      setBusy(false)
    }
  }

  const handleRename = async (id: string, title: string) => {
    if (recorded) return showDemoLock()
    if (!workspaceId) return
    try {
      const updated = await renameSession(workspaceId, id, title)
      setSessions((current) =>
        current.map((session) => (session.id === id ? updated : session))
      )
    } catch {
      setError('Could not rename the session.')
    }
  }

  const handleDelete = async (id: string) => {
    if (recorded) return showDemoLock()
    if (!workspaceId) return
    try {
      await deleteSession(workspaceId, id)
      setSessions((current) => current.filter((session) => session.id !== id))
      if (sessionId === id) setSearchParams({ agent: agentId ?? '' })
    } catch {
      setError('Could not delete the session.')
    }
  }

  if (loading) {
    return (
      <div className="flex h-full items-center justify-center">
        <Spinner className="w-6 h-6" />
      </div>
    )
  }

  return (
    <div className="flex h-full min-h-0">
      <AgentPane
        agents={agents}
        selectedId={agentId}
        onSelect={(id) => setSearchParams({ agent: id })}
      />
      <SessionPane
        agentName={selectedAgent?.name ?? ''}
        sessions={sessions}
        selectedId={sessionId}
        busy={busy}
        readOnly={readOnly}
        onSelect={(id) => agentId && setSearchParams({ agent: agentId, session: id })}
        onCreate={() => void handleCreate()}
        onRename={(id, title) => void handleRename(id, title)}
        onDelete={(id) => void handleDelete(id)}
      />
      <div className="flex min-w-0 flex-1 flex-col">
        {error && (
          <p className="rounded-lg bg-status-error-soft px-3 py-2 m-3 text-[13px] text-status-error">
            {error}
          </p>
        )}
        {recorded && (
          <div className="flex flex-wrap items-center gap-2 border-b border-line bg-surface-muted px-4 py-2 text-xs text-ink-muted">
            <span className="font-medium text-ink">Recorded examples</span>
            <span>Read-only · live chat requires signing in.</span>
            {sampleSessions.map((sample) => (
              <button
                key={sample.id}
                onClick={() => setSearchParams({ agent: sample.agent_id, session: sample.id })}
                className={`rounded-md border border-line px-2 py-1 transition-colors ${
                  sample.id === sessionId ? 'bg-surface text-ink' : 'hover:bg-surface hover:text-ink'
                }`}
              >
                {sample.title}
              </button>
            ))}
          </div>
        )}
        <ThreadPane
          workspaceId={workspaceId}
          session={activeSession}
          messages={messages}
          readOnly={readOnly}
          readOnlyMessage={recorded ? 'Recorded examples are read-only. Sign in to chat live.' : undefined}
          outputFormat={effectiveFormat}
          availableFormats={formats}
          capabilities={capabilities}
          agentFiles={agentFiles}
          onOutputFormatChange={setOutputFormat}
          onTurnEnded={handleTurnEnded}
        />
      </div>
    </div>
  )
}

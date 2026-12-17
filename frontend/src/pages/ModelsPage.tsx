import { showDemoLock, useDemo, useRecordedDemo } from '../components/demo/DemoAccess'
import { useCallback, useEffect, useState } from 'react'
import { Cpu, Pencil, Plus, Trash2 } from 'lucide-react'
import { listWorkspaces } from '../api/workspaces'
import { deleteProvider, listProviders, type Provider } from '../api/llmProviders'
import Button from '../components/ui/Button'
import Badge from '../components/ui/Badge'
import { EmptyState, Spinner } from '../components/ui/Feedback'
import ProviderForm from '../components/models/ProviderForm'
import { requestErrorMessage } from '../components/models/useProviderTest'
import { toast } from '../lib/toast'
import { cn } from '../lib/utils'

const PROVIDER_LABELS: Record<string, string> = {
  openai: 'OpenAI',
  anthropic: 'Anthropic',
  gemini: 'Google Gemini',
  custom: 'Custom',
  openrouter: 'OpenRouter',
}

const MAX_CHIPS = 8

export default function ModelsPage() {
  const demo = useDemo()
  const recorded = useRecordedDemo()
  const [workspaceId, setWorkspaceId] = useState<string | null>(null)
  const [providers, setProviders] = useState<Provider[]>([])
  const [loading, setLoading] = useState(true)
  const [form, setForm] = useState<{ provider: Provider | null } | null>(null)
  const [busyId, setBusyId] = useState<string | null>(null)

  const refresh = useCallback(async (id: string) => {
    setProviders(await listProviders(id))
  }, [])

  useEffect(() => {
    listWorkspaces()
      .then(async (workspaces) => {
        if (!workspaces?.length) return
        setWorkspaceId(workspaces[0].id)
        await refresh(workspaces[0].id)
      })
      .catch(() => {})
      .finally(() => setLoading(false))
  }, [refresh])

  async function remove(provider: Provider) {
    if (!workspaceId) return
    if (!window.confirm(`Delete connection "${provider.name}" and its ${provider.models.length} model(s)?`)) return
    setBusyId(provider.id)
    try {
      await deleteProvider(workspaceId, provider.id)
      toast.success('Connection deleted', provider.name)
      await refresh(workspaceId)
    } catch (error) {
      toast.error('Could not delete', requestErrorMessage(error))
    } finally {
      setBusyId(null)
    }
  }

  return (
    <div className="max-w-4xl mx-auto p-6">
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-xl font-semibold text-ink">Models</h1>
          <p className="text-sm text-ink-muted mt-1">
            Provider connections and the models agents can run on.
          </p>
        </div>
        <Button onClick={() => {
          if (recorded) return void showDemoLock()
          if (demo && providers.length >= 4) {
            toast.info('Demo limit reached', 'This workspace can hold four model connections.')
            return
          }
          setForm({ provider: null })
        }} disabled={!workspaceId}>
          <Plus className="w-4 h-4" aria-hidden /> Add connection
        </Button>
      </div>

      {loading ? (
        <div className="flex justify-center py-16">
          <Spinner className="w-6 h-6" />
        </div>
      ) : providers.length === 0 ? (
        <EmptyState
          icon={Cpu}
          title="No connections yet"
          description="Add a provider connection with its models, test it, and agents can use them."
        />
      ) : (
        <div className="space-y-3">
          {providers.map((p) => (
            <div key={p.id} className="rounded-xl border border-line bg-surface p-4">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-sm font-semibold text-ink truncate">{p.name}</h2>
                    <Badge variant="outline">{PROVIDER_LABELS[p.provider] ?? p.provider}</Badge>
                    <Badge tone={p.status === 'verified' ? 'success' : p.status === 'recorded' ? 'neutral' : 'warning'} size="sm" dot>
                      {p.status === 'verified' ? 'Verified' : p.status === 'recorded' ? 'Recorded example' : 'Connection not confirmed'}
                    </Badge>
                  </div>
                  <p className="mt-1 text-xs text-ink-muted">
                    {p.models.length} model{p.models.length === 1 ? '' : 's'}
                    {p.base_url ? ` · ${p.base_url}` : ''}
                  </p>
                  {p.last_error && <p className="mt-1 text-xs text-status-error">{p.last_error}</p>}
                </div>
                <div className="flex items-center gap-1 shrink-0">
                  <Button variant="ghost" size="sm" aria-label={`${recorded || demo?.demo_locked_ids?.includes(p.id) ? 'View' : 'Edit'} ${p.name}`} onClick={() => setForm({ provider: p })}>
                    <Pencil className="w-3.5 h-3.5" aria-hidden /> {recorded || demo?.demo_locked_ids?.includes(p.id) ? 'View' : 'Edit'}
                  </Button>
                  <Button variant="destructive" size="sm" aria-label={`Delete ${p.name}`} loading={busyId === p.id} onClick={() => recorded || demo?.demo_locked_ids?.includes(p.id) ? showDemoLock() : void remove(p)}>
                    <Trash2 className="w-3.5 h-3.5" aria-hidden /> Delete
                  </Button>
                </div>
              </div>
              <div className="mt-3 flex flex-wrap gap-2">
                {p.models.slice(0, MAX_CHIPS).map((m) => (
                  <span
                    key={m.id}
                    title={m.last_error ?? undefined}
                    className={cn(
                      'inline-flex items-center gap-1.5 rounded-lg border border-line bg-surface-muted px-2 py-1 text-xs text-ink'
                    )}
                  >
                    {m.name}
                    <span className={m.status === 'verified' ? 'text-status-success' : m.status === 'retired' || m.status === 'recorded' ? 'text-ink-subtle' : 'text-status-error'}>
                      {m.status === 'verified' ? 'available' : m.status === 'retired' ? 'retired' : m.status === 'recorded' ? 'display only' : 'failed'}
                    </span>
                  </span>
                ))}
                {p.models.length > MAX_CHIPS && (
                  <span className="inline-flex items-center rounded-lg border border-line bg-surface-muted px-2 py-1 text-xs text-ink">
                    +{p.models.length - MAX_CHIPS} more
                  </span>
                )}
              </div>
            </div>
          ))}
        </div>
      )}

      {form && workspaceId && (
        <ProviderForm
          // Remount per target so a stale draft never carries over.
          key={form.provider?.id ?? 'new'}
          workspaceId={workspaceId}
          provider={form.provider}
          onClose={() => setForm(null)}
          onSynced={() => void refresh(workspaceId)}
          onSaved={() => {
            setForm(null)
            void refresh(workspaceId)
          }}
        />
      )}
    </div>
  )
}

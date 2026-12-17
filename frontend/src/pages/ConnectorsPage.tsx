import { showDemoLock, useDemo, useRecordedDemo } from '../components/demo/DemoAccess'
import { useEffect, useState } from 'react'
import { Plug, Plus, RefreshCw, Search, Trash2 } from 'lucide-react'
import { listWorkspaces } from '../api/workspaces'
import {
  createConnector,
  deleteConnector,
  disconnectConnectorSignIn,
  listCatalog,
  listConnectors,
  testConnector,
  updateConnector,
  type CatalogEntry,
  type Connector,
} from '../api/connectors'
import Button from '../components/ui/Button'
import { Input, Label, Select } from '../components/ui/Field'
import { Spinner, EmptyState } from '../components/ui/Feedback'
import { StatusBadge } from '../components/ui/Badge'
import { cn } from '../lib/utils'
import { toast } from '../lib/toast'
import WebSearchKeys from '../components/agents/WebSearchKeys'
import CustomMCPDialog from '../components/connectors/CustomMCPDialog'
import { Tabs } from '../components/ui/Tabs'

function axiosDetail(error: unknown): string | null {
  if (!error || typeof error !== 'object' || !('response' in error)) return null
  const response = (error as { response?: { data?: unknown } }).response
  if (!response || typeof response !== 'object' || !('data' in response)) return null
  const data = response.data
  if (!data || typeof data !== 'object' || !('detail' in data)) return null
  const detail = (data as { detail: unknown }).detail
  if (typeof detail === 'string') return detail
  // A 422 names the offending field in a list rather than a string.
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0]
    if (first && typeof first === 'object' && 'msg' in first && typeof first.msg === 'string') {
      return first.msg
    }
  }
  return null
}

const FIELD_LABELS: Record<string, string> = {
  database: 'Database name',
  path: 'Directory path',
}

export default function ConnectorsPage() {
  const demo = useDemo()
  const recorded = useRecordedDemo()
  const [tab, setTab] = useState('library')
  const [query, setQuery] = useState('')
  const [custom, setCustom] = useState<Connector | null | undefined>(undefined)
  const [workspaceId, setWorkspaceId] = useState<string | null>(null)
  const [catalog, setCatalog] = useState<CatalogEntry[]>([])
  const [connectors, setConnectors] = useState<Connector[]>([])
  const [loading, setLoading] = useState(true)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [showForm, setShowForm] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [entryId, setEntryId] = useState('')
  const [name, setName] = useState('')
  const [secret, setSecret] = useState('')
  const [config, setConfig] = useState<Record<string, string>>({})
  const [formError, setFormError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    listWorkspaces()
      .then(async (workspaces) => {
        if (!workspaces?.length) return
        const id = workspaces[0].id
        setWorkspaceId(id)
        const [entries, instances] = await Promise.all([listCatalog(id), listConnectors(id)])
        setCatalog(entries)
        setConnectors(instances)
        // OAuth entries are offered but cannot be saved, so the form opens on one that can.
        setEntryId(entries.find((entry) => entry.auth_type !== 'oauth')?.id ?? '')
      })
      .catch(() => {})
      .finally(() => setLoading(false))
  }, [])

  const entry = catalog.find((item) => item.id === entryId) ?? null

  const openNew = () => {
    if (recorded) return void showDemoLock()
    setEditingId(null)
    setName('')
    setSecret('')
    setConfig({})
    setFormError(null)
    setShowForm(true)
  }

  const openExisting = (connector: Connector) => {
    if (connector.connector_type === 'custom_mcp') {
      setCustom(connector)
      return
    }
    setEditingId(connector.id)
    setEntryId(connector.connector_type)
    setName(connector.name)
    setSecret('')
    setConfig(
      Object.fromEntries(Object.entries(connector.config).map(([key, value]) => [key, String(value)]))
    )
    setFormError(connector.last_error)
    setShowForm(true)
  }

  const replace = (saved: Connector) => {
    setConnectors((current) => {
      const index = current.findIndex((item) => item.id === saved.id)
      if (index < 0) return [saved, ...current]
      const next = [...current]
      next[index] = saved
      return next
    })
  }

  const handleSave = async () => {
    if (recorded) return void showDemoLock()
    if (demo && entry?.transport === "stdio") return void showDemoLock()
    if (!workspaceId || !entry) return
    setSaving(true)
    setFormError(null)
    try {
      const saved = editingId
        ? await updateConnector(workspaceId, editingId, {
            name: name.trim(),
            auth_secret: secret,
            config,
          })
        : await createConnector(workspaceId, {
            connector_type: entry.id,
            name: name.trim(),
            auth_secret: secret,
            config,
          })
      replace(saved)
      setSecret('')
      setShowForm(false)
      toast.success(editingId ? 'Connector saved' : 'Connector created', saved.name)
    } catch (error: unknown) {
      const detail = axiosDetail(error) || 'The connector could not be saved'
      setFormError(detail)
      toast.error('Could not save the connector', detail)
    } finally {
      setSaving(false)
    }
  }

  const handleTest = async (connector: Connector) => {
    if (recorded) return void showDemoLock()
    if (!workspaceId) return
    setBusyId(connector.id)
    try {
      const tested = await testConnector(workspaceId, connector.id)
      replace(tested)
      if (tested.status === 'error') {
        toast.error(`${tested.name} test failed`, tested.last_error || undefined)
      } else {
        const count = tested.tools.length
        toast.success(`${tested.name} tested`, `${count} ${count === 1 ? 'tool' : 'tools'} found`)
      }
    } catch (error: unknown) {
      const detail = axiosDetail(error) || 'The test could not run'
      if (connector.auth_type !== 'oauth') {
        setConnectors((current) =>
          current.map((item) =>
            item.id === connector.id ? { ...item, status: 'error', last_error: detail } : item
          )
        )
      }
      toast.error(`${connector.name} test failed`, detail)
    } finally {
      setBusyId(null)
    }
  }

  const handleDelete = async (connector: Connector) => {
    if (recorded) return void showDemoLock()
    if (!workspaceId) return
    try {
      await deleteConnector(workspaceId, connector.id)
      setConnectors((current) => current.filter((item) => item.id !== connector.id))
      if (editingId === connector.id) setShowForm(false)
      toast.success('Connector deleted', connector.name)
    } catch (error: unknown) {
      const detail = axiosDetail(error) || 'Could not delete connector'
      setConnectors((current) =>
        current.map((item) =>
          item.id === connector.id ? { ...item, status: 'error', last_error: detail } : item
        )
      )
      toast.error('Could not delete the connector', detail)
    }
  }

  const handleDisconnect = async (connector: Connector) => {
    if (recorded) return void showDemoLock()
    if (!workspaceId) return
    setBusyId(connector.id)
    try {
      const result = await disconnectConnectorSignIn(workspaceId, connector.id)
      replace({ ...connector, oauth_connected: false, tools: [] })
      if (result.revoked) toast.success('Account disconnected', connector.name)
      else toast.success('Account disconnected locally', 'Provider token revocation was unavailable.')
    } catch (error) {
      toast.error('Could not disconnect the account', axiosDetail(error) ?? undefined)
    } finally {
      setBusyId(null)
    }
  }

  if (loading || !workspaceId) {
    return (
      <div className="flex items-center justify-center h-full">
        <Spinner className="w-6 h-6" />
      </div>
    )
  }

  const usable = catalog.filter((item) => item.auth_type !== 'oauth')
  const customTab = tab === 'custom'
  const tabConnectors = connectors.filter((item) => (item.connector_type === 'custom_mcp') === customTab)
  const visible = tabConnectors.filter((item) =>
    `${item.name} ${item.config.description ?? ''}`.toLowerCase().includes(query.trim().toLowerCase()),
  )

  return (
    <div className="max-w-5xl mx-auto px-4 py-7 sm:px-8 sm:py-10">
      <div className="mb-6">
        <div>
          <h1 className="text-2xl font-semibold text-ink tracking-tight leading-tight">Connectors</h1>
          <p className="mt-1 text-sm text-ink-muted">
            Connect MCP servers and test the tools your agents can use.
          </p>
        </div>
      </div>

      <Tabs
        tabs={[{ id: 'library', label: 'Library' }, { id: 'custom', label: 'Custom' }]}
        active={tab}
        onChange={(next) => { setTab(next); setQuery(''); setShowForm(false) }}
      />

      <div className="mt-5 mb-4 flex flex-wrap justify-between gap-3">
        {customTab ? (
          <div className="relative w-full max-w-xs">
            <Search className="pointer-events-none absolute left-3 top-2.5 size-4 text-ink-subtle" aria-hidden />
            <Input type="search" className="pl-9" aria-label="Search custom connectors"
              placeholder="Search connectors" value={query} onChange={(event) => setQuery(event.target.value)} />
          </div>
        ) : <h2 className="self-center text-sm font-semibold text-ink">Workspace connectors</h2>}
        {(!customTab || tabConnectors.length > 0) && (
          <Button disabled={!customTab && usable.length === 0}
            onClick={customTab ? () => recorded ? showDemoLock() : setCustom(null) : openNew}>
            <Plus className="w-4 h-4" aria-hidden /> {customTab ? 'Add custom MCP' : 'Add connector'}
          </Button>
        )}
      </div>

      {custom !== undefined && (
        <CustomMCPDialog
          workspaceId={workspaceId} connector={custom} onSave={replace} onClose={() => setCustom(undefined)}
        />
      )}

      {showForm && entry && (
        <div className="mb-8 rounded-xl border border-line bg-surface p-5">
          <form onSubmit={(event) => {
            event.preventDefault()
            void handleSave()
          }}>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <Label required>Connector</Label>
                <Select
                  value={entryId}
                  disabled={editingId !== null}
                  onChange={(event) => {
                    const selected = usable.find((item) => item.id === event.target.value)
                    if (demo && selected?.transport === 'stdio') return void showDemoLock()
                    setEntryId(event.target.value)
                    setConfig({})
                    setSecret('')
                  }}
                >
                  {usable.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.display_name}{demo && item.transport === 'stdio' ? ' (sign in required)' : ''}
                    </option>
                  ))}
                </Select>
              </div>
              <div>
                <Label required>Name</Label>
                <Input
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  required
                />
              </div>
              {entry.secret_label && (
                <div className="sm:col-span-2">
                  <Label required={!editingId}>
                    {entry.secret_label} {editingId ? '(blank keeps the saved secret)' : ''}
                  </Label>
                  <Input
                    type="password"
                    value={secret}
                    onChange={(event) => setSecret(event.target.value)}
                    required={!editingId}
                    autoComplete="off"
                  />
                </div>
              )}
              {entry.config_fields.map((field) => (
                <div key={field}>
                  <Label required>{FIELD_LABELS[field] ?? field}</Label>
                  <Input
                    value={config[field] ?? ''}
                    onChange={(event) =>
                      setConfig((current) => ({ ...current, [field]: event.target.value }))
                    }
                    required
                  />
                </div>
              ))}
            </div>
            <p className="text-xs text-ink-muted">{entry.description}</p>
            {formError && (
              <p className="mt-2 text-xs text-status-error whitespace-pre-wrap">{formError}</p>
            )}
            <div className="flex items-center gap-2">
              <Button type="submit" disabled={saving} className="w-full sm:w-auto">
                {saving ? 'Saving…' : editingId ? 'Save' : 'Add connector'}
              </Button>
              <Button variant="ghost" size="sm" onClick={() => setShowForm(false)}>
                Cancel
              </Button>
            </div>
          </form>
        </div>
      )}

      {visible.length === 0 ? (
        <div className="bg-surface border border-line rounded-xl">
          <EmptyState
            icon={Plug}
            title={tabConnectors.length > 0 ? 'No matching connectors' :
              customTab ? 'Add your first custom MCP' : 'No connectors yet'}
            description={tabConnectors.length > 0 ? 'Try another name or description.' :
              customTab ? 'Connect your own MCP server to use its tools in agents and Playground chats.' :
                'Add one from the catalog and test it to see the tools it exposes.'}
            className={customTab && !tabConnectors.length ? 'pb-5' : undefined}
          />
          {customTab && !tabConnectors.length && (
            <div className="flex justify-center pb-10">
              <Button onClick={() => recorded ? showDemoLock() : setCustom(null)}>
                <Plus className="size-4" aria-hidden /> Add custom MCP
              </Button>
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-3">
          {visible.map((connector) => (
            <div key={connector.id} className="bg-surface rounded-xl border border-line p-4">
              <div className="flex items-start justify-between gap-3">
                <button onClick={() => openExisting(connector)} className="text-left">
                  <div className="text-sm font-medium text-ink">{connector.name}</div>
                  <div className="text-xs text-ink-muted mt-1">
                    {customTab ? 'Streamable HTTP' : connector.display_name} · {' '}
                    {connector.auth_type === 'oauth' ? (connector.oauth_connected ? 'Signed in' : 'OAuth sign-in required') :
                      connector.auth_type === 'api_key' ? 'API key' :
                        connector.auth_type === 'none' ? 'No authentication' : 'Connection string'}
                  </div>
                </button>
                <div className="flex flex-wrap items-center justify-end gap-2">
                  {connector.auth_type === 'oauth' && (
                    <Button size="sm" variant="ghost" disabled={busyId === connector.id}
                      onClick={() => recorded ? showDemoLock() : connector.oauth_connected ? void handleDisconnect(connector) : setCustom(connector)}>
                      {connector.oauth_connected ? 'Disconnect account' : 'Sign in'}
                    </Button>
                  )}
                  <StatusBadge status={connector.status} size="sm" />
                  {(connector.auth_type !== 'oauth' || connector.oauth_connected) && <button
                    onClick={() => void handleTest(connector)}
                    disabled={busyId === connector.id}
                    aria-label={`Test ${connector.name}`}
                    title={connector.last_tested_at ? 'Re-test connection' : 'Test connection'}
                    className="rounded-md p-1.5 text-ink-subtle transition-colors disabled:opacity-40 hover:bg-surface-muted hover:text-ink"
                  >
                    <RefreshCw className={`w-4 h-4 ${busyId === connector.id ? 'animate-spin' : ''}`} aria-hidden />
                  </button>}
                  <button
                    onClick={() => void handleDelete(connector)}
                    title="Remove"
                    aria-label={`Remove ${connector.name}`}
                    className="rounded-md p-1.5 text-ink-subtle transition-colors hover:bg-status-error-soft hover:text-status-error"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>
              </div>

              {customTab && connector.config.description && (
                <p className="mt-3 break-words text-sm text-ink-muted">{connector.config.description}</p>
              )}
              {customTab && connector.config.use_in_chats && (
                <p className="mt-2 text-xs text-ink-subtle">Used in my Playground chats</p>
              )}
              {connector.tools.length > 0 ? (
                <div className="mt-3 flex flex-wrap gap-1.5">
                  {connector.tools.map((tool) => (
                    <span
                      key={tool}
                      className="rounded-md border border-line bg-surface-muted px-2 py-0.5 font-mono text-[11px] text-ink-muted"
                    >
                      {tool}
                    </span>
                  ))}
                </div>
              ) : (
                <p className="mt-3 text-xs text-ink-subtle">
                  {connector.auth_type === 'oauth' && !connector.oauth_connected
                    ? 'Sign in to discover and use your tools.'
                    : connector.status === 'pending'
                      ? 'No tools recorded — run a test.'
                      : 'The last test found no tools.'}
                </p>
              )}

              {connector.last_error && (
                <p className="mt-3 text-xs text-status-error">{connector.last_error}</p>
              )}
            </div>
          ))}
        </div>
      )}

      {!customTab && (<>
        <WebSearchKeys workspaceId={workspaceId} />

        <div className="mt-10">
          <h2 className="text-[13px] font-semibold text-ink mb-3">Catalog</h2>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            {catalog.map((item) => (
              <div
                key={item.id}
                className={cn(
                  'bg-surface rounded-lg border border-line p-3',
                  item.auth_type === 'oauth' ? 'opacity-60' : '',
                )}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-sm text-ink">{item.display_name}</span>
                  <span className="font-mono text-[10px] uppercase tracking-wide text-ink-subtle">
                    {item.transport === 'stdio' ? 'Local' : 'URL'}
                  </span>
                </div>
                <p className="text-xs text-ink-muted mt-1">{item.description}</p>
                {item.auth_type === 'oauth' && (
                  <p className="text-[11px] font-mono text-[11px] uppercase tracking-wide text-status-warning mt-1">
                    OAuth — not yet supported
                  </p>
                )}
              </div>
            ))}
          </div>
        </div>
      </>)}
    </div>
  )
}

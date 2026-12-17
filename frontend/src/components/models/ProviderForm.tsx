import { DemoReadOnly, showDemoLock, useDemo, useRecordedDemo } from '../demo/DemoAccess'
import { useCallback, useEffect, useRef, useState } from 'react'
import { Plus } from 'lucide-react'
import Button from '../ui/Button'
import { HelperText, Input, Label, Select } from '../ui/Field'
import { cn } from '../../lib/utils'
import { toast } from '../../lib/toast'
import { lookupContextWindow, type LlmProvider } from '../../api/llmProfiles'
import {
  syncProvider,
  testProvider,
  type ModelInput,
  type Provider,
  type ReasoningLevelRow,
} from '../../api/llmProviders'
import ModelRow, { type ModelDraft, type ModelField } from './ModelRow'
import { applyFieldEdit, applyInputsEdit, applyLevelsEdit } from './applyFieldEdit'
import { requestErrorMessage, useProviderTest } from './useProviderTest'

const PROVIDERS: { value: LlmProvider; label: string }[] = [
  { value: 'openai', label: 'OpenAI' },
  { value: 'anthropic', label: 'Anthropic' },
  { value: 'gemini', label: 'Google Gemini' },
  { value: 'openrouter', label: 'OpenRouter' },
  { value: 'custom', label: 'Custom (OpenAI-compatible)' },
]

const ALL_FAILED_CONFIRM =
  'No model is usable yet. Save anyway and come back to update this connection later?'

const SYNC_CONFIRM =
  'Syncing reloads models from the provider. Your unsaved changes to models will be lost. Sync anyway?'

let keyCounter = 0
function emptyModel(): ModelDraft {
  keyCounter += 1
  return {
    key: `new-${keyCounter}`,
    id: null,
    model_id: '',
    name: '',
    context_window: '',
    compaction_at_tokens: '',
    max_output_tokens: '',
    input_price_per_million: '',
    output_price_per_million: '',
    cache_price_per_million: '',
    input_image: false,
    reasoning_levels: null,
  }
}

function draftsFrom(provider: Provider): ModelDraft[] {
  return provider.models.map((m) => ({
    key: m.id,
    id: m.id,
    model_id: m.model_id,
    name: m.name,
    context_window: String(m.context_window),
    compaction_at_tokens: String(m.compaction_at_tokens),
    max_output_tokens: m.max_output_tokens == null ? '' : String(m.max_output_tokens),
    input_price_per_million: String(m.input_price_per_million),
    output_price_per_million: String(m.output_price_per_million),
    cache_price_per_million: String(m.cache_price_per_million),
    savedStatus: m.status,
    savedError: m.last_error,
    sources: m.sources ?? {},
    default_window: m.default_window ?? false,
    input_image: (m.input_modalities ?? []).includes('image'),
    inputs_unconfirmed: m.inputs_unconfirmed ?? false,
    reasoning_levels: m.reasoning_levels ?? null,
  }))
}

/** Custom and OpenRouter connections list their models by hand (by model ID). */
const manualRows = (kind: LlmProvider): boolean => kind === 'custom' || kind === 'openrouter'

const optionalInt = (value: string): number | null => (value.trim() ? Number(value) : null)
const price = (value: string): number => (value.trim() ? Number(value) : 0)
const unconfirmedNote = (count: number): string => (count ? `, ${count} with inputs not confirmed` : '')

interface ProviderFormProps {
  workspaceId: string
  provider: Provider | null
  onClose: () => void
  onSaved: () => void
  /** Called after a successful Sync so the page list behind the dialog refreshes. */
  onSynced?: () => void
}

export default function ProviderForm({ workspaceId, provider, onClose, onSaved, onSynced }: ProviderFormProps) {
  const demo = useDemo()
  const recorded = useRecordedDemo()
  const locked = !!recorded || (!!provider && !!demo?.demo_locked_ids?.includes(provider.id))
  const editing = provider !== null
  const [name, setName] = useState(provider?.name ?? '')
  const [kind, setKind] = useState<LlmProvider>(provider?.provider ?? 'openai')
  const [apiKey, setApiKey] = useState('')
  const [baseUrl, setBaseUrl] = useState(provider?.base_url ?? '')
  const [models, setModels] = useState<ModelDraft[]>(() =>
    provider ? draftsFrom(provider) : provider === null && manualRows(kind) ? [emptyModel()] : []
  )
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set(provider ? [] : models.map((m) => m.key)))
  const [formError, setFormError] = useState<string | null>(null)
  const [rowsDirty, setRowsDirty] = useState(false)
  const [syncing, setSyncing] = useState(false)
  // OpenAI, Anthropic and Gemini fill their model rows from the key; Custom and OpenRouter rows are typed.
  const hosted = !manualRows(kind)

  // Always read the latest form state when a test runs.
  const latest = useRef({ name, kind, apiKey, baseUrl, models, rowsDirty })
  useEffect(() => {
    latest.current = { name, kind, apiKey, baseUrl, models, rowsDirty }
  })

  const execute = useCallback(
    (saveAnyway: boolean) => {
      const f = latest.current
      const payload: ModelInput[] = f.models.map((m) => ({
        id: m.id,
        model_id: m.model_id.trim(),
        name: m.name.trim(),
        context_window: optionalInt(m.context_window),
        compaction_at_tokens: optionalInt(m.compaction_at_tokens),
        max_output_tokens: optionalInt(m.max_output_tokens),
        input_price_per_million: price(m.input_price_per_million),
        output_price_per_million: price(m.output_price_per_million),
        cache_price_per_million: price(m.cache_price_per_million),
        input_modalities: m.input_image ? ['text', 'image'] : ['text'],
        reasoning_levels: m.reasoning_levels ?? null,
        ...(manualRows(f.kind) ? {} : { sources: m.sources ?? {}, default_window: m.default_window ?? false }),
      }))
      // Hosted providers keep their stored models unless the rows were edited.
      const sendModels = manualRows(f.kind) || f.rowsDirty
      return testProvider(workspaceId, provider?.id ?? null, {
        name: f.name.trim(),
        provider: f.kind,
        api_key: f.apiKey,
        base_url: f.kind === 'custom' ? f.baseUrl.trim() || null : null,
        ...(sendModels ? { models: payload } : {}),
        save_anyway: saveAnyway,
      })
    },
    [workspaceId, provider?.id]
  )
  const test = useProviderTest(execute)
  const { phase, reset } = test
  const requestErrorNow = test.requestError
  const phaseRef = useRef(phase)
  useEffect(() => {
    phaseRef.current = phase
  })

  // Keyboard: focus the Name field on open, return focus to the opener on close.
  const [opener] = useState<Element | null>(() => document.activeElement)
  useEffect(() => {
    document.getElementById('prov-name')?.focus()
    return () => {
      if (opener instanceof HTMLElement) opener.focus()
    }
  }, [opener])

  // Escape closes like Cancel, unless a test is running or a select / editor owns the key.
  const onCloseRef = useRef(onClose)
  useEffect(() => {
    onCloseRef.current = onClose
  })
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key !== 'Escape' || e.defaultPrevented) return
      if (phaseRef.current === 'testing') return
      const target = e.target as HTMLElement | null
      if (target?.closest?.('select, .cm-editor')) return
      onCloseRef.current()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [])

  // Any edit invalidates the last test result.
  const touch = useCallback(() => {
    setFormError(null)
    if (phase !== 'idle' || requestErrorNow) reset()
  }, [phase, reset, requestErrorNow])

  function updateModel(key: string, field: ModelField, value: string) {
    touch()
    setRowsDirty(true)
    setModels((rows) => rows.map((m) => (m.key === key ? applyFieldEdit(m, field, value) : m)))
  }

  function updateInputs(key: string, image: boolean) {
    touch()
    setRowsDirty(true)
    setModels((rows) => rows.map((m) => (m.key === key ? applyInputsEdit(m, image) : m)))
  }

  function updateLevels(key: string, levels: ReasoningLevelRow[]) {
    touch()
    setRowsDirty(true)
    setModels((rows) => rows.map((m) => (m.key === key ? applyLevelsEdit(m, levels) : m)))
  }

  function changeKind(next: LlmProvider) {
    touch()
    setKind(next)
    if (editing) return
    // A new custom connection starts with one blank row; hosted ones get rows from the key.
    if (manualRows(next)) {
      if (models.length === 0) {
        const row = emptyModel()
        setModels([row])
        setExpanded(new Set([row.key]))
      }
    } else {
      setModels([])
    }
  }

  async function syncModels() {
    if (!provider || syncing || phase === 'testing') return
    if (rowsDirty && !window.confirm(SYNC_CONFIRM)) return
    setSyncing(true)
    try {
      const result = await syncProvider(workspaceId, provider.id)
      setModels(draftsFrom(result))
      setExpanded(new Set())
      setRowsDirty(false)
      touch()
      reset()
      onSynced?.()
      toast.success(
        'Models synced',
        `${result.added} added, ${result.retired} retired` +
          unconfirmedNote(result.models.filter((m) => m.inputs_unconfirmed).length)
      )
    } catch (error) {
      toast.error('Could not sync models', requestErrorMessage(error))
    } finally {
      setSyncing(false)
    }
  }

  function toggle(key: string) {
    setExpanded((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  function addModel() {
    touch()
    setRowsDirty(true)
    const row = emptyModel()
    setModels((rows) => [...rows, row])
    setExpanded((prev) => new Set(prev).add(row.key))
  }

  function removeModel(key: string) {
    touch()
    setRowsDirty(true)
    setModels((rows) => rows.filter((m) => m.key !== key))
  }

  async function fillContextWindow(row: ModelDraft) {
    if (row.context_window.trim() || !row.model_id.trim()) return
    try {
      const found = await lookupContextWindow(workspaceId, kind, row.model_id.trim())
      // Only a pre-test convenience: ignore it once a test started or results show.
      if (phaseRef.current !== 'idle') return
      const current = latest.current.models.find((m) => m.key === row.key)
      if (!current || current.model_id.trim() !== row.model_id.trim()) return
      if (found.known && found.max_input_tokens) {
        setModels((rows) =>
          rows.map((m) =>
            m.key === row.key && !m.context_window.trim()
              ? { ...m, context_window: String(found.max_input_tokens) }
              : m
          )
        )
      }
    } catch {
      // Lookup is a convenience; the user can type the window.
    }
  }

  function validate(): string | null {
    if (!name.trim()) return 'Enter a name for this connection.'
    if (!hosted && models.length === 0) return 'Add at least one model.'
    if (models.some((m) => !m.model_id.trim() || !m.name.trim()))
      return 'Every model needs a model ID and a display name.'
    if (kind === 'custom' && !baseUrl.trim()) return 'Custom connections need a base URL.'
    return null
  }

  async function submit() {
    if (phase === 'testing') return
    const invalid = validate()
    if (invalid) {
      setFormError(invalid)
      return
    }
    const saveAnyway = phase === 'needsSaveAnyway'
    if (saveAnyway && test.allFailed && !window.confirm(ALL_FAILED_CONFIRM)) return
    const result = await test.run(saveAnyway)
    if (result?.saved) {
      const failed = result.models.filter((m) => !m.ok).length
      if (hosted) {
        const n = result.provider?.models.length ?? 0
        const d = result.defaulted?.length ?? 0
        const u = result.inputs_unconfirmed?.length ?? 0
        toast.success(
          'Connection saved',
          `${n} model${n === 1 ? '' : 's'}` + (d ? `, ${d} with a default context window` : '') + unconfirmedNote(u)
        )
      } else if (failed > 0) {
        toast.warning(`Connection saved with ${failed} failed model${failed === 1 ? '' : 's'}`, name.trim())
      } else {
        toast.success('Connection saved', name.trim())
      }
      onSaved()
    }
  }

  // A rejected request (409 conflict etc.) shows inline and as a toast.
  const requestError = test.requestError
  useEffect(() => {
    if (requestError) toast.error('Could not save', requestError)
  }, [requestError])

  const errorBanner = formError ?? test.requestError ?? (test.connectionField === 'connection' ? test.connectionError : null)
  const apiKeyError = test.connectionField === 'api_key' ? test.connectionError : null
  const baseUrlError = test.connectionField === 'base_url' ? test.connectionError : null
  const tested = Object.values(test.rowResults).filter((r) => r && !r.untested)
  const availability = tested.length
    ? `${tested.filter((r) => r.ok).length} of ${tested.length} models available`
    : ''

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div className="absolute inset-0 bg-black/40 dark:bg-black/60" onClick={onClose} aria-hidden />
      <div
        role="dialog"
        aria-modal="true"
        aria-label={locked ? 'Example connection' : editing ? 'Edit connection' : 'Add connection'}
        className="relative bg-surface border border-line rounded-2xl shadow-drawer w-full max-w-2xl max-h-[90vh] flex flex-col animate-scale-in"
      >
        <div className="px-6 pt-5 pb-1 shrink-0">
          <h2 className="text-base font-semibold text-ink">{locked ? 'Example connection' : editing ? 'Edit connection' : 'Add connection'}</h2>
          <p className="mt-1 text-sm text-ink-muted">
            One provider key and base URL, with the models you want agents to use.
          </p>
        </div>
        <div data-testid="provider-form-body" className="min-h-0 flex-1 overflow-y-auto">
        <DemoReadOnly locked={locked}>
        <fieldset disabled={phase === 'testing'} className="px-6 py-4 space-y-4 min-w-0 border-0 m-0">
          {errorBanner && (
            <div role="alert" className="rounded-lg border border-status-error/40 bg-status-error-soft px-3 py-2 text-sm text-status-error">
              {errorBanner}
            </div>
          )}
          <div className="grid grid-cols-2 gap-3">
            <div>
              <Label htmlFor="prov-name" required>Name</Label>
              <Input
                id="prov-name"
                value={name}
                onChange={(e) => {
                  touch()
                  setName(e.target.value)
                }}
                placeholder="Production OpenAI"
              />
            </div>
            <div>
              <Label htmlFor="prov-kind">Provider</Label>
              <Select
                id="prov-kind"
                value={kind}
                disabled={editing}
                onChange={(e) => changeKind(e.target.value as LlmProvider)}
              >
                {PROVIDERS.filter((p) => locked || !demo || p.value !== 'custom').map((p) => (
                  <option key={p.value} value={p.value}>
                    {p.label}
                  </option>
                ))}
              </Select>
            </div>
          </div>
          <div>
            <Label htmlFor="prov-key">API key</Label>
            <Input
              id="prov-key"
              type="password"
              autoComplete="off"
              value={apiKey}
              placeholder={provider?.has_api_key ? 'Stored — leave blank to keep' : 'sk-…'}
              className={cn(apiKeyError && 'border-status-error')}
              onChange={(e) => {
                touch()
                setApiKey(e.target.value)
              }}
            />
            <HelperText error>{apiKeyError}</HelperText>
            {kind === 'openrouter' && !apiKeyError && (
              <p className="mt-1 text-xs text-ink-muted">
                Add models by their OpenRouter ID, for example deepseek/deepseek-v4-flash. Limits, prices and inputs
                are filled from OpenRouter&apos;s model list.
              </p>
            )}
            {hosted && !editing && !apiKeyError && (
              <p className="mt-1 text-xs text-ink-muted">
                Models are added from your key when you test the connection.
              </p>
            )}
          </div>
          {kind === 'custom' && (
            <div>
              <Label htmlFor="prov-url" required>Base URL</Label>
              <Input
                id="prov-url"
                value={baseUrl}
                placeholder="https://api.example.com/v1"
                className={cn(baseUrlError && 'border-status-error')}
                onChange={(e) => {
                  touch()
                  setBaseUrl(e.target.value)
                }}
              />
              <HelperText error>{baseUrlError}</HelperText>
            </div>
          )}
          <div>
            <div className="flex items-center justify-between mb-2">
              <h3 className="text-sm font-semibold text-ink">Models</h3>
              {(hosted || kind === 'openrouter') && editing && (
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => void syncModels()}
                  loading={syncing}
                  disabled={syncing || phase === 'testing'}
                >
                  Sync models
                </Button>
              )}
            </div>
            <p aria-live="polite" className="text-xs text-ink-muted mb-2 empty:hidden">
              {availability}
            </p>
            <div className="space-y-2">
              {models.map((m, index) => (
                <ModelRow
                  key={m.key}
                  model={m}
                  kind={kind}
                  expanded={expanded.has(m.key)}
                  result={test.rowResults[index]}
                  canRemove={hosted || models.length > 1}
                  modelIdReadOnly={hosted && m.id !== null}
                  onToggle={() => toggle(m.key)}
                  onChange={(field, value) => updateModel(m.key, field, value)}
                  onInputsChange={(image) => updateInputs(m.key, image)}
                  onLevelsChange={(levels) => updateLevels(m.key, levels)}
                  onRemove={() => removeModel(m.key)}
                  onModelIdBlur={() => void fillContextWindow(m)}
                />
              ))}
            </div>
            {(!hosted || editing) && (
              <Button type="button" variant="secondary" size="sm" className="mt-3 rounded-full" onClick={addModel}>
                <Plus className="w-3.5 h-3.5" aria-hidden /> Add model
              </Button>
            )}
          </div>
        </fieldset>
        </DemoReadOnly>
        </div>
        <div className="flex items-center justify-end gap-2 px-6 py-4 border-t border-line shrink-0">
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => locked ? showDemoLock() : void submit()} loading={phase === 'testing'} disabled={phase === 'testing'}>
            {test.label}
          </Button>
        </div>
      </div>
    </div>
  )
}

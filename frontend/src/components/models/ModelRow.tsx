import { ChevronDown, ChevronRight, Trash2 } from 'lucide-react'
import { Input, Label } from '../ui/Field'
import { cn } from '../../lib/utils'
import type { ModelSources } from '../../api/llmProviders'
import type { RowResult } from './useProviderTest'

/** Form-side model: numbers are kept as strings while editing. */
export interface ModelDraft {
  key: string
  id: string | null
  model_id: string
  name: string
  context_window: string
  compaction_at_tokens: string
  max_output_tokens: string
  input_price_per_million: string
  output_price_per_million: string
  cache_price_per_million: string
  /** Saved status, shown until a test replaces it. */
  savedStatus?: 'verified' | 'failed' | 'retired' | null
  savedError?: string | null
  /** Where the limits and prices came from (hosted providers). */
  sources?: ModelSources
  default_window?: boolean
}

export type ModelField = Exclude<
  keyof ModelDraft,
  'key' | 'id' | 'savedStatus' | 'savedError' | 'sources' | 'default_window'
>


interface ModelRowProps {
  model: ModelDraft
  expanded: boolean
  result?: RowResult
  onToggle: () => void
  onChange: (field: ModelField, value: string) => void
  onRemove: () => void
  onModelIdBlur?: () => void
  canRemove?: boolean
  modelIdReadOnly?: boolean
}

function chipState(model: ModelDraft, result?: RowResult) {
  if (result) return { ok: result.ok, error: result.error, untested: result.untested === true, retired: false }
  if (model.savedStatus === 'retired') return { ok: false, error: null, untested: false, retired: true }
  if (model.savedStatus)
    return { ok: model.savedStatus === 'verified', error: model.savedError ?? null, untested: false, retired: false }
  return null
}

const SOURCE_LINE = 'text-[10.5px] text-ink-subtle'

export default function ModelRow({
  model,
  expanded,
  result,
  onToggle,
  onChange,
  onRemove,
  onModelIdBlur,
  canRemove = true,
  modelIdReadOnly = false,
}: ModelRowProps) {
  const state = chipState(model, result)
  const rowName = model.name.trim() || model.model_id.trim() || 'model'
  const field = (id: ModelField, label: string, placeholder?: string) => (
    <div>
      <Label htmlFor={`${model.key}-${id}`}>{label}</Label>
      <Input
        id={`${model.key}-${id}`}
        type="number"
        min={0}
        placeholder={placeholder}
        value={model[id]}
        onChange={(e) => onChange(id, e.target.value)}
      />
    </div>
  )
  return (
    <div className="rounded-xl border border-line bg-surface-muted/40 p-3">
      <div className="flex items-end gap-2">
        <div className="flex-1 min-w-0">
          <Label htmlFor={`${model.key}-model_id`}>Model ID</Label>
          <Input
            id={`${model.key}-model_id`}
            value={model.model_id}
            placeholder="gpt-4o"
            onChange={(e) => onChange('model_id', e.target.value)}
            readOnly={modelIdReadOnly}
            onBlur={onModelIdBlur}
          />
        </div>
        <div className="flex-1 min-w-0">
          <Label htmlFor={`${model.key}-name`}>Display name</Label>
          <Input
            id={`${model.key}-name`}
            value={model.name}
            placeholder="GPT-4o"
            onChange={(e) => onChange('name', e.target.value)}
          />
        </div>
        {state && (
          <span
            title={state.error ?? undefined}
            className={cn(
              'h-9 inline-flex items-center shrink-0 rounded-md px-2 text-[11px] font-medium',
              state.untested || state.retired
                ? 'bg-surface-muted text-ink-subtle'
                : state.ok
                  ? 'bg-status-success-soft text-status-success'
                  : 'bg-status-error-soft text-status-error'
            )}
          >
            {state.retired ? 'Retired' : state.untested ? 'Not tested' : state.ok ? 'Available' : 'Failed'}
          </span>
        )}
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={expanded}
          aria-label={`${expanded ? 'Collapse' : 'Expand'} ${rowName}`}
          className="h-9 w-9 shrink-0 inline-flex items-center justify-center rounded-lg text-ink-muted hover:text-ink hover:bg-surface-muted"
        >
          {expanded ? <ChevronDown className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
        </button>
        <button
          type="button"
          onClick={onRemove}
          disabled={!canRemove}
          aria-label={`Remove ${rowName}`}
          className="h-9 w-9 shrink-0 inline-flex items-center justify-center rounded-lg text-ink-muted hover:text-status-error hover:bg-status-error-soft disabled:opacity-40"
        >
          <Trash2 className="w-4 h-4" />
        </button>
      </div>
      {state && !state.ok && state.error && (
        <p className={cn('mt-2 text-xs', state.untested ? 'text-ink-muted' : 'text-status-error')}>{state.error}</p>
      )}
      {expanded && (
        <div className="mt-3 space-y-3">
          <div className="grid grid-cols-2 gap-3">
            {field('context_window', 'Context window')}
            {field('max_output_tokens', 'Max output tokens')}
          </div>
          {model.default_window && (
            <p className={SOURCE_LINE}>context window not confirmed — default 120,000 used</p>
          )}
          {model.sources?.limits && <p className={SOURCE_LINE}>source: {model.sources.limits}</p>}
          <div className="grid grid-cols-2 gap-3">
            {field('compaction_at_tokens', 'Compaction threshold', '80% of window')}
          </div>
          <div className="grid grid-cols-3 gap-3">
            {field('input_price_per_million', 'Input / 1M')}
            {field('output_price_per_million', 'Output / 1M')}
            {field('cache_price_per_million', 'Cache / 1M')}
          </div>
          {model.sources?.prices && <p className={SOURCE_LINE}>source: {model.sources.prices}</p>}
        </div>
      )}
    </div>
  )
}

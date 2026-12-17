import { ChevronDown, ChevronRight, Trash2 } from 'lucide-react'
import { Input, Label } from '../ui/Field'
import { Checkbox } from '../ui/Controls'
import { cn } from '../../lib/utils'
import type { LlmProvider } from '../../api/llmProfiles'
import type { ModelSources, ReasoningLevelRow } from '../../api/llmProviders'
import ReasoningLevelsEditor from './ReasoningLevelsEditor'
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
  savedStatus?: 'verified' | 'failed' | 'retired' | 'recorded' | null
  savedError?: string | null
  /** Where the limits, prices and inputs came from (hosted providers). */
  sources?: ModelSources
  default_window?: boolean
  /** Whether the model accepts image input (Text is always accepted). */
  input_image: boolean
  /** Hosted rows whose image support no source answered; treated as text only until edited or synced. */
  inputs_unconfirmed?: boolean
  /** null: never set (hosted rows use provider data); []: turned off. */
  reasoning_levels?: ReasoningLevelRow[] | null
}

export type ModelField = Exclude<
  keyof ModelDraft,
  | 'key'
  | 'id'
  | 'savedStatus'
  | 'savedError'
  | 'sources'
  | 'default_window'
  | 'input_image'
  | 'inputs_unconfirmed'
  | 'reasoning_levels'
>


interface ModelRowProps {
  model: ModelDraft
  kind: LlmProvider
  expanded: boolean
  result?: RowResult
  onToggle: () => void
  onChange: (field: ModelField, value: string) => void
  onInputsChange: (image: boolean) => void
  onLevelsChange?: (levels: ReasoningLevelRow[]) => void
  onRemove: () => void
  onModelIdBlur?: () => void
  canRemove?: boolean
  modelIdReadOnly?: boolean
}

function chipState(model: ModelDraft, result?: RowResult) {
  if (result) return { ok: result.ok, error: result.error, untested: result.untested === true, retired: false, recorded: false }
  if (model.savedStatus === 'retired') return { ok: false, error: null, untested: false, retired: true, recorded: false }
  if (model.savedStatus === 'recorded') return { ok: false, error: null, untested: false, retired: false, recorded: true }
  if (model.savedStatus)
    return { ok: model.savedStatus === 'verified', error: model.savedError ?? null, untested: false, retired: false, recorded: false }
  return null
}

const SOURCE_LINE = 'text-[10.5px] text-ink-subtle'

export default function ModelRow({
  model,
  kind,
  expanded,
  result,
  onToggle,
  onChange,
  onInputsChange,
  onLevelsChange = () => {},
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
      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-0 flex-1 basis-full sm:min-w-[8rem] sm:basis-0">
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
        <div className="min-w-0 flex-1 basis-full sm:min-w-[8rem] sm:basis-0">
          <Label htmlFor={`${model.key}-name`}>Display name</Label>
          <Input
            id={`${model.key}-name`}
            value={model.name}
            placeholder="GPT-4o"
            onChange={(e) => onChange('name', e.target.value)}
          />
        </div>
        {/* On a phone the status and buttons take the first line so both inputs keep their width. */}
        <div className="order-first flex w-full items-end justify-end gap-2 sm:order-none sm:w-auto">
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
              {state.recorded ? 'Display only' : state.retired ? 'Retired' : state.untested ? 'Not tested' : state.ok ? 'Available' : 'Failed'}
            </span>
          )}
          <button
            type="button"
            data-demo-view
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
          <fieldset className="border-0 m-0 p-0 min-w-0">
            <legend className="text-sm font-medium text-ink mb-1.5">Inputs</legend>
            <div className="flex items-center gap-5 text-sm text-ink">
              <span className="inline-flex items-center gap-2">
                <Checkbox checked disabled label="Text" onChange={() => {}} />
                Text
              </span>
              <span className="inline-flex items-center gap-2">
                <Checkbox checked={model.input_image} label="Image input" onChange={onInputsChange} />
                Image input
              </span>
            </div>
            <div className="mt-1 space-y-0.5 empty:hidden">
              {model.sources?.inputs && <p className={SOURCE_LINE}>source: {model.sources.inputs}</p>}
              {kind !== 'custom' && model.inputs_unconfirmed && (
                <p className="text-[11px] text-ink-muted">
                  Inputs not confirmed: treated as text only until you tick Image input or sync.
                </p>
              )}
            </div>
          </fieldset>
          <div>
            <ReasoningLevelsEditor levels={model.reasoning_levels ?? null} onChange={onLevelsChange} />
            {model.sources?.reasoning && <p className={`mt-1 ${SOURCE_LINE}`}>source: {model.sources.reasoning}</p>}
          </div>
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

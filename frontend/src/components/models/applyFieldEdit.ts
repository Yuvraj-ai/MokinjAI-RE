import type { ModelDraft, ModelField } from './ModelRow'

/** Applies one edit; editing a limit or price removes the source that no longer describes it. */
export function applyFieldEdit(model: ModelDraft, field: ModelField, value: string): ModelDraft {
  const next: ModelDraft = { ...model, [field]: value }
  const sources = { ...(model.sources ?? {}) }
  if (field === 'context_window' || field === 'max_output_tokens') delete sources.limits
  if (field === 'context_window') next.default_window = false
  if (field.endsWith('_price_per_million')) delete sources.prices
  if (model.sources) next.sources = sources
  return next
}

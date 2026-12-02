import type { ModelDraft, ModelField } from './ModelRow'
import type { ReasoningLevelRow } from '../../api/llmProviders'

/** A tick or untick of Image input is a user edit: the value is stored, its source and the unconfirmed flag go. */
export function applyInputsEdit(model: ModelDraft, image: boolean): ModelDraft {
  const next: ModelDraft = { ...model, input_image: image, inputs_unconfirmed: false }
  if (model.sources) {
    const sources = { ...model.sources }
    delete sources.inputs
    next.sources = sources
  }
  return next
}

/** Editing the reasoning levels is a user edit: the value is stored and its source goes. */
export function applyLevelsEdit(model: ModelDraft, levels: ReasoningLevelRow[]): ModelDraft {
  const next: ModelDraft = { ...model, reasoning_levels: levels }
  if (model.sources) {
    const sources = { ...model.sources }
    delete sources.reasoning
    next.sources = sources
  }
  return next
}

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

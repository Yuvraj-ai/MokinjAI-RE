import type { ReasoningLevel } from '../api/llmProviders'

/** Mirrors backend services/reasoning_levels.LEVELS, in order. */
export const REASONING_LEVELS: ReasoningLevel[] = ['off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']

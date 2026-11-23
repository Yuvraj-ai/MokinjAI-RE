/** Text helpers for the system prompt editor. */

const VARIABLE = /\{([a-zA-Z_][a-zA-Z0-9_]*)\}/g

/** `{name}` placeholders in the prompt, each once, in first-seen order. */
export function detectVariables(content: string): string[] {
  const found: string[] = []
  for (const match of content.matchAll(VARIABLE)) {
    if (!found.includes(match[1])) found.push(match[1])
  }
  return found
}

/** Live word-based estimate; the saved prompt shows the server's exact count. */
export function estimateTokens(content: string): number {
  const words = content.split(/\s+/).filter(Boolean).length
  return Math.ceil(words / 0.75)
}

export interface TextStats {
  lines: number
  words: number
  chars: number
}

export function textStats(content: string): TextStats {
  return {
    lines: content.split('\n').length,
    words: content.split(/\s+/).filter(Boolean).length,
    chars: content.length,
  }
}

import { describe, expect, it } from 'vitest'
import { detectVariables, estimateTokens, textStats } from './promptText'

describe('detectVariables', () => {
  it('returns each variable once, in first-seen order', () => {
    expect(detectVariables('Hi {name}, {topic} and {name} again')).toEqual(['name', 'topic'])
  })

  it('ignores names that do not start with a letter or underscore', () => {
    expect(detectVariables('{1bad} {_ok} {ok2} { spaced }')).toEqual(['_ok', 'ok2'])
  })
})

describe('textStats', () => {
  it('counts an empty prompt as one empty line', () => {
    expect(textStats('')).toEqual({ lines: 1, words: 0, chars: 0 })
  })

  it('counts lines, whitespace-separated words and characters', () => {
    expect(textStats('a b\nc')).toEqual({ lines: 2, words: 3, chars: 5 })
  })

  it('counts a trailing newline as a new line', () => {
    expect(textStats('one\n')).toEqual({ lines: 2, words: 1, chars: 4 })
  })
})

describe('estimateTokens', () => {
  it('keeps the word-based estimate', () => {
    expect(estimateTokens('')).toBe(0)
    expect(estimateTokens('one two three')).toBe(4)
  })
})

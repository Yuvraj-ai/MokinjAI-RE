import { describe, expect, it } from 'vitest'
import { inspectOpenUI, MAX_OPENUI_CHARS, splitLeadIn } from './inspect'

const VALID = 'root = Card([t])\nt = TextContent("Hello")'

describe('inspectOpenUI', () => {
  it('accepts a valid program', () => {
    const result = inspectOpenUI(VALID, false)
    expect(result.status).toBe('ok')
    expect(result.issues).toEqual([])
  })

  it('reports prose with no program as unrenderable', () => {
    const result = inspectOpenUI('Sure! Here is the summary you asked for.', false)
    expect(result.status).toBe('invalid')
    expect(result.reason).toMatch(/not valid OpenUI/i)
  })

  it('reports an empty reply as unrenderable', () => {
    expect(inspectOpenUI('', false).status).toBe('invalid')
  })

  it('lists unknown components as skipped but still renders the rest', () => {
    const result = inspectOpenUI(VALID.replace('[t]', '[t, x]') + '\nx = EvilWidget("boom")', false)
    expect(result.status).toBe('ok')
    expect(result.issues.join(' ')).toMatch(/EvilWidget/)
  })

  it('lists removed image components as skipped', () => {
    const result = inspectOpenUI(
      'root = Card([t, i])\nt = TextContent("x")\ni = Image("alt", "https://evil.example/p.png")',
      false
    )
    expect(result.status).toBe('ok')
    expect(result.issues.join(' ')).toMatch(/Image/)
  })

  it('does not judge a reply that is still streaming', () => {
    expect(inspectOpenUI('Sure', true).status).toBe('pending')
    expect(inspectOpenUI('root = Card([t, u])\nt = TextContent("a")\nu = TextConte', true).status).toBe('pending')
  })

  it('refuses oversized replies', () => {
    const result = inspectOpenUI(VALID + '\n' + 'x'.repeat(MAX_OPENUI_CHARS), false)
    expect(result.status).toBe('invalid')
    expect(result.reason).toMatch(/too long/i)
  })

  it('never throws on garbage', () => {
    for (const junk of ['root = ', '((((', 'root = Card([', '"unterminated', '}{][', 'root = Card([t])\nt = ']) {
      expect(() => inspectOpenUI(junk, false)).not.toThrow()
    }
  })
})

describe('splitLeadIn', () => {
  it('leaves a program that starts with root untouched', () => {
    expect(splitLeadIn(VALID)).toEqual({ leadIn: '', program: VALID })
  })

  it('separates a short sentence written before the program', () => {
    const text = "I'll compile the latest news. Let me put it together.\n\n" + VALID
    expect(splitLeadIn(text)).toEqual({
      leadIn: "I'll compile the latest news. Let me put it together.",
      program: VALID,
    })
    expect(inspectOpenUI(splitLeadIn(text).program, false).status).toBe('ok')
  })

  it('finds root after leading whitespace on its line', () => {
    expect(splitLeadIn('Here you go:\n  ' + VALID).program).toBe(VALID)
  })

  it('keeps prose with no program as it is', () => {
    expect(splitLeadIn('Sure! Here is the summary.')).toEqual({ leadIn: '', program: 'Sure! Here is the summary.' })
  })

  it('does not treat statements before root as a lead-in', () => {
    const text = 't = TextContent("Hello")\nroot = Card([t])'
    expect(splitLeadIn(text)).toEqual({ leadIn: '', program: text })
  })

  it('does not split off a long passage', () => {
    const text = 'word '.repeat(200) + '\n' + VALID
    expect(splitLeadIn(text)).toEqual({ leadIn: '', program: text })
  })

  it('ignores "root =" that is not at the start of a line', () => {
    const text = 'We set root = the base case here.'
    expect(splitLeadIn(text)).toEqual({ leadIn: '', program: text })
  })
})

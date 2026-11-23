import { describe, expect, it } from 'vitest'
import { inspectOpenUI, MAX_OPENUI_CHARS, placeOrphans, splitLeadIn } from './inspect'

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

describe('placeOrphans', () => {
  const SECTIONS = [
    'root = Card([header, trendHead, tableHead, followUps], [{ title: "Src", url: "https://x.example" }])',
    'header = CardHeader("Title", "Sub")',
    'trendHead = InlineHeader("Trend", "Yearly")',
    'chart = BarChart(["2024", "2025"], [s1], "grouped", "Year", "USD")',
    's1 = Series("A", [1, 2])',
    'note = TextContent("Losses grow (see [1]).", "default")',
    'tableHead = InlineHeader("Head-to-head", "Q3")',
    'tbl = Table([c1])',
    'c1 = Col("Metric", ["Revenue"], "string")',
    'followUps = FollowUpBlock([fu1])',
    'fu1 = FollowUpItem("More?")',
  ].join('\n')

  it('places unreachable sections right after the heading they follow', () => {
    const { program, placed } = placeOrphans(SECTIONS)
    expect(placed).toEqual(['chart', 'note', 'tbl'])
    expect(program.split('\n')[0]).toBe(
      'root = Card([header, trendHead, chart, note, tableHead, tbl, followUps], [{ title: "Src", url: "https://x.example" }])'
    )
    const after = inspectOpenUI(program, false)
    expect(after.status).toBe('ok')
  })

  it('leaves the rest of the program text unchanged', () => {
    const { program } = placeOrphans(SECTIONS)
    expect(program.split('\n').slice(1)).toEqual(SECTIONS.split('\n').slice(1))
  })

  it('does nothing when every part is reachable', () => {
    expect(placeOrphans(VALID)).toEqual({ program: VALID, placed: [] })
  })

  it('does not move parts that another unplaced part uses', () => {
    const { placed } = placeOrphans(SECTIONS)
    expect(placed).not.toContain('s1')
    expect(placed).not.toContain('c1')
  })

  it('ignores names that only appear inside strings', () => {
    const text = 'root = Card([h])\nh = CardHeader("chart is below")\nchart = TextContent("x", "default")'
    expect(placeOrphans(text).placed).toEqual(['chart'])
  })

  it('leaves non-component orphans alone', () => {
    const text = 'root = Card([h])\nh = CardHeader("Hi")\nlabels = ["a", "b"]'
    expect(placeOrphans(text)).toEqual({ program: text, placed: [] })
  })

  it('gives up when root is not a list of names', () => {
    const text = 'root = Card([CardHeader("Hi")])\nnote = TextContent("x", "default")'
    expect(placeOrphans(text)).toEqual({ program: text, placed: [] })
  })

  it('never throws on garbage', () => {
    for (const junk of ['', 'root = ', 'root = Card([', 'x = Foo(', '"unterminated']) {
      expect(() => placeOrphans(junk)).not.toThrow()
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

import { createParser } from '@openuidev/react-lang'
import { playgroundLibrary } from './library'

/** Above this a reply is not parsed as UI; the raw text stays available. */
export const MAX_OPENUI_CHARS = 200_000

/** Longest lead-in sentence split off before a program. Longer prose is left alone. */
export const MAX_LEAD_IN_CHARS = 600

const ROOT_LINE = /^[ \t]*root[ \t]*=/m
const STATEMENT_LINE = /^[ \t]*[A-Za-z_][A-Za-z0-9_]*[ \t]*=/m

/**
 * Models sometimes open an OpenUI reply with a sentence ("Let me compile
 * this…") despite the rules, which makes the whole program unparseable.
 * Split off a short lead-in that sits before the line starting `root =`, so
 * the program still renders and the sentence can be shown above it. Text that
 * contains other statements, or is long, is not treated as a lead-in.
 */
export function splitLeadIn(text: string): { leadIn: string; program: string } {
  const match = ROOT_LINE.exec(text)
  if (!match || match.index === 0) return { leadIn: '', program: text }
  const before = text.slice(0, match.index)
  const leadIn = before.trim()
  if (!leadIn) return { leadIn: '', program: text.slice(match.index).trimStart() }
  if (leadIn.length > MAX_LEAD_IN_CHARS || STATEMENT_LINE.test(before)) {
    return { leadIn: '', program: text }
  }
  return { leadIn, program: text.slice(match.index).trimStart() }
}

export interface OpenUIInspection {
  /** pending: still streaming; ok: renders (maybe with skipped parts); invalid: nothing to render. */
  status: 'pending' | 'ok' | 'invalid'
  /** Why nothing renders (invalid only). */
  reason?: string
  /** Parts that were dropped while rendering the rest (ok only). */
  issues: string[]
}

const parser = createParser(playgroundLibrary.toJSONSchema(), playgroundLibrary.root)

const STATEMENT_START = /^[ \t]*([A-Za-z_][A-Za-z0-9_]*)[ \t]*=(?!=)/
const STRING_LITERAL = /"(?:[^"\\\n]|\\.)*"/g
const IDENTIFIER = /[A-Za-z_][A-Za-z0-9_]*/g
const COMPONENT_CALL = /^[A-Z][A-Za-z0-9_]*\s*\(/

interface Statement {
  name: string
  /** Index of the statement's first line in the program's lines. */
  line: number
  text: string
}

function statementsOf(program: string): Statement[] {
  const statements: Statement[] = []
  program.split('\n').forEach((text, line) => {
    const match = STATEMENT_START.exec(text)
    if (match) statements.push({ name: match[1], line, text })
    else if (statements.length > 0) statements[statements.length - 1].text += '\n' + text
  })
  return statements
}

function namesUsedIn(text: string): Set<string> {
  return new Set(text.replace(STRING_LITERAL, '""').match(IDENTIFIER) ?? [])
}

/** The first `[...]` argument of the root call: its bounds and bare names. */
function rootChildren(rootText: string): { start: number; end: number; names: string[] } | null {
  const open = rootText.indexOf('(', rootText.indexOf('='))
  if (open < 0) return null
  let start = open + 1
  while (/\s/.test(rootText[start] ?? '')) start++
  if (rootText[start] !== '[') return null
  let depth = 0
  for (let i = start; i < rootText.length; i++) {
    const ch = rootText[i]
    if (ch === '"') {
      i++
      while (i < rootText.length && rootText[i] !== '"') i += rootText[i] === '\\' ? 2 : 1
      continue
    }
    if (ch === '[' || ch === '(' || ch === '{') depth++
    if (ch === ']' || ch === ')' || ch === '}') depth--
    if (depth === 0) {
      const inner = rootText.slice(start + 1, i).trim()
      const names = inner ? inner.split(',').map((part) => part.trim()) : []
      if (!names.every((name) => /^[A-Za-z_][A-Za-z0-9_]*$/.test(name))) return null
      return { start, end: i, names }
    }
  }
  return null
}

/**
 * Models often write each section as a heading in `root` and define the
 * section's content (chart, table, list) on the lines after it without
 * placing it anywhere. OpenUI does not render such unreachable ("orphaned")
 * statements, so the content silently disappears. This places each orphaned
 * component that no other orphan uses into root's list, right after the
 * statement it follows in the program, and reports what it placed. The rest
 * of the program text is untouched, and the repair is dropped unless the
 * result still parses with fewer orphans.
 */
export function placeOrphans(program: string): { program: string; placed: string[] } {
  const unchanged = { program, placed: [] as string[] }
  try {
    const before = parser.parse(program)
    const orphaned = new Set(before.meta.orphaned)
    if (!before.root || orphaned.size === 0) return unchanged

    const statements = statementsOf(program)
    const rootStatement = statements.find((statement) => statement.name === 'root')
    if (!rootStatement) return unchanged
    const children = rootChildren(rootStatement.text)
    if (!children) return unchanged

    const usedByOrphans = new Set<string>()
    for (const statement of statements) {
      if (!orphaned.has(statement.name)) continue
      for (const name of namesUsedIn(statement.text.slice(statement.text.indexOf('=') + 1))) {
        if (name !== statement.name) usedByOrphans.add(name)
      }
    }

    const list = [...children.names]
    const placed: string[] = []
    statements.forEach((statement, index) => {
      if (!orphaned.has(statement.name) || usedByOrphans.has(statement.name)) return
      const value = statement.text.slice(statement.text.indexOf('=') + 1).trim()
      if (!COMPONENT_CALL.test(value)) return
      let at = list.length
      for (let back = index - 1; back >= 0; back--) {
        const position = list.indexOf(statements[back].name)
        if (position >= 0) {
          at = position + 1
          break
        }
      }
      list.splice(at, 0, statement.name)
      placed.push(statement.name)
    })
    if (placed.length === 0) return unchanged

    const rootText =
      rootStatement.text.slice(0, children.start) + `[${list.join(', ')}]` + rootStatement.text.slice(children.end + 1)
    const lines = program.split('\n')
    const rootLineCount = rootStatement.text.split('\n').length
    lines.splice(rootStatement.line, rootLineCount, ...rootText.split('\n'))
    const repaired = lines.join('\n')

    const after = parser.parse(repaired)
    if (!after.root || after.meta.orphaned.length >= before.meta.orphaned.length) return unchanged
    return { program: repaired, placed }
  } catch {
    return unchanged
  }
}

/** True when a statement has an unclosed string or brackets that do not balance. */
function isMalformed(text: string): boolean {
  let depth = 0
  let inString = false
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]
    if (inString) {
      if (ch === '\\') i++
      else if (ch === '"') inString = false
      continue
    }
    if (ch === '"') inString = true
    else if (ch === '(' || ch === '[' || ch === '{') depth++
    else if (ch === ')' || ch === ']' || ch === '}') {
      depth--
      if (depth < 0) return true
    }
  }
  return inString || depth !== 0
}

/**
 * A single syntactically broken statement (an unclosed quote or bracket)
 * confuses the parser for the statements after it, so they all come back
 * "never defined". This removes such statements (never `root`) and reports
 * their names. The repair is dropped unless the result still has a root,
 * keeps at least as many statements and leaves fewer unresolved names.
 */
export function dropMalformed(program: string): { program: string; dropped: string[] } {
  const unchanged = { program, dropped: [] as string[] }
  try {
    const suspects = statementsOf(program).filter(
      (statement) => statement.name !== 'root' && isMalformed(statement.text)
    )
    if (suspects.length === 0) return unchanged

    const lines = program.split('\n')
    const removed = new Set<number>()
    for (const statement of suspects) {
      const count = statement.text.split('\n').length
      for (let i = 0; i < count; i++) removed.add(statement.line + i)
    }
    const repaired = lines.filter((_, index) => !removed.has(index)).join('\n')
    const dropped = suspects.map((statement) => statement.name)

    const before = parser.parse(program)
    const after = parser.parse(repaired)
    const unresolvedAfter = after.meta.unresolved.filter((name) => !dropped.includes(name))
    if (
      !after.root ||
      after.meta.statementCount < before.meta.statementCount ||
      unresolvedAfter.length >= before.meta.unresolved.length
    ) {
      return unchanged
    }
    return { program: repaired, dropped }
  } catch {
    return unchanged
  }
}

/**
 * Judge a reply the way the renderer will see it. The OpenUI Renderer quietly
 * renders nothing for prose and drops unknown components, so this is what
 * lets the Playground say so instead of showing a blank bubble.
 */
export function inspectOpenUI(text: string, streaming: boolean, dropped: string[] = []): OpenUIInspection {
  if (text.length > MAX_OPENUI_CHARS) {
    return { status: 'invalid', reason: 'This reply is too long to render as UI.', issues: [] }
  }
  if (streaming) return { status: 'pending', issues: [] }

  let result: ReturnType<typeof parser.parse>
  try {
    result = parser.parse(text)
  } catch {
    return { status: 'invalid', reason: "The reply is not valid OpenUI (it couldn't be parsed).", issues: [] }
  }
  if (!result.root || result.meta.statementCount === 0) {
    return { status: 'invalid', reason: 'The reply is not valid OpenUI (no root component).', issues: [] }
  }
  const issues = [
    ...result.meta.errors.map((error) => describe(error)),
    ...dropped.map((name) => `"${name}" was malformed and left out`),
    ...result.meta.unresolved
      .filter((name) => !dropped.includes(name))
      .map((name) => `"${name}" is referenced but never defined`),
  ]
  return { status: 'ok', issues }
}

function describe(error: { message?: string; component?: string; statementId?: string }): string {
  const where = error.statementId ? `"${error.statementId}"` : error.component ?? 'a component'
  return `${where}: ${error.message ?? 'invalid'}`
}

/**
 * The statements a model returned for repair: each statement's own lines only.
 * Prose or code fences around them are ignored, because a statement ends at
 * the first line where its quotes and brackets balance.
 */
function repairStatementsOf(statements: string): Array<{ name: string; text: string }> {
  const found: Array<{ name: string; text: string }> = []
  for (const statement of statementsOf(statements)) {
    const lines = statement.text.split('\n')
    for (let count = 1; count <= lines.length; count++) {
      const text = lines.slice(0, count).join('\n').trimEnd()
      if (!isMalformed(text)) {
        found.push({ name: statement.name, text })
        break
      }
    }
  }
  return found
}

/**
 * Merge corrected statements into a program by name. A statement with an
 * existing name replaces it in place; a new one goes after the last statement
 * it references (or at the end). Identical and unbalanced statements are
 * skipped. Returns the names that changed the program.
 */
export function mergeStatements(program: string, statements: string): { program: string; merged: string[] } {
  let current = program
  const merged: string[] = []
  for (const incoming of repairStatementsOf(statements)) {
    const existing = statementsOf(current)
    const lines = current.split('\n')
    const target = existing.find((statement) => statement.name === incoming.name)
    if (target) {
      if (target.text.trimEnd() === incoming.text) continue
      lines.splice(target.line, target.text.split('\n').length, ...incoming.text.split('\n'))
    } else {
      const used = namesUsedIn(incoming.text.slice(incoming.text.indexOf('=') + 1))
      let at = lines.length
      for (let index = existing.length - 1; index >= 0; index--) {
        if (used.has(existing[index].name)) {
          at = existing[index].line + existing[index].text.split('\n').length
          break
        }
      }
      lines.splice(at, 0, ...incoming.text.split('\n'))
    }
    current = lines.join('\n')
    merged.push(incoming.name)
  }
  return { program: current, merged }
}

export interface PreparedOpenUI {
  leadIn: string
  program: string
  placed: string[]
  dropped: string[]
  repaired: string[]
  inspection: OpenUIInspection
}

interface Pipeline extends PreparedOpenUI {
  /** Statements that render as written (reachable from root before orphans are placed). */
  rendered: Set<string>
  /** Statements that render after orphans are placed. */
  renderedFinal: Set<string>
}

function renderedNames(program: string): Set<string> {
  try {
    const result = parser.parse(program)
    if (!result.root) return new Set()
    const orphaned = new Set(result.meta.orphaned)
    return new Set(statementsOf(program).map((statement) => statement.name).filter((name) => !orphaned.has(name)))
  } catch {
    return new Set()
  }
}

function runPipeline(content: string, merge: string | null): Pipeline {
  const { leadIn, program: written } = splitLeadIn(content)
  const base = merge ? mergeStatements(written, merge) : { program: written, merged: [] as string[] }
  const trimmed = dropMalformed(base.program)
  const placed = placeOrphans(trimmed.program)
  return {
    leadIn,
    program: placed.program,
    placed: placed.placed,
    dropped: trimmed.dropped,
    repaired: base.merged,
    inspection: inspectOpenUI(placed.program, false, trimmed.dropped),
    rendered: renderedNames(trimmed.program),
    renderedFinal: renderedNames(placed.program),
  }
}

/**
 * Everything the renderer needs for a finished reply. Repair statements from
 * the model are used only if the result has fewer issues and nothing that
 * rendered before stops rendering (a "fix" that deletes a section is refused).
 */
export function prepareOpenUI(content: string, repairStatements: string | null): PreparedOpenUI {
  const plain = runPipeline(content, null)
  const strip = (p: Pipeline): PreparedOpenUI => ({
    leadIn: p.leadIn,
    program: p.program,
    placed: p.placed,
    dropped: p.dropped,
    repaired: p.repaired,
    inspection: p.inspection,
  })
  if (!repairStatements) return strip(plain)

  const fixed = runPipeline(content, repairStatements)
  if (fixed.repaired.length === 0 || fixed.inspection.status !== 'ok') return strip(plain)
  if (fixed.inspection.issues.length >= plain.inspection.issues.length) return strip(plain)
  for (const name of plain.rendered) if (!fixed.rendered.has(name)) return strip(plain)
  for (const name of plain.renderedFinal) if (!fixed.renderedFinal.has(name)) return strip(plain)
  return strip(fixed)
}

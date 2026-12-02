import { CircleHelp, Plus, Trash2 } from 'lucide-react'
import Button from '../ui/Button'
import { Switch } from '../ui/Controls'
import { Input, Select } from '../ui/Field'
import type { ReasoningLevel, ReasoningLevelRow } from '../../api/llmProviders'
import { REASONING_LEVELS } from '../../lib/reasoningLevels'


const HELP = 'Levels this model accepts. The API value is sent as reasoning_effort.'

function defaultValue(level: ReasoningLevel): string | null {
  return level === 'off' ? null : level
}

function sorted(rows: ReasoningLevelRow[]): ReasoningLevelRow[] {
  return [...rows].sort((a, b) => REASONING_LEVELS.indexOf(a.level) - REASONING_LEVELS.indexOf(b.level))
}

/**
 * The levels a model allows and the API value sent for each. `null` is "never set"
 * (hosted rows then use provider data); `[]` is switched off.
 */
export default function ReasoningLevelsEditor({
  levels,
  onChange,
}: {
  levels: ReasoningLevelRow[] | null
  onChange: (next: ReasoningLevelRow[]) => void
}) {
  const rows = levels ?? []
  const on = rows.length > 0
  const used = new Set(rows.map((r) => r.level))
  const unused = REASONING_LEVELS.filter((level) => !used.has(level))

  const update = (index: number, patch: Partial<ReasoningLevelRow>) =>
    onChange(rows.map((row, i) => (i === index ? { ...row, ...patch } : row)))

  return (
    <fieldset className="border-0 m-0 p-0 min-w-0">
      <div className="mb-1.5 flex items-center justify-between gap-3">
        <legend className="flex items-center gap-1.5 text-sm font-medium text-ink">
          Reasoning levels
          <span title={HELP} aria-label={HELP} className="inline-flex text-ink-subtle">
            <CircleHelp className="w-3.5 h-3.5" aria-hidden />
          </span>
        </legend>
        <Switch
          checked={on}
          label="Reasoning levels"
          onChange={(next) => onChange(next ? [{ level: 'off', api_value: null }] : [])}
        />
      </div>
      {on && (
        <div className="space-y-2">
          <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_2.25rem] gap-2 text-xs text-ink-muted">
            <span>Level</span>
            <span>API value</span>
          </div>
          {rows.map((row, index) => (
            <div key={row.level} className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_2.25rem] items-center gap-2">
              <Select
                aria-label={`Level ${index + 1}`}
                value={row.level}
                onChange={(e) => {
                  const level = e.target.value as ReasoningLevel
                  onChange(
                    sorted(rows.map((r, i) => (i === index ? { level, api_value: r.api_value ?? defaultValue(level) } : r)))
                  )
                }}
              >
                {REASONING_LEVELS.filter((level) => level === row.level || !used.has(level)).map((level) => (
                  <option key={level} value={level}>
                    {level}
                  </option>
                ))}
              </Select>
              <Input
                aria-label={`API value ${index + 1}`}
                value={row.api_value ?? ''}
                placeholder={row.level === 'off' ? 'Turns reasoning off' : undefined}
                onChange={(e) => update(index, { api_value: e.target.value || (row.level === 'off' ? null : '') })}
              />
              <button
                type="button"
                onClick={() => onChange(rows.filter((_, i) => i !== index))}
                aria-label={`Remove ${row.level}`}
                className="h-9 w-9 shrink-0 inline-flex items-center justify-center rounded-lg text-ink-muted hover:text-status-error hover:bg-status-error-soft"
              >
                <Trash2 className="w-4 h-4" />
              </button>
            </div>
          ))}
          {unused.length > 0 && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              className="rounded-full"
              onClick={() => onChange([...rows, { level: unused[0], api_value: defaultValue(unused[0]) }])}
            >
              <Plus className="w-3.5 h-3.5" aria-hidden /> Add level
            </Button>
          )}
        </div>
      )}
    </fieldset>
  )
}

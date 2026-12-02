import { useMemo, useState } from 'react'
import { ChevronDown, Search } from 'lucide-react'
import type { AgentOption } from '../../api/agents'
import { Select } from '../ui/Field'
import { StatusBadge } from '../ui/Badge'
import { cn } from '../../lib/utils'

interface LlmPickerProps {
  options: AgentOption[]
  value: string
  onChange: (option: AgentOption | null) => void
}

/** Models group by connection id; rows saved before connections existed group by provider. */
function groupKey(option: AgentOption): string {
  return option.connection_id ?? `provider:${option.provider ?? '?'}`
}

interface Group {
  key: string
  label: string
}

/** Provider entries in first-seen order; a repeated connection name gets a (2), (3)… suffix. */
function groupsOf(options: AgentOption[]): Group[] {
  const groups: Group[] = []
  const seen = new Set<string>()
  const nameCount = new Map<string, number>()
  for (const option of options) {
    const key = groupKey(option)
    if (seen.has(key)) continue
    seen.add(key)
    const name = option.connection_name ?? option.provider ?? '?'
    const count = (nameCount.get(name) ?? 0) + 1
    nameCount.set(name, count)
    groups.push({ key, label: count > 1 ? `${name} (${count})` : name })
  }
  return groups
}

const labelClass = 'mb-1.5 block text-[13px] font-medium text-ink'

/**
 * Provider select, then a searchable model combobox limited to that provider. The
 * server already ordered the list by `COALESCE(last_used_at, created_at) DESC`, so
 * within a provider the first four are the suggestion.
 */
export default function LlmPicker({ options, value, onChange }: LlmPickerProps) {
  const selected = options.find((option) => option.id === value) ?? null
  const [chosenGroup, setChosenGroup] = useState<string | null>(null)
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')

  const groups = useMemo(() => groupsOf(options), [options])
  const group = selected ? groupKey(selected) : chosenGroup

  const matches = useMemo(() => {
    if (!group) return []
    const inGroup = options.filter((option) => groupKey(option) === group)
    const needle = query.trim().toLowerCase()
    if (!needle) return inGroup
    return inGroup.filter((option) => `${option.name} ${option.model_id ?? ''}`.toLowerCase().includes(needle))
  }, [options, group, query])

  const suggested = query.trim() ? [] : matches.slice(0, 4)
  const rest = query.trim() ? matches : matches.slice(4)

  const chooseGroup = (key: string) => {
    setChosenGroup(key || null)
    setOpen(false)
    setQuery('')
    if (selected && groupKey(selected) !== key) onChange(null)
  }

  const pick = (option: AgentOption) => {
    onChange(option)
    setOpen(false)
    setQuery('')
  }

  const row = (option: AgentOption) => (
    <li key={option.id}>
      <button
        type="button"
        onClick={() => pick(option)}
        className={cn(
          'flex w-full items-center justify-between gap-3 rounded-md px-2 py-1.5 text-left transition-colors duration-150',
          option.id === value ? 'bg-surface-muted' : 'hover:bg-surface-muted',
        )}
      >
        <span className="min-w-0">
          <span className="block truncate text-[13px] text-ink">{option.name}</span>
          <span className="block truncate font-mono text-[11px] text-ink-subtle">{option.model_id}</span>
        </span>
        <StatusBadge status={option.status ?? 'ready'} size="sm" />
      </button>
    </li>
  )

  return (
    <div className="space-y-3">
      <label className="block">
        <span className={labelClass}>Provider</span>
        <Select aria-label="Provider" value={group ?? ''} onChange={(event) => chooseGroup(event.target.value)}>
          <option value="">Choose a provider</option>
          {groups.map((g) => (
            <option key={g.key} value={g.key}>
              {g.label}
            </option>
          ))}
        </Select>
      </label>

      <div className="relative">
        <span className={labelClass}>Model</span>
        <button
          type="button"
          aria-label={`Model: ${selected ? selected.name : 'choose a verified model'}`}
          disabled={!group}
          onClick={() => setOpen((current) => !current)}
          className="flex w-full items-center justify-between gap-2 rounded-lg border border-line bg-surface px-3 py-2 text-left transition-colors duration-150 hover:border-line-strong focus:outline-none focus:ring-2 focus:ring-ring disabled:cursor-not-allowed disabled:opacity-50"
        >
          <span className={cn('truncate text-sm', selected ? 'text-ink' : 'text-ink-subtle')}>
            {selected ? selected.name : group ? 'Choose a verified model' : 'Choose a provider first'}
          </span>
          <ChevronDown className="h-4 w-4 shrink-0 text-ink-subtle" />
        </button>

        {open && group && (
          <div className="absolute left-0 right-0 z-30 mt-1.5 rounded-xl border border-line bg-surface-raised p-1.5 shadow-menu">
            <div className="mb-1 flex items-center gap-2 rounded-md border border-line px-2 py-1.5">
              <Search className="h-3.5 w-3.5 text-ink-subtle" />
              <input
                autoFocus
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Search models…"
                className="w-full bg-transparent text-[13px] text-ink placeholder:text-ink-subtle focus:outline-none"
              />
            </div>
            <ul className="max-h-64 overflow-y-auto">
              {suggested.length > 0 && (
                <li className="px-2 pt-1.5 font-mono text-[10px] uppercase tracking-wider text-ink-subtle">
                  Suggested
                </li>
              )}
              {suggested.map(row)}
              {rest.length > 0 && (
                <li className="px-2 pt-1.5 font-mono text-[10px] uppercase tracking-wider text-ink-subtle">All</li>
              )}
              {rest.map(row)}
              {matches.length === 0 && (
                <li className="px-2 py-2 text-xs text-ink-subtle">No verified model matches that search.</li>
              )}
            </ul>
          </div>
        )}
      </div>
    </div>
  )
}

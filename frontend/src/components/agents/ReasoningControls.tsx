import { Switch } from '../ui/Controls'
import type { RetryPolicy } from '../../api/agents'

const labelClass = 'mb-1.5 block text-[13px] font-medium text-ink'
const selectClass =
  'w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink focus:outline-none focus:ring-2 focus:ring-ring'

/**
 * Thinking switch (only when the model allows `off`) and an Effort select over the
 * model's other levels. `undefined` is the model default (nothing sent).
 */
export function ReasoningControls({
  levels,
  value,
  onChange,
}: {
  levels: string[]
  value: string | undefined
  onChange: (next: string | undefined) => void
}) {
  if (levels.length === 0) return null
  const hasOff = levels.includes('off')
  const effortLevels = levels.filter((level) => level !== 'off')
  const thinkingOn = value !== 'off'
  return (
    <div className="space-y-4">
      {hasOff && (
        <div className="flex items-center justify-between gap-3">
          <span className="text-[13px] font-medium text-ink">Thinking</span>
          <Switch checked={thinkingOn} label="Thinking" onChange={(next) => onChange(next ? undefined : 'off')} />
        </div>
      )}
      {thinkingOn && effortLevels.length > 0 && (
        <label className="block">
          <span className={labelClass}>Effort</span>
          <select
            aria-label="Effort"
            value={value ?? ''}
            onChange={(event) => onChange(event.target.value || undefined)}
            className={selectClass}
          >
            <option value="">Model default</option>
            {effortLevels.map((level) => (
              <option key={level} value={level}>
                {level}
              </option>
            ))}
          </select>
        </label>
      )}
    </div>
  )
}

const RETRY_OPTIONS: { value: RetryPolicy; label: string }[] = [
  { value: 'default', label: 'Default (Transient errors)' },
  { value: 'transient', label: 'Transient errors' },
  { value: 'all', label: 'All errors' },
]

/** Model call retry policy; Default removes the setting so the platform default applies. */
export function RetryPolicySelect({
  value,
  onChange,
}: {
  value: RetryPolicy | undefined
  onChange: (next: RetryPolicy | undefined) => void
}) {
  return (
    <label className="block">
      <span className={labelClass}>Retry policy</span>
      <select
        aria-label="Retry policy"
        value={value ?? 'default'}
        onChange={(event) => {
          const next = event.target.value as RetryPolicy
          onChange(next === 'default' ? undefined : next)
        }}
        className={selectClass}
      >
        {RETRY_OPTIONS.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </label>
  )
}

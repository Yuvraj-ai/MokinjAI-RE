import { useState } from 'react'
import Button from '../ui/Button'
import { axiosDetail } from '../../api/client'
import type { WebSearchMethod } from '../../api/agents'
import { toast } from '../../lib/toast'
import { deleteSearchCredential, saveSearchCredential } from '../../api/searchCredentials'

interface Props {
  workspaceId: string
  provider: WebSearchMethod
  hasKey: boolean
  /** Called after the stored key changed, so the caller can refetch. */
  onChanged: () => void
}

const inputClass =
  'flex-1 min-w-0 rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink placeholder:text-ink-subtle focus:outline-none focus:ring-2 focus:ring-ring'

/**
 * Add, replace or remove the workspace's key for one web search provider.
 * The key belongs to the workspace, not to an agent, so removing it warns
 * that every agent using the provider loses web search.
 */
export default function SearchKeyControl({ workspaceId, provider, hasKey, onChanged }: Props) {
  const [replacing, setReplacing] = useState(false)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const label = provider.charAt(0).toUpperCase() + provider.slice(1)

  const save = async () => {
    setBusy(true)
    setError(null)
    try {
      await saveSearchCredential(workspaceId, provider, draft.trim())
      setDraft('')
      setReplacing(false)
      toast.success(`${label} key saved`)
      onChanged()
    } catch (err) {
      const detail = axiosDetail(err) ?? `Could not save the ${provider} key.`
      setError(detail)
      toast.error(`Could not save the ${label} key`, detail)
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    const confirmed = window.confirm(
      `Remove the ${provider} API key? Every agent in this workspace that searches with ${provider} loses web search until a new key is saved.`
    )
    if (!confirmed) return
    setBusy(true)
    setError(null)
    try {
      await deleteSearchCredential(workspaceId, provider)
      toast.success(`${label} key removed`)
      onChanged()
    } catch (err) {
      const detail = axiosDetail(err) ?? `Could not remove the ${provider} key.`
      setError(detail)
      toast.error(`Could not remove the ${label} key`, detail)
    } finally {
      setBusy(false)
    }
  }

  const editing = !hasKey || replacing

  return (
    <div className="space-y-1.5">
      {editing ? (
        <div className="flex items-center gap-2">
          <input
            type="password"
            autoComplete="off"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder={hasKey ? `New ${provider} API key` : `${provider} API key`}
            className={inputClass}
          />
          <Button size="sm" loading={busy} disabled={busy || !draft.trim()} onClick={() => void save()}>
            Save key
          </Button>
          {hasKey && (
            <Button
              size="sm"
              variant="ghost"
              disabled={busy}
              onClick={() => {
                setReplacing(false)
                setDraft('')
                setError(null)
              }}
            >
              Cancel
            </Button>
          )}
        </div>
      ) : (
        <div className="flex items-center gap-2">
          <p className="flex-1 text-xs text-status-success">
            {provider.charAt(0).toUpperCase() + provider.slice(1)} API key is stored for this workspace.
          </p>
          <Button size="sm" variant="secondary" disabled={busy} onClick={() => setReplacing(true)}>
            Replace
          </Button>
          <Button size="sm" variant="destructive" loading={busy} disabled={busy} onClick={() => void remove()}>
            Remove
          </Button>
        </div>
      )}
      {error && (
        <p role="alert" className="text-xs text-status-error">
          {error}
        </p>
      )}
    </div>
  )
}

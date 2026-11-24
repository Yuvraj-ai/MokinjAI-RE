import { useCallback, useEffect, useState } from 'react'
import { Globe } from 'lucide-react'
import {
  SEARCH_KEY_PROVIDERS,
  listSearchCredentials,
  type SearchCredential,
} from '../../api/searchCredentials'
import SearchKeyControl from './SearchKeyControl'

const LABELS: Record<string, string> = { tavily: 'Tavily', exa: 'Exa' }

/** Workspace-wide web search keys, one row per hosted provider. */
export default function WebSearchKeys({ workspaceId }: { workspaceId: string }) {
  const [credentials, setCredentials] = useState<SearchCredential[]>([])

  const refresh = useCallback(() => {
    listSearchCredentials(workspaceId)
      .then(setCredentials)
      .catch(() => {})
  }, [workspaceId])

  useEffect(refresh, [refresh])

  return (
    <section className="mt-10" aria-labelledby="web-search-keys">
      <h2 id="web-search-keys" className="text-[13px] font-semibold text-ink">
        Web search keys
      </h2>
      <p className="mt-1 mb-3 text-xs text-ink-muted">
        Used by every agent in this workspace that has web search set to Tavily or Exa. Agents using the model's
        own search need no key.
      </p>
      <div className="divide-y divide-line rounded-xl border border-line bg-surface">
        {SEARCH_KEY_PROVIDERS.map((provider) => (
          <div key={provider} className="flex flex-col gap-2 p-4 sm:flex-row sm:items-center sm:gap-4">
            <span className="flex w-28 shrink-0 items-center gap-2 text-sm text-ink">
              <Globe className="h-4 w-4 text-ink-subtle" aria-hidden /> {LABELS[provider] ?? provider}
            </span>
            <div className="min-w-0 flex-1">
              <SearchKeyControl
                workspaceId={workspaceId}
                provider={provider}
                hasKey={credentials.some((item) => item.provider === provider && item.has_key)}
                onChanged={refresh}
              />
            </div>
          </div>
        ))}
      </div>
    </section>
  )
}

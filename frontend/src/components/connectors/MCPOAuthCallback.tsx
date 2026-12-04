import { useEffect, useRef, useState } from 'react'
import { finishConnectorSignIn } from '../../api/connectors'
import { listWorkspaces } from '../../api/workspaces'
import { axiosDetail } from '../../api/client'
import { Callout, Spinner } from '../ui/Feedback'

export default function MCPOAuthCallback() {
  const started = useRef(false)
  const [params] = useState(() => new URLSearchParams(window.location.search))
  const state = params.get('state') ?? ''
  const [result, setResult] = useState<{ error: boolean; message: string } | null>(
    state ? null : { error: true, message: 'Return to Connectors and start sign-in again.' },
  )

  useEffect(() => {
    if (started.current) return
    started.current = true
    const code = params.get('code') ?? ''
    const error = params.has('error')
    window.history.replaceState(null, '', window.location.pathname)
    if (!state) return
    void listWorkspaces().then(async (workspaces) => {
      if (!workspaces.length) throw new Error('Workspace unavailable')
      await finishConnectorSignIn(workspaces[0].id, { state, code, error })
      setResult({
        error,
        message: error ? 'Authorization was declined. You can retry in Connectors.' :
          'You can close this tab. Mokinjay is testing the connection in the original tab.',
      })
    }).catch((failure: unknown) => {
      setResult({ error: true, message: axiosDetail(failure) ?? 'Return to Connectors and start sign-in again.' })
    })
  }, [params, state])

  return (
    <div className="mx-auto max-w-lg px-6 py-10">
      {result
        ? <Callout tone={result.error ? 'danger' : 'success'}
            title={result.error ? 'Sign-in could not finish' : 'Authorization received'}>{result.message}</Callout>
        : <div role="status" className="flex items-center gap-2 text-sm text-ink-muted"><Spinner /> Completing sign-in…</div>}
    </div>
  )
}

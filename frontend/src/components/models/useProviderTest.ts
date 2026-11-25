import { useCallback, useRef, useState } from 'react'
import type { ConnectionField, ProviderTestResponse } from '../../api/llmProviders'

export type TestPhase = 'idle' | 'testing' | 'needsSaveAnyway' | 'connectionFailed' | 'saved'
export type TestLabel = 'Test connection' | 'Testing…' | 'Save anyway'

export interface RowResult {
  ok: boolean
  error: string | null
  /** The connection failed first, so this model was never tried. */
  untested?: boolean
}

export function requestErrorMessage(error: unknown): string {
  const data = (error as { response?: { data?: { detail?: unknown } } })?.response?.data
  const detail = data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail[0] && typeof detail[0].msg === 'string') return detail[0].msg
  return error instanceof Error ? error.message : 'Request failed'
}

/** Drives the form's main button: Test connection -> (Save anyway) -> saved. */
export function useProviderTest(execute: (saveAnyway: boolean) => Promise<ProviderTestResponse>) {
  const [phase, setPhase] = useState<TestPhase>('idle')
  const [response, setResponse] = useState<ProviderTestResponse | null>(null)
  const [requestError, setRequestError] = useState<string | null>(null)
  const phaseRef = useRef<TestPhase>('idle')
  const token = useRef(0)

  const update = useCallback((next: TestPhase) => {
    phaseRef.current = next
    setPhase(next)
  }, [])

  const reset = useCallback(() => {
    token.current += 1
    setResponse(null)
    setRequestError(null)
    update('idle')
  }, [update])

  const run = useCallback(
    async (saveAnyway = false): Promise<ProviderTestResponse | null> => {
      const mine = ++token.current
      const previous = phaseRef.current === 'testing' ? 'idle' : phaseRef.current
      update('testing')
      setRequestError(null)
      try {
        const result = await execute(saveAnyway)
        // A save is real even if the form was edited meanwhile: never drop it.
        if (mine !== token.current && !result.saved) return null
        setResponse(result)
        if (result.saved) update('saved')
        else if (!result.connection.ok) update('connectionFailed')
        else update('needsSaveAnyway')
        return result
      } catch (error) {
        if (mine !== token.current) return null
        setRequestError(requestErrorMessage(error))
        update(previous)
        return null
      }
    },
    [execute, update]
  )

  const label: TestLabel =
    phase === 'testing' ? 'Testing…' : phase === 'needsSaveAnyway' ? 'Save anyway' : 'Test connection'
  const results = response?.models ?? []
  const failedCount = results.filter((m) => !m.ok).length
  const rowResults: Record<number, RowResult> = {}
  const connectionFailed = response !== null && !response.connection.ok
  for (const m of results) rowResults[m.index] = { ok: m.ok, error: m.error, untested: connectionFailed || undefined }
  const connectionField: ConnectionField | null =
    response && !response.connection.ok ? response.connection.field : null

  return {
    phase,
    label,
    response,
    requestError,
    rowResults,
    failedCount,
    allFailed: results.length > 0 && failedCount === results.length,
    connectionField,
    connectionError: response && !response.connection.ok ? response.connection.error : null,
    run,
    reset,
  }
}

import { useEffect, useRef, useState } from 'react'
import { IosSharpSpinner } from '../ui/Spinner'
import CodeMirror from '@uiw/react-codemirror'
import { python } from '@codemirror/lang-python'
import { indentWithTab } from '@codemirror/commands'
import { keymap } from '@codemirror/view'
import { useThemeStore } from '../../store/themeStore'
import { toast } from '../../lib/toast'
import {
  createTool,
  parameterTypeLabel,
  updateTool,
  validateTool,
  type Tool,
  type ToolValidation,
} from '../../api/tools'
import { axiosDetail } from '../../api/client'
import SchemaPreview from '../structured-output/SchemaPreview'

const EXAMPLE = `def get_weather(city: str, units: str = "metric") -> str:
    """Report the current weather for a city.

    Args:
        city: The city to report on, e.g. Lisbon.
        units: Either "metric" or "imperial".
    """
    # The body runs in the sandbox. Return the text the model should see.
    return f"{city}: 18 degrees ({units})"
`

interface Props {
  workspaceId: string
  /** null starts a new tool. */
  tool: Tool | null
  onSaved: (tool: Tool) => void
  onClose: () => void
}

/** The code box, and beneath it what the code describes, recomputed as it is typed. */
export default function ToolEditor({ workspaceId, tool, onSaved, onClose }: Props) {
  const { dark } = useThemeStore()
  const [code, setCode] = useState(tool?.code ?? EXAMPLE)
  const [validation, setValidation] = useState<ToolValidation | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // Debounced, not queued. The counter is what stops a slow response for older text
  // from overwriting a fast one for newer text.
  const latest = useRef(0)

  useEffect(() => {
    if (!code.trim()) {
      setValidation(null)
      return
    }
    const request = ++latest.current
    const timer = setTimeout(() => {
      validateTool(workspaceId, code)
        .then((result) => {
          if (request === latest.current) setValidation(result)
        })
        .catch(() => {
          if (request === latest.current) setValidation(null)
        })
    }, 400)
    return () => clearTimeout(timer)
  }, [code, workspaceId])

  const save = async () => {
    setSaving(true)
    setError(null)
    try {
      const saved = tool
        ? await updateTool(workspaceId, tool.id, code)
        : await createTool(workspaceId, code)
      toast.success(tool ? 'Tool saved' : 'Tool created', saved.name)
      onSaved(saved)
    } catch (caught: unknown) {
      const detail = axiosDetail(caught) || 'Could not save this tool'
      setError(detail)
      toast.error('Could not save the tool', detail)
    } finally {
      setSaving(false)
    }
  }

  const schema = validation?.valid ? validation.schema : null

  return (
    <div className="mb-8 rounded-xl border border-line dark:border-line bg-surface dark:bg-surface p-5">
      <div className="flex items-end justify-between gap-4 mb-3">
        <div className="min-w-0">
          <div className="font-display text-2xl text-ink truncate">
            {tool ? tool.name : 'New tool'}
          </div>
          <p className="text-xs font-body text-ink-muted mt-1">
            One Python function. Its docstring and type hints become the schema the model sees.
          </p>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <button
            onClick={() => setCode(EXAMPLE)}
            className="rounded-lg border border-line dark:border-line px-3 py-1.5 text-xs font-body text-ink-muted"
          >
            Reset example
          </button>
          <button
            onClick={onClose}
            className="rounded-lg border border-line dark:border-line px-3 py-1.5 text-xs font-body text-ink-muted"
          >
            Close
          </button>
          <button
            onClick={() => void save()}
            disabled={saving || !validation?.valid}
            className="inline-flex items-center gap-2 rounded-lg bg-primary px-4 py-1.5 text-sm font-body font-medium text-primary-fg disabled:opacity-60"
          >
            {saving && <IosSharpSpinner className="w-3.5 h-3.5" />} Save
          </button>
        </div>
      </div>

      <div className="overflow-hidden rounded-lg border border-line dark:border-line bg-surface-muted">
        <CodeMirror
          value={code}
          height="320px"
          theme={dark ? 'dark' : 'light'}
          extensions={[python(), keymap.of([indentWithTab])]}
          onChange={(value) => setCode(value)}
          basicSetup={{
            lineNumbers: true,
            bracketMatching: true,
            closeBrackets: true,
            indentOnInput: true,
            autocompletion: true,
            foldGutter: true,
            highlightActiveLine: true,
            tabSize: 4,
          }}
          className="text-[13px] font-mono leading-relaxed"
        />
      </div>

      {error && (
        <p className="mt-3 text-sm font-body text-status-error whitespace-pre-wrap">{error}</p>
      )}

      <div className="mt-4 space-y-3">
        {validation === null && (
          <p className="text-xs font-body text-ink-muted">Checking the code…</p>
        )}

        {validation && !validation.valid && (
          <div className="rounded-lg border border-status-error/40 bg-status-error/5 px-3 py-2.5">
            <p className="text-[11px] font-body font-medium text-status-error mb-1">
              This is not a tool yet
            </p>
            <ul className="space-y-1">
              {validation.errors.map((message) => (
                <li key={message} className="text-xs font-body text-status-error">
                  {message}
                </li>
              ))}
            </ul>
          </div>
        )}

        {schema && (
          <>
            <div className="rounded-lg border border-line dark:border-line px-3 py-2.5">
              <p className="text-[10px] uppercase tracking-wider font-semibold text-ink-muted mb-1">
                Description the model sees
              </p>
              <p className="text-sm font-body text-ink">
                {schema.description}
              </p>
            </div>

            <table className="w-full text-left">
              <thead>
                <tr className="text-[10px] uppercase tracking-wider text-ink-muted">
                  <th className="pb-1 font-semibold">Parameter</th>
                  <th className="pb-1 font-semibold">Type</th>
                  <th className="pb-1 font-semibold">Required</th>
                  <th className="pb-1 font-semibold">Description</th>
                </tr>
              </thead>
              <tbody>
                {schema.parameters.map((parameter) => (
                  <tr
                    key={parameter.name}
                    className="border-t border-line"
                  >
                    <td className="py-1.5 font-mono text-xs text-ink">
                      {parameter.name}
                    </td>
                    <td className="py-1.5 font-mono text-xs text-ink-muted">
                      {parameterTypeLabel(parameter)}
                    </td>
                    <td className="py-1.5 font-body text-xs text-ink-muted">
                      {parameter.required ? 'yes' : 'no'}
                    </td>
                    <td className="py-1.5 font-body text-xs text-ink-muted">
                      {parameter.description}
                    </td>
                  </tr>
                ))}
                {schema.parameters.length === 0 && (
                  <tr>
                    <td colSpan={4} className="py-2 text-xs font-body text-ink-muted">
                      This tool takes no parameters.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>

            <p className="text-xs font-body text-ink-muted">
              Returns <span className="font-mono">{schema.returns}</span>
            </p>

            <SchemaPreview schema={schema.input_schema} />
          </>
        )}
      </div>
    </div>
  )
}

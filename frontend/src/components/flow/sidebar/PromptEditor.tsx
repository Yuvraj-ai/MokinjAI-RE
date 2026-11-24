import { useCallback, useEffect, useMemo, useState } from 'react'
import { Check, Copy, Maximize2, Minimize2, Redo2, Search, Undo2, WrapText, X } from 'lucide-react'
import type { EditorView } from '@codemirror/view'
import { openSearchPanel } from '@codemirror/search'
import { redo, undo } from '@codemirror/commands'
import { createPrompt, updatePrompt, type PromptTemplate } from '../../../api/prompts'
import { toast } from '../../../lib/toast'
import Button from '../../ui/Button'
import PromptTextEditor, { type CursorPosition } from '../../prompts/PromptTextEditor'
import { detectVariables, estimateTokens, textStats } from '../../../lib/promptText'

interface PromptEditorProps {
  workspaceId: string
  prompt: PromptTemplate | null
  onClose: () => void
  onSaved: (prompt: PromptTemplate) => void
}

interface Variable {
  name: string
  compulsory: boolean
}

function ToolbarButton({
  label,
  shortcut,
  active,
  onClick,
  children,
}: {
  label: string
  shortcut?: string
  active?: boolean
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      aria-pressed={active}
      title={shortcut ? `${label} (${shortcut})` : label}
      className={`inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-xs transition-colors ${
        active ? 'bg-surface-muted text-ink' : 'text-ink-muted hover:bg-surface-muted hover:text-ink'
      }`}
    >
      {children}
    </button>
  )
}

export default function PromptEditor({ workspaceId, prompt, onClose, onSaved }: PromptEditorProps) {
  const [name, setName] = useState(prompt?.name || '')
  const [description, setDescription] = useState(prompt?.description || '')
  const [content, setContent] = useState(prompt?.content || '')
  const [variables, setVariables] = useState<Variable[]>([])
  const [saving, setSaving] = useState(false)
  const [fullScreen, setFullScreen] = useState(false)
  const [wrap, setWrap] = useState(true)
  const [copied, setCopied] = useState(false)
  const [view, setView] = useState<EditorView | null>(null)
  const [cursor, setCursor] = useState<CursorPosition>({ line: 1, col: 1 })

  const dirty =
    name !== (prompt?.name || '') ||
    description !== (prompt?.description || '') ||
    content !== (prompt?.content || '')

  useEffect(() => {
    const detected = detectVariables(content)
    setVariables((prev) => {
      const existing = new Map(prev.map((v) => [v.name, v.compulsory]))
      return detected.map((variable) => ({ name: variable, compulsory: existing.get(variable) ?? false }))
    })
  }, [content])

  const handleSave = async () => {
    if (!name.trim() || !content.trim()) return
    setSaving(true)
    try {
      const body = { name: name.trim(), description: description.trim() || undefined, content }
      const saved = prompt
        ? await updatePrompt(workspaceId, prompt.id, body)
        : await createPrompt(workspaceId, body)
      toast.success(prompt ? 'Prompt saved' : 'Prompt created', saved.name)
      onSaved(saved)
    } catch (err) {
      toast.error('Could not save the prompt', name.trim())
      console.error('Failed to save prompt:', err)
    } finally {
      setSaving(false)
    }
  }

  const runCommand = (command: (target: EditorView) => boolean) => {
    if (!view) return
    command(view)
    view.focus()
  }

  const copyAll = async () => {
    try {
      await navigator.clipboard.writeText(content)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch (err) {
      console.error('Copy failed:', err)
    }
  }

  const toggleCompulsory = (varName: string) => {
    setVariables((prev) => prev.map((v) => (v.name === varName ? { ...v, compulsory: !v.compulsory } : v)))
  }

  const removeVariable = (varName: string) => {
    setContent((prev) => prev.split(`{${varName}}`).join(''))
  }

  // Clicking outside must not throw away an unsaved prompt.
  const handleBackdrop = () => {
    if (!dirty) onClose()
  }

  const onCursor = useCallback((position: CursorPosition) => setCursor(position), [])
  const stats = useMemo(() => textStats(content), [content])
  const tokenCount = estimateTokens(content)

  const controlClass =
    'w-full rounded-lg border border-line bg-surface px-3 py-1.5 text-sm text-ink placeholder:text-ink-subtle focus:outline-none focus:ring-2 focus:ring-ring transition-colors'

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center">
      <div className="absolute inset-0 bg-black/40 dark:bg-black/60" onClick={handleBackdrop} />
      <div
        role="dialog"
        aria-modal="true"
        aria-label={prompt ? 'Edit prompt' : 'New prompt'}
        className={`relative flex flex-col overflow-hidden bg-surface border-line shadow-drawer animate-scale-in ${
          fullScreen ? 'h-full w-full' : 'h-[90vh] w-[min(92vw,1400px)] rounded-2xl border'
        }`}
      >
        {/* Header: title, name and description on one row */}
        <div className="flex items-center gap-3 border-b border-line px-5 py-3">
          <h2 className="shrink-0 text-[15px] font-semibold text-ink">{prompt ? 'Edit Prompt' : 'New Prompt'}</h2>
          <input
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Prompt name"
            aria-label="Name"
            className={controlClass + ' max-w-xs'}
          />
          <input
            type="text"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Brief description…"
            aria-label="Description"
            className={controlClass + ' flex-1'}
          />
          <button
            type="button"
            onClick={() => setFullScreen((value) => !value)}
            aria-label={fullScreen ? 'Exit full screen' : 'Full screen'}
            title={fullScreen ? 'Exit full screen' : 'Full screen'}
            className="rounded-md p-1.5 text-ink-subtle transition-colors hover:bg-surface-muted hover:text-ink"
          >
            {fullScreen ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
          </button>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="rounded-md p-1.5 text-ink-subtle transition-colors hover:bg-surface-muted hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Toolbar */}
        <div className="flex items-center gap-1 border-b border-line bg-surface-muted/40 px-3 py-1.5">
          <ToolbarButton label="Find and replace" shortcut="Ctrl+F" onClick={() => runCommand(openSearchPanel)}>
            <Search className="h-3.5 w-3.5" /> Find
          </ToolbarButton>
          <ToolbarButton label="Wrap lines" active={wrap} onClick={() => setWrap((value) => !value)}>
            <WrapText className="h-3.5 w-3.5" /> Wrap
          </ToolbarButton>
          <ToolbarButton label="Copy all" onClick={copyAll}>
            {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
            {copied ? 'Copied' : 'Copy'}
          </ToolbarButton>
          <span className="mx-1 h-4 w-px bg-line" aria-hidden />
          <ToolbarButton label="Undo" shortcut="Ctrl+Z" onClick={() => runCommand(undo)}>
            <Undo2 className="h-3.5 w-3.5" />
          </ToolbarButton>
          <ToolbarButton label="Redo" shortcut="Ctrl+Shift+Z" onClick={() => runCommand(redo)}>
            <Redo2 className="h-3.5 w-3.5" />
          </ToolbarButton>
          <span className="ml-auto text-[11px] text-ink-subtle">
            Ctrl+F find · Ctrl+H replace · Ctrl+D select next match
          </span>
        </div>

        {/* Editor and variables */}
        <div className="flex min-h-0 flex-1">
          <div className="min-w-0 flex-1">
            <PromptTextEditor
              value={content}
              onChange={setContent}
              wrap={wrap}
              placeholder="Write your system prompt here. Use {variable_name} for variables…"
              onReady={setView}
              onCursor={onCursor}
            />
          </div>
          <aside className="w-56 shrink-0 overflow-y-auto border-l border-line px-4 py-3">
            <p className="mb-2 text-[13px] font-medium text-ink">Variables</p>
            {variables.length === 0 && (
              <p className="text-xs italic text-ink-subtle">No variables detected. Write {'{name}'} to add one.</p>
            )}
            <div className="space-y-1.5">
              {variables.map((v) => (
                <div key={v.name} className="flex items-center gap-2 text-xs">
                  <button
                    onClick={() => toggleCompulsory(v.name)}
                    aria-label={v.compulsory ? 'Compulsory' : 'Optional'}
                    title={v.compulsory ? 'Compulsory' : 'Optional'}
                    className={`h-3 w-3 shrink-0 rounded-full border transition-colors ${
                      v.compulsory ? 'border-primary bg-primary' : 'border-line-strong bg-transparent'
                    }`}
                  />
                  <span className="truncate font-mono text-ink">{`{${v.name}}`}</span>
                  <button
                    onClick={() => removeVariable(v.name)}
                    aria-label={`Remove {${v.name}}`}
                    className="ml-auto text-ink-subtle hover:text-status-error"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </div>
              ))}
            </div>
          </aside>
        </div>

        {/* Status bar and actions */}
        <div className="flex items-center justify-between gap-4 border-t border-line px-5 py-2.5">
          <div className="flex items-center gap-4 font-mono text-[11.5px] text-ink-muted" aria-live="polite">
            <span>
              Ln {cursor.line}, Col {cursor.col}
            </span>
            <span>{stats.lines.toLocaleString()} lines</span>
            <span>{stats.words.toLocaleString()} words</span>
            <span>{stats.chars.toLocaleString()} chars</span>
            <span title="Live estimate while typing. The saved prompt shows the exact tiktoken count.">
              ~{tokenCount.toLocaleString()} tokens
            </span>
            {dirty && <span className="text-status-warning">Unsaved changes</span>}
          </div>
          <div className="flex items-center gap-2">
            <Button variant="ghost" size="sm" onClick={onClose}>
              Discard
            </Button>
            <Button size="sm" loading={saving} disabled={!name.trim() || !content.trim()} onClick={handleSave}>
              Save
            </Button>
          </div>
        </div>
      </div>
    </div>
  )
}

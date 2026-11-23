import { useMemo } from 'react'
import CodeMirror from '@uiw/react-codemirror'
import { markdown } from '@codemirror/lang-markdown'
import { search } from '@codemirror/search'
import { Prec } from '@codemirror/state'
import {
  Decoration,
  EditorView,
  MatchDecorator,
  ViewPlugin,
  type DecorationSet,
  type ViewUpdate,
} from '@codemirror/view'
import { useThemeStore } from '../../store/themeStore'

/** Marks `{name}` placeholders, the same pattern `detectVariables` reads. */
const variableMarks = new MatchDecorator({
  regexp: /\{[a-zA-Z_][a-zA-Z0-9_]*\}/g,
  decoration: Decoration.mark({ class: 'cm-prompt-var' }),
})

const variableHighlighter = ViewPlugin.fromClass(
  class {
    decorations: DecorationSet
    constructor(view: EditorView) {
      this.decorations = variableMarks.createDeco(view)
    }
    update(update: ViewUpdate) {
      this.decorations = variableMarks.updateDeco(update, this.decorations)
    }
  },
  { decorations: (plugin) => plugin.decorations }
)

const editorTheme = EditorView.theme({
  '&': { height: '100%', fontSize: '13px', backgroundColor: 'var(--surface)' },
  '.cm-gutters': { backgroundColor: 'var(--surface)', borderRight: '1px solid var(--line)' },
  '&.cm-focused': { outline: 'none' },
  '.cm-scroller': { fontFamily: 'var(--font-mono, ui-monospace, monospace)', lineHeight: '1.65' },
  '.cm-content': { padding: '12px 0' },
  '.cm-line': { padding: '0 16px 0 8px' },
  '.cm-prompt-var': {
    borderRadius: '3px',
    padding: '0 1px',
    backgroundColor: 'rgba(217, 119, 6, 0.16)',
    color: 'rgb(217, 119, 6)',
    fontWeight: '600',
  },
  '.cm-panels': { fontSize: '12.5px', backgroundColor: 'var(--surface)', color: 'var(--text)' },
  '.cm-panels.cm-panels-top': { borderBottom: '1px solid var(--line)' },
  '.cm-panel.cm-search': {
    padding: '8px 12px 8px 12px',
    display: 'flex',
    flexWrap: 'wrap',
    alignItems: 'center',
    gap: '6px',
  },
  '.cm-panel.cm-search br': { flexBasis: '100%', height: 0, content: '""' },
  '.cm-panel.cm-search input.cm-textfield': {
    margin: 0,
    width: '260px',
    padding: '4px 8px',
    borderRadius: '6px',
    border: '1px solid var(--line)',
    backgroundColor: 'var(--surface)',
    color: 'var(--text)',
    fontSize: '12.5px',
    outline: 'none',
  },
  '.cm-panel.cm-search input.cm-textfield:focus': { boxShadow: '0 0 0 2px var(--ring)' },
  '.cm-panel.cm-search button.cm-button': {
    margin: 0,
    padding: '4px 10px',
    borderRadius: '6px',
    border: '1px solid var(--line)',
    backgroundImage: 'none',
    backgroundColor: 'var(--surface-muted)',
    color: 'var(--text)',
    fontSize: '12px',
    textTransform: 'capitalize',
    cursor: 'pointer',
  },
  '.cm-panel.cm-search button.cm-button:hover': { borderColor: 'var(--line-strong)' },
  '.cm-panel.cm-search label': {
    margin: 0,
    display: 'inline-flex',
    alignItems: 'center',
    gap: '4px',
    color: 'var(--text-muted)',
    fontSize: '12px',
  },
  '.cm-panel.cm-search [name=close]': {
    position: 'absolute',
    top: '6px',
    right: '10px',
    fontSize: '16px',
    color: 'var(--text-muted)',
    cursor: 'pointer',
  },
})

export interface CursorPosition {
  line: number
  col: number
}

interface Props {
  value: string
  onChange: (value: string) => void
  wrap: boolean
  placeholder?: string
  onReady?: (view: EditorView) => void
  onCursor?: (position: CursorPosition) => void
}

/** CodeMirror for long system prompts: Markdown highlighting, `{variable}`
 * marks, find/replace (Ctrl+F / Ctrl+H), history and line numbers. */
export default function PromptTextEditor({ value, onChange, wrap, placeholder, onReady, onCursor }: Props) {
  const { dark } = useThemeStore()

  const extensions = useMemo(() => {
    const cursor = EditorView.updateListener.of((update) => {
      if (!onCursor || !(update.selectionSet || update.docChanged)) return
      const head = update.state.selection.main.head
      const line = update.state.doc.lineAt(head)
      onCursor({ line: line.number, col: head - line.from + 1 })
    })
    return [
      markdown(),
      search({ top: true }),
      variableHighlighter,
      Prec.highest(editorTheme),
      cursor,
      ...(wrap ? [EditorView.lineWrapping] : []),
    ]
  }, [wrap, onCursor])

  return (
    <CodeMirror
      value={value}
      height="100%"
      className="h-full"
      theme={dark ? 'dark' : 'light'}
      placeholder={placeholder}
      extensions={extensions}
      onChange={onChange}
      onCreateEditor={(view) => onReady?.(view)}
      basicSetup={{
        lineNumbers: true,
        foldGutter: false,
        highlightActiveLine: true,
        highlightSelectionMatches: true,
        bracketMatching: true,
        closeBrackets: false,
        autocompletion: false,
        searchKeymap: true,
        history: true,
        tabSize: 2,
      }}
    />
  )
}

import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import ModelRow, { type ModelDraft } from './ModelRow'
import type { LlmProvider } from '../../api/llmProfiles'
import { applyFieldEdit, applyInputsEdit, applyLevelsEdit } from './applyFieldEdit'

vi.hoisted(() => {
  window.matchMedia ??= ((query: string) =>
    ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList)
})

afterEach(cleanup)

const draft: ModelDraft = {
  key: 'k1',
  id: null,
  model_id: 'gpt-4o',
  name: 'GPT-4o',
  context_window: '',
  compaction_at_tokens: '',
  max_output_tokens: '',
  input_price_per_million: '1',
  output_price_per_million: '2',
  cache_price_per_million: '0',
  input_image: false,
}

function Harness({ onRemove = () => {}, onChange = vi.fn(), onInputsChange = vi.fn(), model = draft }) {
  const [open, setOpen] = useState(false)
  return (
    <ModelRow
      model={model}
      kind="custom"
      expanded={open}
      onToggle={() => setOpen((v) => !v)}
      onChange={onChange}
      onInputsChange={onInputsChange}
      onRemove={onRemove}
    />
  )
}

describe('ModelRow', () => {
  it('expands and collapses the detail fields', () => {
    render(<Harness />)
    expect(screen.queryByLabelText('Context window')).toBeNull()
    fireEvent.click(screen.getByLabelText('Expand GPT-4o'))
    expect(screen.getByLabelText('Context window')).toBeTruthy()
    expect(screen.getByLabelText('Input / 1M')).toBeTruthy()
    fireEvent.click(screen.getByLabelText('Collapse GPT-4o'))
    expect(screen.queryByLabelText('Context window')).toBeNull()
  })

  it('emits field changes', () => {
    const onChange = vi.fn()
    render(<Harness onChange={onChange} />)
    fireEvent.change(screen.getByLabelText('Display name'), { target: { value: 'New' } })
    expect(onChange).toHaveBeenCalledWith('name', 'New')
    fireEvent.click(screen.getByLabelText('Expand GPT-4o'))
    fireEvent.change(screen.getByLabelText('Context window'), { target: { value: '128000' } })
    expect(onChange).toHaveBeenCalledWith('context_window', '128000')
  })

  it('wraps the header on a narrow screen so the inputs keep their width', () => {
    render(<Harness />)
    const modelId = screen.getByLabelText('Model ID')
    const row = modelId.closest('div.flex-wrap') as HTMLElement
    expect(row).not.toBeNull()
    expect((modelId.parentElement as HTMLElement).className).toContain('basis-full')
    const actions = screen.getByLabelText('Expand GPT-4o').parentElement as HTMLElement
    expect(actions.className).toContain('order-first')
    expect(actions.className).toContain('w-full')
    expect(row.contains(actions)).toBe(true)
  })

  it('calls onRemove from the delete button', () => {
    const onRemove = vi.fn()
    render(<Harness onRemove={onRemove} />)
    fireEvent.click(screen.getByLabelText('Remove GPT-4o'))
    expect(onRemove).toHaveBeenCalledOnce()
  })

  it('labels its buttons with the model ID when the name is empty', () => {
    render(
      <ModelRow
        model={{ ...draft, name: '' }}
        expanded={false}
        onToggle={() => {}}
        onChange={() => {}}
        onInputsChange={() => {}}
        kind="custom"
        onRemove={() => {}}
      />
    )
    expect(screen.getByLabelText('Expand gpt-4o')).toBeTruthy()
    expect(screen.getByLabelText('Remove gpt-4o')).toBeTruthy()
  })

  it('shows a saved failed status with its error', () => {
    render(
      <ModelRow
        model={{ ...draft, savedStatus: 'failed', savedError: 'model not found' }}
        expanded={false}
        onToggle={() => {}}
        onChange={() => {}}
        onInputsChange={() => {}}
        kind="custom"
        onRemove={() => {}}
      />
    )
    expect(screen.getByText('Failed')).toBeTruthy()
    expect(screen.getByText('model not found')).toBeTruthy()
  })
  it('shows a neutral Not tested chip for untested rows', () => {
    render(
      <ModelRow
        model={draft}
        expanded={false}
        result={{ ok: false, error: 'Not tested because the connection failed', untested: true }}
        onToggle={() => {}}
        onChange={() => {}}
        onInputsChange={() => {}}
        kind="custom"
        onRemove={() => {}}
      />
    )
    const chip = screen.getByText('Not tested')
    expect(chip.className).toContain('text-ink-subtle')
    expect(screen.queryByText('Failed')).toBeNull()
    expect(screen.getByText('Not tested because the connection failed').className).not.toContain('text-status-error')
  })
  const hosted: ModelDraft = {
    ...draft,
    id: 'm1',
    context_window: '200000',
    sources: { limits: 'openrouter', prices: 'anthropic' },
    default_window: false,
  }
  const rowFor = (model: ModelDraft, expanded: boolean, kind: LlmProvider = 'openai') => (
    <ModelRow
      model={model}
      kind={kind}
      expanded={expanded}
      onToggle={() => {}}
      onChange={() => {}}
      onInputsChange={() => {}}
      onRemove={() => {}}
      modelIdReadOnly
    />
  )

  it('shows plain source lines only when expanded', () => {
    const { rerender } = render(rowFor(hosted, false))
    expect(screen.queryByText('source: openrouter')).toBeNull()
    rerender(rowFor(hosted, true))
    const limits = screen.getByText('source: openrouter')
    const prices = screen.getByText('source: anthropic')
    for (const el of [limits, prices]) {
      expect(el.className).toBe('text-[10.5px] text-ink-subtle')
      expect(el.children.length).toBe(0)
    }
    expect((screen.getByLabelText('Model ID') as HTMLInputElement).readOnly).toBe(true)
  })

  it('omits a source line when its source is absent and shows the default-window note', () => {
    render(rowFor({ ...hosted, sources: { prices: 'openai' }, default_window: true }, true))
    expect(screen.queryByText(/source: openrouter/)).toBeNull()
    expect(screen.getByText('source: openai')).toBeTruthy()
    const note = screen.getByText('context window not confirmed — default 120,000 used')
    expect(note.className).toBe('text-[10.5px] text-ink-subtle')
  })

  it('shows a neutral Retired chip', () => {
    render(rowFor({ ...hosted, savedStatus: 'retired' }, false))
    expect(screen.getByText('Retired').className).toContain('bg-surface-muted text-ink-subtle')
  })

  it('drops limits (and default_window) on a limit edit and keeps prices', () => {
    const edited = applyFieldEdit({ ...hosted, default_window: true }, 'context_window', '1000')
    expect(edited.sources).toEqual({ prices: 'anthropic' })
    expect(edited.default_window).toBe(false)
    const out = applyFieldEdit({ ...hosted, default_window: true }, 'max_output_tokens', '5')
    expect(out.sources).toEqual({ prices: 'anthropic' })
    expect(out.default_window).toBe(true)
    expect(applyFieldEdit(hosted, 'input_price_per_million', '3').sources).toEqual({ limits: 'openrouter' })
  })

  it('shows a fixed Text input and an unchecked Image input checkbox in the expanded row', () => {
    const { rerender } = render(rowFor(draft, false, 'custom'))
    expect(screen.queryByLabelText('Image input')).toBeNull()
    rerender(rowFor(draft, true, 'custom'))
    const text = screen.getByLabelText('Text') as HTMLButtonElement
    expect(text.getAttribute('aria-checked')).toBe('true')
    expect(text.disabled).toBe(true)
    expect(screen.getByLabelText('Image input').getAttribute('aria-checked')).toBe('false')
  })

  it('calls onInputsChange when the Image input checkbox is toggled', () => {
    const onInputsChange = vi.fn()
    render(<Harness onInputsChange={onInputsChange} />)
    fireEvent.click(screen.getByLabelText('Expand GPT-4o'))
    fireEvent.click(screen.getByLabelText('Image input'))
    expect(onInputsChange).toHaveBeenCalledWith(true)
  })

  it('shows the Image input checkbox as checked for an image model', () => {
    render(rowFor({ ...hosted, input_image: true }, true))
    expect(screen.getByLabelText('Image input').getAttribute('aria-checked')).toBe('true')
  })

  it('shows plain source text for a sourced Inputs value, and none for Custom', () => {
    const { rerender } = render(rowFor({ ...hosted, sources: { inputs: 'langchain' } }, true))
    const line = screen.getByText('source: langchain')
    expect(line.className).toBe('text-[10.5px] text-ink-subtle')
    rerender(rowFor({ ...draft }, true, 'custom'))
    expect(screen.queryByText(/^source:/)).toBeNull()
  })

  it('shows the unconfirmed note for a flagged hosted row only', () => {
    const flagged = { ...hosted, sources: {}, inputs_unconfirmed: true }
    const { rerender } = render(rowFor(flagged, true, 'openai'))
    const note = screen.getByText(/Inputs not confirmed/)
    expect(note.textContent).toBe(
      'Inputs not confirmed: treated as text only until you tick Image input or sync.'
    )
    // Still small and colourless like the provenance lines, but a readable grey.
    expect(note.className).toBe('text-[11px] text-ink-muted')
    rerender(rowFor(flagged, true, 'custom'))
    expect(screen.queryByText(/Inputs not confirmed/)).toBeNull()
  })

  it('applyInputsEdit stores the value, drops the inputs source and clears the flag', () => {
    const start: ModelDraft = {
      ...hosted,
      sources: { limits: 'openai', inputs: 'openrouter' },
      inputs_unconfirmed: true,
      input_image: false,
    }
    const edited = applyInputsEdit(start, true)
    expect(edited.input_image).toBe(true)
    expect(edited.sources).toEqual({ limits: 'openai' })
    expect(edited.inputs_unconfirmed).toBe(false)
    expect(applyFieldEdit(start, 'context_window', '5').sources).toEqual({ inputs: 'openrouter' })
  })
})

describe('applyLevelsEdit', () => {
  it('stores the levels and drops the reasoning source', () => {
    const next = applyLevelsEdit({ ...draft, sources: { reasoning: 'langchain', prices: 'openrouter' } }, [
      { level: 'high', api_value: 'high' },
    ])
    expect(next.reasoning_levels).toEqual([{ level: 'high', api_value: 'high' }])
    expect(next.sources).toEqual({ prices: 'openrouter' })
  })
})

import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import ModelRow, { type ModelDraft } from './ModelRow'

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
}

function Harness({ onRemove = () => {}, onChange = vi.fn() }) {
  const [open, setOpen] = useState(false)
  return (
    <ModelRow
      model={draft}
      expanded={open}
      onToggle={() => setOpen((v) => !v)}
      onChange={onChange}
      onRemove={onRemove}
    />
  )
}

describe('ModelRow', () => {
  it('expands and collapses the detail fields', () => {
    render(<Harness />)
    expect(screen.queryByLabelText('Context window')).toBeNull()
    fireEvent.click(screen.getByLabelText('Expand model'))
    expect(screen.getByLabelText('Context window')).toBeTruthy()
    expect(screen.getByLabelText('Input / 1M')).toBeTruthy()
    fireEvent.click(screen.getByLabelText('Collapse model'))
    expect(screen.queryByLabelText('Context window')).toBeNull()
  })

  it('emits field changes', () => {
    const onChange = vi.fn()
    render(<Harness onChange={onChange} />)
    fireEvent.change(screen.getByLabelText('Display name'), { target: { value: 'New' } })
    expect(onChange).toHaveBeenCalledWith('name', 'New')
    fireEvent.click(screen.getByLabelText('Expand model'))
    fireEvent.change(screen.getByLabelText('Context window'), { target: { value: '128000' } })
    expect(onChange).toHaveBeenCalledWith('context_window', '128000')
  })

  it('calls onRemove from the delete button', () => {
    const onRemove = vi.fn()
    render(<Harness onRemove={onRemove} />)
    fireEvent.click(screen.getByLabelText('Remove model'))
    expect(onRemove).toHaveBeenCalledOnce()
  })

  it('shows a saved failed status with its error', () => {
    render(
      <ModelRow
        model={{ ...draft, savedStatus: 'failed', savedError: 'model not found' }}
        expanded={false}
        onToggle={() => {}}
        onChange={() => {}}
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
        onRemove={() => {}}
      />
    )
    const chip = screen.getByText('Not tested')
    expect(chip.className).toContain('text-ink-subtle')
    expect(screen.queryByText('Failed')).toBeNull()
    expect(screen.getByText('Not tested because the connection failed').className).not.toContain('text-status-error')
  })
})

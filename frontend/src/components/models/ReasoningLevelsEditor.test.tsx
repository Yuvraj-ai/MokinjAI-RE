import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import ReasoningLevelsEditor from './ReasoningLevelsEditor'
import { REASONING_LEVELS } from '../../lib/reasoningLevels'
import type { ReasoningLevelRow } from '../../api/llmProviders'

afterEach(cleanup)

const rows: ReasoningLevelRow[] = [
  { level: 'off', api_value: null },
  { level: 'low', api_value: 'low' },
]

describe('ReasoningLevelsEditor', () => {
  it('mirrors the server level list in order', () => {
    expect(REASONING_LEVELS).toEqual(['off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'])
  })

  it('switching off clears the levels', () => {
    const onChange = vi.fn()
    render(<ReasoningLevelsEditor levels={rows} onChange={onChange} />)
    fireEvent.click(screen.getByRole('switch', { name: 'Reasoning levels' }))
    expect(onChange).toHaveBeenCalledWith([])
  })

  it('switching on with no rows adds an off row', () => {
    const onChange = vi.fn()
    render(<ReasoningLevelsEditor levels={[]} onChange={onChange} />)
    fireEvent.click(screen.getByRole('switch', { name: 'Reasoning levels' }))
    expect(onChange).toHaveBeenCalledWith([{ level: 'off', api_value: null }])
  })

  it('a not-set list shows the switch off and no rows', () => {
    render(<ReasoningLevelsEditor levels={null} onChange={vi.fn()} />)
    expect(screen.getByRole('switch', { name: 'Reasoning levels' }).getAttribute('aria-checked')).toBe('false')
    expect(screen.queryByRole('button', { name: 'Add level' })).toBeNull()
  })

  it('a level select offers only levels not used by other rows', () => {
    render(<ReasoningLevelsEditor levels={rows} onChange={vi.fn()} />)
    const select = screen.getByLabelText('Level 2') as HTMLSelectElement
    const options = Array.from(select.options).map((o) => o.value)
    expect(options).not.toContain('off')
    expect(options).toContain('low')
    expect(options).toContain('high')
  })

  it('off shows the placeholder for an empty API value', () => {
    render(<ReasoningLevelsEditor levels={rows} onChange={vi.fn()} />)
    expect(screen.getByLabelText('API value 1').getAttribute('placeholder')).toBe('Turns reasoning off')
  })

  it('Add level adds the first unused level in order', () => {
    const onChange = vi.fn()
    render(<ReasoningLevelsEditor levels={rows} onChange={onChange} />)
    fireEvent.click(screen.getByRole('button', { name: 'Add level' }))
    expect(onChange).toHaveBeenCalledWith([...rows, { level: 'minimal', api_value: 'minimal' }])
  })

  it('the trash button removes its row', () => {
    const onChange = vi.fn()
    render(<ReasoningLevelsEditor levels={rows} onChange={onChange} />)
    fireEvent.click(screen.getByRole('button', { name: 'Remove low' }))
    expect(onChange).toHaveBeenCalledWith([{ level: 'off', api_value: null }])
  })

  it('editing an API value keeps the row order', () => {
    const onChange = vi.fn()
    render(<ReasoningLevelsEditor levels={rows} onChange={onChange} />)
    fireEvent.change(screen.getByLabelText('API value 2'), { target: { value: 'LOW' } })
    expect(onChange).toHaveBeenCalledWith([
      { level: 'off', api_value: null },
      { level: 'low', api_value: 'LOW' },
    ])
  })
})

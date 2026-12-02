import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { ReasoningControls, RetryPolicySelect } from './ReasoningControls'

afterEach(cleanup)

const thinking = () => screen.queryByRole('switch', { name: 'Thinking' })
const effort = () => screen.queryByLabelText('Effort') as HTMLSelectElement | null

describe('ReasoningControls', () => {
  it('a model with off shows the Thinking switch and the effort levels except off', () => {
    render(<ReasoningControls levels={['off', 'low', 'high']} value={undefined} onChange={vi.fn()} />)
    expect(thinking()?.getAttribute('aria-checked')).toBe('true')
    expect(Array.from(effort()!.options).map((o) => o.textContent)).toEqual(['Model default', 'low', 'high'])
  })

  it('switching thinking off stores off and hides Effort', () => {
    const onChange = vi.fn()
    const { rerender } = render(<ReasoningControls levels={['off', 'high']} value="high" onChange={onChange} />)
    fireEvent.click(thinking()!)
    expect(onChange).toHaveBeenCalledWith('off')
    rerender(<ReasoningControls levels={['off', 'high']} value="off" onChange={onChange} />)
    expect(thinking()?.getAttribute('aria-checked')).toBe('false')
    expect(effort()).toBeNull()
  })

  it('switching thinking on goes back to the model default', () => {
    const onChange = vi.fn()
    render(<ReasoningControls levels={['off', 'high']} value="off" onChange={onChange} />)
    fireEvent.click(thinking()!)
    expect(onChange).toHaveBeenCalledWith(undefined)
  })

  it('a model without off shows only Effort', () => {
    const onChange = vi.fn()
    render(<ReasoningControls levels={['low', 'high']} value={undefined} onChange={onChange} />)
    expect(thinking()).toBeNull()
    fireEvent.change(effort()!, { target: { value: 'high' } })
    expect(onChange).toHaveBeenCalledWith('high')
  })

  it('a model with no levels shows neither', () => {
    const { container } = render(<ReasoningControls levels={[]} value={undefined} onChange={vi.fn()} />)
    expect(container.textContent).toBe('')
  })
})

describe('RetryPolicySelect', () => {
  it('offers the three policies and stores the choice', () => {
    const onChange = vi.fn()
    render(<RetryPolicySelect value={undefined} onChange={onChange} />)
    const select = screen.getByLabelText('Retry policy') as HTMLSelectElement
    expect(Array.from(select.options).map((o) => o.textContent)).toEqual([
      'Default (Transient errors)',
      'Transient errors',
      'All errors',
    ])
    fireEvent.change(select, { target: { value: 'all' } })
    expect(onChange).toHaveBeenCalledWith('all')
  })

  it('Default removes the setting', () => {
    const onChange = vi.fn()
    render(<RetryPolicySelect value="all" onChange={onChange} />)
    fireEvent.change(screen.getByLabelText('Retry policy'), { target: { value: 'default' } })
    expect(onChange).toHaveBeenCalledWith(undefined)
  })
})

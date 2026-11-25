import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import LlmPicker from './LlmPicker'
import type { AgentOption } from '../../api/agents'

const options: AgentOption[] = [
  { id: '1', name: 'GPT 4o', provider: 'openai', model_id: 'gpt-4o', connection_name: 'Work OpenAI', status: 'verified' },
  { id: '2', name: 'Legacy', provider: 'anthropic', model_id: 'claude-x', connection_name: null, status: 'verified' },
]

afterEach(cleanup)

describe('LlmPicker', () => {
  it('labels with connection and model, falling back to provider/model', () => {
    const { rerender } = render(<LlmPicker options={options} value="1" onChange={vi.fn()} />)
    expect(screen.getByText('Work OpenAI · GPT 4o')).toBeTruthy()
    rerender(<LlmPicker options={options} value="2" onChange={vi.fn()} />)
    expect(screen.getByText('Legacy · anthropic/claude-x')).toBeTruthy()
  })

  it('searches by connection name and model id', () => {
    render(<LlmPicker options={options} value="" onChange={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: /Choose a verified model/ }))
    const input = screen.getByPlaceholderText('Search models…')
    fireEvent.change(input, { target: { value: 'work' } })
    expect(screen.getByText('Work OpenAI · GPT 4o')).toBeTruthy()
    expect(screen.queryByText('Legacy')).toBeNull()
    fireEvent.change(input, { target: { value: 'claude-x' } })
    expect(screen.getByText('Legacy')).toBeTruthy()
    expect(screen.queryByText('Work OpenAI · GPT 4o')).toBeNull()
  })
})

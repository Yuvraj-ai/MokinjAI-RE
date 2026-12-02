import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import LlmPicker from './LlmPicker'
import type { AgentOption } from '../../api/agents'

const options: AgentOption[] = [
  { id: '1', name: 'GPT 4o', provider: 'openai', model_id: 'gpt-4o', connection_name: 'Work OpenAI', connection_id: 'c1', status: 'verified' },
  { id: '2', name: 'GPT mini', provider: 'openai', model_id: 'gpt-4o-mini', connection_name: 'Work OpenAI', connection_id: 'c1', status: 'verified' },
  { id: '3', name: 'Mock A', provider: 'custom', model_id: 'mock-a', connection_name: 'Custom · 127.0.0.1', connection_id: 'c2', status: 'verified' },
  { id: '4', name: 'Mock B', provider: 'custom', model_id: 'mock-b', connection_name: 'Custom · 127.0.0.1', connection_id: 'c3', status: 'verified' },
]

afterEach(cleanup)

const providerSelect = () => screen.getByLabelText('Provider') as HTMLSelectElement
const openModels = () => fireEvent.click(screen.getByRole('button', { name: /Model/ }))

describe('LlmPicker', () => {
  it('two connections with the same name are two provider entries', () => {
    render(<LlmPicker options={options} value="" onChange={vi.fn()} />)
    const labels = Array.from(providerSelect().options).map((o) => o.textContent)
    expect(labels).toEqual(['Choose a provider', 'Work OpenAI', 'Custom · 127.0.0.1', 'Custom · 127.0.0.1 (2)'])
  })

  it('choosing a provider lists only its models', () => {
    render(<LlmPicker options={options} value="" onChange={vi.fn()} />)
    fireEvent.change(providerSelect(), { target: { value: 'c2' } })
    openModels()
    expect(screen.getByText('Mock A')).toBeTruthy()
    expect(screen.queryByText('Mock B')).toBeNull()
    expect(screen.queryByText('GPT 4o')).toBeNull()
  })

  it('changing the provider clears the model', () => {
    const onChange = vi.fn()
    render(<LlmPicker options={options} value="1" onChange={onChange} />)
    fireEvent.change(providerSelect(), { target: { value: 'c2' } })
    expect(onChange).toHaveBeenCalledWith(null)
  })

  it('an existing value preselects provider and model', () => {
    render(<LlmPicker options={options} value="4" onChange={vi.fn()} />)
    expect(providerSelect().value).toBe('c3')
    expect(screen.getByRole('button', { name: /Mock B/ })).toBeTruthy()
  })

  it('searches the chosen provider by model id', () => {
    const onChange = vi.fn()
    render(<LlmPicker options={options} value="" onChange={onChange} />)
    fireEvent.change(providerSelect(), { target: { value: 'c1' } })
    openModels()
    fireEvent.change(screen.getByPlaceholderText('Search models…'), { target: { value: 'mini' } })
    expect(screen.queryByText('GPT 4o')).toBeNull()
    fireEvent.click(screen.getByText('GPT mini'))
    expect(onChange).toHaveBeenCalledWith(options[1])
  })

  it('a model without a connection is grouped under its provider', () => {
    const legacy: AgentOption = { id: '9', name: 'Legacy', provider: 'anthropic', model_id: 'claude-x', status: 'verified' }
    render(<LlmPicker options={[legacy]} value="9" onChange={vi.fn()} />)
    expect(Array.from(providerSelect().options).map((o) => o.textContent)).toContain('anthropic')
  })
})

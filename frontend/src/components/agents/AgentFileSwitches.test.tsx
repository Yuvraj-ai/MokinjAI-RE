import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import AgentFileSwitches from './AgentFileSwitches'
import type { AgentFiles } from '../../api/agents'

afterEach(cleanup)

const off: AgentFiles = { media_upload: [], document_upload: false, document_output: false }

describe('AgentFileSwitches', () => {
  it('renders three switches, all off for null', () => {
    render(<AgentFileSwitches value={null} onChange={vi.fn()} />)
    for (const name of ['Image upload', 'Document upload', 'Document output']) {
      expect(screen.getByRole('switch', { name }).getAttribute('aria-checked')).toBe('false')
    }
  })

  it('never lets a switch shrink when the help text wraps', () => {
    render(<AgentFileSwitches value={null} onChange={vi.fn()} />)
    for (const name of ['Image upload', 'Document upload', 'Document output']) {
      expect(screen.getByRole('switch', { name }).className).toContain('shrink-0')
    }
  })

  it('shows the hints', () => {
    render(<AgentFileSwitches value={null} onChange={vi.fn()} />)
    expect(screen.getByText('Users can attach images to a message.')).toBeTruthy()
    expect(
      screen.getByText(
        'Users can attach DOCX, XLSX, PPTX, PDF, CSV, TXT and MD files to a message.',
      ),
    ).toBeTruthy()
    expect(
      screen.getByText(
        'The agent can create and edit files and give download links. Files are kept for 30 days.',
      ),
    ).toBeTruthy()
  })

  it('turns Image on and off', () => {
    const onChange = vi.fn()
    const { rerender } = render(<AgentFileSwitches value={null} onChange={onChange} />)
    fireEvent.click(screen.getByRole('switch', { name: 'Image upload' }))
    expect(onChange).toHaveBeenLastCalledWith({
      media_upload: ['image'],
      document_upload: false,
      document_output: false,
    })
    rerender(
      <AgentFileSwitches
        value={{ media_upload: ['image'], document_upload: true, document_output: false }}
        onChange={onChange}
      />,
    )
    fireEvent.click(screen.getByRole('switch', { name: 'Image upload' }))
    expect(onChange).toHaveBeenLastCalledWith({
      media_upload: [],
      document_upload: true,
      document_output: false,
    })
  })

  it('emits null when the last switch goes off', () => {
    const onChange = vi.fn()
    render(<AgentFileSwitches value={{ ...off, document_output: true }} onChange={onChange} />)
    fireEvent.click(screen.getByRole('switch', { name: 'Document output' }))
    expect(onChange).toHaveBeenLastCalledWith(null)
  })

  it('keeps Image enabled and says nothing about the model', () => {
    const { container } = render(
      <AgentFileSwitches value={{ ...off, media_upload: ['image'] }} onChange={vi.fn()} />,
    )
    const image = screen.getByRole('switch', { name: 'Image upload' })
    expect((image as HTMLButtonElement).disabled).toBe(false)
    expect(image.getAttribute('aria-checked')).toBe('true')
    expect(container.textContent).not.toMatch(/cannot|not support|text-only|unsupported/i)
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('renders an error under the switches', () => {
    render(<AgentFileSwitches value={null} onChange={vi.fn()} error="accepts only image" />)
    expect(screen.getByText('accepts only image')).toBeTruthy()
  })
})

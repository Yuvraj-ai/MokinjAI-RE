import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import PromptEditor from './PromptEditor'
import { clearToasts, getToasts } from '../../../lib/toast'

// jsdom has no matchMedia; the theme store reads it on import, so stub it first.
vi.hoisted(() => {
  window.matchMedia ??= ((query: string) =>
    ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList)
})

const create = vi.fn()

// CodeMirror needs layout APIs jsdom lacks; a textarea stands in for the editor.
vi.mock('../../prompts/PromptTextEditor', () => ({
  default: ({ value, onChange }: { value: string; onChange: (v: string) => void }) => (
    <textarea aria-label="Prompt content" value={value} onChange={(e) => onChange(e.target.value)} />
  ),
}))

vi.mock('../../../api/prompts', () => ({
  createPrompt: (...args: unknown[]) => create(...args),
  updatePrompt: vi.fn(),
}))

beforeEach(() => {
  clearToasts()
  create.mockReset()
})
afterEach(cleanup)

describe('PromptEditor save', () => {
  it('hands the saved prompt to onSaved and confirms with a toast', async () => {
    const saved = { id: 'p1', name: 'Greeter', content: 'Hi {name}' }
    create.mockResolvedValue(saved)
    const onSaved = vi.fn()
    render(<PromptEditor workspaceId="w" prompt={null} onClose={() => {}} onSaved={onSaved} />)
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Greeter' } })
    fireEvent.change(screen.getByLabelText('Prompt content'), { target: { value: 'Hi {name}' } })
    await waitFor(() => expect((screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith(saved))
    expect(getToasts().map((t) => [t.kind, t.title, t.body])).toEqual([['success', 'Prompt created', 'Greeter']])
  })

  it('stays open and shows an error toast when saving fails', async () => {
    create.mockRejectedValue(new Error('boom'))
    vi.spyOn(console, 'error').mockImplementation(() => {})
    const onSaved = vi.fn()
    render(
      <PromptEditor
        workspaceId="w"
        prompt={{ id: 'p1', name: 'Old', content: 'x' } as never}
        onClose={() => {}}
        onSaved={onSaved}
      />
    )
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'New' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(getToasts().some((t) => t.kind === 'error')).toBe(true))
    expect(onSaved).not.toHaveBeenCalled()
  })
})

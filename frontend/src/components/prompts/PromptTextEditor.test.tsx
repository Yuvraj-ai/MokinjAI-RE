import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, waitFor } from '@testing-library/react'
import type { EditorView } from '@codemirror/view'
import PromptTextEditor from './PromptTextEditor'

// jsdom has no matchMedia; the theme store reads it on import, so stub it first.
vi.hoisted(() => {
  window.matchMedia ??= ((query: string) =>
    ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList)
})

afterEach(cleanup)

describe('PromptTextEditor', () => {
  it('shows the prompt and marks {variables}', async () => {
    const { container } = render(
      <PromptTextEditor value={'Hello {name}'} onChange={() => {}} wrap />
    )
    await waitFor(() => expect(container.querySelector('.cm-content')?.textContent).toContain('Hello'))
    expect(container.querySelector('.cm-prompt-var')?.textContent).toBe('{name}')
  })

  it('hands out the editor view holding the prompt', async () => {
    let view: EditorView | null = null
    render(<PromptTextEditor value="abc" onChange={() => {}} wrap onReady={(v) => (view = v)} />)
    await waitFor(() => expect(view).not.toBeNull())
    expect(view!.state.doc.toString()).toBe('abc')
  })
})

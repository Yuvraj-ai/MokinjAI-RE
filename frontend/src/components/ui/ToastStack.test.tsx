import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { toast, getToasts, clearToasts, resumeTimers } from '../../lib/toast'
import { ToastViewport } from './ToastStack'

// jsdom has no matchMedia; framer-motion reads it, so stub it first.
vi.hoisted(() => {
  window.matchMedia ??= ((query: string) =>
    ({ matches: false, media: query, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList)
})

beforeEach(() => clearToasts())

afterEach(() => {
  cleanup()
  resumeTimers()
  clearToasts()
})

describe('ToastViewport', () => {
  it('renders nothing when there are no toasts', () => {
    render(<ToastViewport />)
    expect(screen.queryByRole('region', { name: 'Notifications' })).toBeNull()
  })

  it('shows the newest 3 of 4 toasts with title and body', () => {
    render(<ToastViewport />)
    act(() => {
      toast.info('one', 'body one')
      toast.info('two', 'body two')
      toast.info('three', 'body three')
      toast.info('four', 'body four')
    })
    expect(screen.getByRole('region', { name: 'Notifications' })).toBeTruthy()
    expect(screen.getAllByText('four').length).toBeGreaterThan(0)
    expect(screen.getByText('body four')).toBeTruthy()
    expect(screen.getByText('body two')).toBeTruthy()
    expect(screen.queryByText('body one')).toBeNull()
    expect(screen.queryByLabelText('Dismiss one')).toBeNull()
  })

  it('dismisses a toast from its button, and the queued one slides in', async () => {
    render(<ToastViewport />)
    act(() => {
      toast.info('one')
      toast.info('two')
      toast.info('three')
      toast.info('four')
    })
    fireEvent.click(screen.getByLabelText('Dismiss four'))
    await waitFor(() => expect(getToasts().map((t) => t.title)).toEqual(['three', 'two', 'one']))
    expect(screen.queryByLabelText('Dismiss four')).toBeNull()
    expect(screen.getByLabelText('Dismiss one')).toBeTruthy()
  })

  it('announces the newest title in a polite live region', () => {
    render(<ToastViewport />)
    act(() => {
      toast.success('older')
      toast.success('Saved agent')
    })
    const live = document.querySelector('[aria-live="polite"]')
    expect(live?.textContent).toBe('Saved agent')
  })
})

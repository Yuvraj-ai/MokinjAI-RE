import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const captured: Record<string, unknown>[] = []
let reduced = false

// Capture what the overlay hands to framer-motion; jsdom drops the vendor mask styles.
vi.mock('framer-motion', () => ({
  motion: {
    span: ({ children, ...props }: Record<string, unknown> & { children?: React.ReactNode }) => {
      captured.push(props)
      return <span data-testid="overlay">{children}</span>
    },
  },
  useReducedMotion: () => reduced,
}))

import TextShimmer from './TextShimmer'

beforeEach(() => {
  captured.length = 0
  reduced = false
})
afterEach(cleanup)

describe('TextShimmer', () => {
  it('is a status with an accessible label, announced once, not as two layers', () => {
    render(<TextShimmer />)
    const status = screen.getByRole('status', { name: 'Thinking' })
    expect(status.textContent).toBe('ThinkingThinking')
    for (const layer of status.querySelectorAll('span[aria-hidden="true"], [data-testid="overlay"]')) {
      expect(layer.getAttribute('aria-hidden') ?? 'true').toBe('true')
    }
  })

  it('animates a linear-gradient mask from 100% to -100% over 1.5s, forever, linear', () => {
    render(<TextShimmer />)
    const props = captured[0] as {
      style: Record<string, string>
      animate: Record<string, string[]>
      transition: Record<string, unknown>
    }
    expect(props.style.WebkitMaskImage).toMatch(/^linear-gradient\(90deg, transparent 0%, black 50%, transparent 100%\)$/)
    expect(props.style.WebkitMaskSize).toBe('200% 100%')
    expect(props.animate.WebkitMaskPosition).toEqual(['100% 0%', '-100% 0%'])
    expect(props.transition).toEqual({ duration: 1.5, repeat: Infinity, ease: 'linear' })
  })

  it('uses theme tokens, not fixed colours', () => {
    const { container } = render(<TextShimmer />)
    const html = container.innerHTML
    expect(html).toContain('text-ink-muted')
    expect(captured[0].className).toContain('text-ink')
    expect(html).not.toMatch(/zinc|#[0-9a-f]{3,6}/i)
  })

  it('shows plain static text with no moving layer under reduced motion', () => {
    reduced = true
    render(<TextShimmer />)
    expect(screen.getByRole('status', { name: 'Thinking' }).textContent).toBe('Thinking')
    expect(captured).toHaveLength(0)
  })

  it('takes custom text and class', () => {
    render(<TextShimmer text="Working" className="text-[13px]" />)
    const status = screen.getByRole('status', { name: 'Working' })
    expect(status.className).toContain('text-[13px]')
  })
})

import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { PendingAttachment } from '../../lib/chatUploads'
import ComposerAttachments from './ComposerAttachments'

afterEach(cleanup)

function item(over: Partial<PendingAttachment> & { name?: string }): PendingAttachment {
  const { name = 'photo.png', ...rest } = over
  return {
    key: `k-${name}`,
    file: new File(['x'], name, { type: name.endsWith('.png') ? 'image/png' : 'application/pdf' }),
    kind: name.endsWith('.png') ? 'image' : 'document',
    status: 'ready',
    ...rest,
  }
}

describe('ComposerAttachments', () => {
  it('renders nothing for an empty list', () => {
    const { container } = render(<ComposerAttachments items={[]} onRemove={vi.fn()} disabled={false} />)
    expect(container.firstChild).toBeNull()
  })

  it('shows an image thumbnail from the object URL with an accessible remove button', () => {
    render(
      <ComposerAttachments items={[item({ previewUrl: 'blob:abc' })]} onRemove={vi.fn()} disabled={false} />
    )
    const image = screen.getByRole('img', { name: 'photo.png' })
    expect(image.getAttribute('src')).toBe('blob:abc')
    expect(screen.getByRole('button', { name: 'Remove photo.png' })).toBeTruthy()
  })

  it('shows a document name and size', () => {
    render(<ComposerAttachments items={[item({ name: 'plan.pdf' })]} onRemove={vi.fn()} disabled={false} />)
    expect(screen.getByText('plan.pdf')).toBeTruthy()
    expect(screen.getByText('1 B')).toBeTruthy()
  })

  it('keeps the remove button while uploading and shows a spinner', () => {
    render(
      <ComposerAttachments
        items={[item({ status: 'uploading', previewUrl: 'blob:abc' })]}
        onRemove={vi.fn()}
        disabled={false}
      />
    )
    expect(screen.getByLabelText('Uploading')).toBeTruthy()
    const button = screen.getByRole('button', { name: 'Remove photo.png' }) as HTMLButtonElement
    expect(button.disabled).toBe(false)
  })

  it('shows an error as plain text', () => {
    render(
      <ComposerAttachments
        items={[item({ status: 'error', error: 'This image could not be processed.' })]}
        onRemove={vi.fn()}
        disabled={false}
      />
    )
    expect(screen.getByText('This image could not be processed.')).toBeTruthy()
  })

  it('calls onRemove with the key', () => {
    const onRemove = vi.fn()
    render(<ComposerAttachments items={[item({})]} onRemove={onRemove} disabled={false} />)
    fireEvent.click(screen.getByRole('button', { name: 'Remove photo.png' }))
    expect(onRemove).toHaveBeenCalledWith('k-photo.png')
  })

  it('disables the remove buttons when disabled', () => {
    render(<ComposerAttachments items={[item({})]} onRemove={vi.fn()} disabled />)
    const button = screen.getByRole('button', { name: 'Remove photo.png' }) as HTMLButtonElement
    expect(button.disabled).toBe(true)
  })

  it('renders a hostile file name as text', () => {
    const { container } = render(
      <ComposerAttachments
        items={[item({ name: '<script>alert(1)</script>.pdf' })]}
        onRemove={vi.fn()}
        disabled={false}
      />
    )
    expect(container.querySelector('script')).toBeNull()
    expect(screen.getByText('<script>alert(1)</script>.pdf')).toBeTruthy()
  })
})

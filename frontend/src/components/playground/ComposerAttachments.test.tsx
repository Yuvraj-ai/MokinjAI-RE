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
  it('keeps the file name and size on an errored item, announces it, and marks it without colour', () => {
    const { container } = render(
      <ComposerAttachments
        items={[item({ status: 'error', error: 'This image is larger than 10 MB.' })]}
        onRemove={vi.fn()}
        disabled={false}
      />
    )
    expect(screen.getByText('photo.png')).toBeTruthy()
    const alert = screen.getByRole('alert')
    expect(alert.textContent).toBe('This image is larger than 10 MB.')
    const row = container.querySelector('li') as HTMLElement
    expect(row.className).toContain('border-status-error')
    expect(row.querySelector('[data-icon="error"]')).not.toBeNull()
  })

  it('gives two errored files with the same message their own names', () => {
    render(
      <ComposerAttachments
        items={[
          item({ name: 'a.png', status: 'error', error: 'Too many.' }),
          item({ name: 'b.png', status: 'error', error: 'Too many.' }),
        ]}
        onRemove={vi.fn()}
        disabled={false}
      />
    )
    expect(screen.getByText('a.png')).toBeTruthy()
    expect(screen.getByText('b.png')).toBeTruthy()
    expect(screen.getAllByRole('alert')).toHaveLength(2)
  })

  it('does not raise an alert for a healthy item', () => {
    render(<ComposerAttachments items={[item({})]} onRemove={vi.fn()} disabled={false} />)
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('caps the strip height and scrolls', () => {
    const { container } = render(
      <ComposerAttachments items={[item({})]} onRemove={vi.fn()} disabled={false} />
    )
    const list = container.querySelector('ul') as HTMLElement
    expect(list.className).toContain('max-h-40')
    expect(list.className).toContain('overflow-y-auto')
  })

  it('shows the size of an image and dims it with a spinner on the thumbnail while uploading', () => {
    const { container } = render(
      <ComposerAttachments
        items={[item({ status: 'uploading', previewUrl: 'blob:abc' })]}
        onRemove={vi.fn()}
        disabled={false}
      />
    )
    expect(screen.getByText('1 B')).toBeTruthy()
    const thumb = container.querySelector('[data-testid="thumb"]') as HTMLElement
    expect(thumb.className).toContain('opacity-50')
    expect(thumb.parentElement?.querySelector('[aria-label="Uploading"]')).not.toBeNull()
  })

  it('shows a ready image at full strength', () => {
    const { container } = render(
      <ComposerAttachments items={[item({ previewUrl: 'blob:abc' })]} onRemove={vi.fn()} disabled={false} />
    )
    const thumb = container.querySelector('[data-testid="thumb"]') as HTMLElement
    expect(thumb.className).not.toContain('opacity-50')
  })

  it('gives the remove button a focus ring and a 32px hit area', () => {
    render(<ComposerAttachments items={[item({})]} onRemove={vi.fn()} disabled={false} />)
    const button = screen.getByRole('button', { name: 'Remove photo.png' })
    expect(button.className).toContain('focus-visible:ring-2')
    expect(button.className).toContain('h-8')
    expect(button.className).toContain('w-8')
  })
})

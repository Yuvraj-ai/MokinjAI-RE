import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import Modal from './Modal'

describe('Modal', () => {
  it('test_modal_xl_uses_the_wide_class', () => {
    render(
      <Modal open title="Wide" width="xl">
        body
      </Modal>
    )
    expect(screen.getByRole('dialog').className).toContain('max-w-5xl')
  })
})

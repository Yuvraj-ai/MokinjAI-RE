import { useState } from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import Modal from './Modal'

afterEach(cleanup)

function Harness({ onClose }: { onClose?: () => void }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button onClick={() => setOpen(true)}>Open</button>
      <Modal
        open={open}
        onClose={() => {
          onClose?.()
          setOpen(false)
        }}
        title="Edit thing"
        footer={<button>Save</button>}
      >
        <input aria-label="Name" />
      </Modal>
    </>
  )
}

/** Focus the opener, click it (a click does not focus in jsdom) and open the dialog. */
function openDialog() {
  const opener = screen.getByRole('button', { name: 'Open' })
  opener.focus()
  fireEvent.click(opener)
  return opener
}

describe('Modal', () => {
  it('test_modal_xl_uses_the_wide_class', () => {
    render(
      <Modal open title="Wide" width="xl">
        body
      </Modal>
    )
    expect(screen.getByRole('dialog').className).toContain('max-w-5xl')
  })

  it('moves focus into the dialog on open', () => {
    render(<Harness />)
    openDialog()
    expect(screen.getByRole('dialog').contains(document.activeElement)).toBe(true)
  })

  it('keeps focus on a control that focused itself (autoFocus)', () => {
    render(
      <Modal open title="Auto">
        <input aria-label="First" autoFocus />
      </Modal>
    )
    expect(document.activeElement).toBe(screen.getByLabelText('First'))
  })

  it('wraps Tab from the last control to the first and Shift+Tab back', () => {
    render(<Harness />)
    openDialog()
    const close = screen.getByRole('button', { name: 'Close' })
    const save = screen.getByRole('button', { name: 'Save' })
    const dialog = screen.getByRole('dialog')

    save.focus()
    fireEvent.keyDown(save, { key: 'Tab' })
    expect(document.activeElement).toBe(close)

    fireEvent.keyDown(close, { key: 'Tab', shiftKey: true })
    expect(document.activeElement).toBe(save)

    // From the dialog itself, Shift+Tab also wraps to the last control.
    dialog.focus()
    fireEvent.keyDown(dialog, { key: 'Tab', shiftKey: true })
    expect(document.activeElement).toBe(save)
  })

  it('does not interfere with Tab between controls in the middle', () => {
    render(<Harness />)
    openDialog()
    const name = screen.getByLabelText('Name')
    name.focus()
    const notPrevented = fireEvent.keyDown(name, { key: 'Tab' })
    expect(notPrevented).toBe(true)
  })

  it('pulls focus back in when Tab is pressed with focus outside the dialog', () => {
    render(<Harness />)
    const opener = openDialog()
    opener.focus()
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Tab' })
    expect(screen.getByRole('dialog').contains(document.activeElement)).toBe(true)
  })

  it('closes on Escape and returns focus to the opener', () => {
    const onClose = vi.fn()
    render(<Harness onClose={onClose} />)
    const opener = openDialog()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(onClose).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.activeElement).toBe(opener)
  })

  it('returns focus to the opener when the dialog is unmounted', () => {
    function Host() {
      const [shown, setShown] = useState(false)
      return (
        <>
          <button onClick={() => setShown(true)}>Show</button>
          {shown && (
            <Modal open title="Gone" onClose={() => setShown(false)}>
              body
            </Modal>
          )}
        </>
      )
    }
    render(<Host />)
    const opener = screen.getByRole('button', { name: 'Show' })
    opener.focus()
    fireEvent.click(opener)
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(document.activeElement).toBe(opener)
  })

  it('describes the dialog by its description text', () => {
    render(
      <Modal open title="T" description="Size and expiry">
        body
      </Modal>
    )
    const dialog = screen.getByRole('dialog')
    const id = dialog.getAttribute('aria-describedby')
    expect(id).toBeTruthy()
    expect(document.getElementById(id as string)?.textContent).toBe('Size and expiry')
  })
})

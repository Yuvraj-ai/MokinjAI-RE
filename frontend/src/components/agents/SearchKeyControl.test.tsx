import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import SearchKeyControl from './SearchKeyControl'
import { clearToasts, getToasts } from '../../lib/toast'

const save = vi.fn()
const remove = vi.fn()

vi.mock('../../api/searchCredentials', () => ({
  saveSearchCredential: (...args: unknown[]) => save(...args),
  deleteSearchCredential: (...args: unknown[]) => remove(...args),
}))

beforeEach(() => {
  clearToasts()
  save.mockReset().mockResolvedValue({ provider: 'tavily', has_key: true })
  remove.mockReset().mockResolvedValue(undefined)
})
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('SearchKeyControl', () => {
  it('asks for a key when none is stored and saves it', async () => {
    const onChanged = vi.fn()
    render(<SearchKeyControl workspaceId="w" provider="tavily" hasKey={false} onChanged={onChanged} />)
    fireEvent.change(screen.getByPlaceholderText('tavily API key'), { target: { value: '  tvly-1  ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save key' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
    expect(save).toHaveBeenCalledWith('w', 'tavily', 'tvly-1')
    expect(getToasts().map((t) => [t.kind, t.title])).toEqual([['success', 'Tavily key saved']])
  })

  it('offers Replace and Remove when a key is stored', () => {
    render(<SearchKeyControl workspaceId="w" provider="exa" hasKey onChanged={() => {}} />)
    expect(screen.getByText(/exa API key is stored/i)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Replace' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Remove' })).toBeTruthy()
    expect(screen.queryByPlaceholderText('exa API key')).toBeNull()
  })

  it('replaces a stored key, and Cancel keeps the old one', async () => {
    const onChanged = vi.fn()
    render(<SearchKeyControl workspaceId="w" provider="exa" hasKey onChanged={onChanged} />)
    fireEvent.click(screen.getByRole('button', { name: 'Replace' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.getByText(/exa API key is stored/i)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Replace' }))
    fireEvent.change(screen.getByPlaceholderText('New exa API key'), { target: { value: 'exa-2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save key' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
    expect(save).toHaveBeenCalledWith('w', 'exa', 'exa-2')
  })

  it('removes the key only after confirming, warning it is workspace-wide', async () => {
    const onChanged = vi.fn()
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true)
    render(<SearchKeyControl workspaceId="w" provider="tavily" hasKey onChanged={onChanged} />)

    fireEvent.click(screen.getByRole('button', { name: 'Remove' }))
    expect(remove).not.toHaveBeenCalled()
    expect(confirm.mock.calls[0][0]).toMatch(/every agent in this workspace/i)

    fireEvent.click(screen.getByRole('button', { name: 'Remove' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
    expect(remove).toHaveBeenCalledWith('w', 'tavily')
    expect(getToasts().map((t) => [t.kind, t.title])).toEqual([['success', 'Tavily key removed']])
  })

  it('shows the error when saving fails and keeps the draft', async () => {
    save.mockRejectedValueOnce(new Error('Network down'))
    render(<SearchKeyControl workspaceId="w" provider="tavily" hasKey={false} onChanged={() => {}} />)
    fireEvent.change(screen.getByPlaceholderText('tavily API key'), { target: { value: 'k' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save key' }))
    await waitFor(() => expect(screen.getByRole('alert').textContent).toMatch(/could not save/i))
    expect((screen.getByPlaceholderText('tavily API key') as HTMLInputElement).value).toBe('k')
    expect(getToasts().map((t) => [t.kind, t.title])).toEqual([['error', 'Could not save the Tavily key']])
  })
})

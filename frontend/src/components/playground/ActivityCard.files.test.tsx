import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import ActivityCard from './ActivityCard'

afterEach(cleanup)

describe('ActivityCard file events', () => {
  it('test_files_delivered_renders_nothing', () => {
    const { container } = render(
      <ActivityCard event={{ type: 'files_delivered', files: [{ id: 'f1' }] }} />
    )
    expect(container.firstChild).toBeNull()
  })

  it('test_files_not_delivered_lists_names_and_reasons', () => {
    const { container } = render(
      <ActivityCard
        event={{
          type: 'files_not_delivered',
          files: [
            { name: 'a.xlsx', reason: 'container_lost' },
            { name: '<b>b</b>.csv', reason: 'storage_error' },
          ],
        }}
      />
    )
    expect(screen.getByText('Some files were not delivered')).toBeTruthy()
    expect(
      screen.getByText('a.xlsx: The sandbox stopped before the file could be saved.')
    ).toBeTruthy()
    expect(screen.getByText('<b>b</b>.csv: The file could not be stored. Try again.')).toBeTruthy()
    expect(container.querySelector('b')).toBeNull()
    expect(container.querySelector('.text-status-warning')).not.toBeNull()
  })

  it('test_unknown_reason_reads_as_a_sentence_not_the_code', () => {
    render(
      <ActivityCard
        event={{ type: 'files_not_delivered', files: [{ name: 'x.bin', reason: 'too_many_pages' }] }}
      />
    )
    expect(screen.getByText('x.bin: The file could not be delivered.')).toBeTruthy()
  })
})

import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { TablePreview } from '../../../api/chatFiles'
import { XLSX, httpError, makeFile } from '../../../test-utils/chatFileFixtures'

vi.mock('../../../api/chatFiles', async () => {
  const actual =
    await vi.importActual<typeof import('../../../api/chatFiles')>('../../../api/chatFiles')
  return { ...actual, fetchTablePreview: vi.fn() }
})

import * as api from '../../../api/chatFiles'
import TableViewer from './TableViewer'

const fetchTable = vi.mocked(api.fetchTablePreview)
const file = makeFile({ filename: 'd.xlsx', mime_type: XLSX, previewable: 'table' })

function serve(preview: TablePreview) {
  fetchTable.mockResolvedValue(preview)
}

function show(onProblem = () => {}) {
  return render(<TableViewer workspaceId="w" file={file} onProblem={onProblem} />)
}

const sheet = (name: string, over = {}) => ({
  name,
  columns: ['a', 'b'],
  rows: [[`${name}-1`, `${name}-2`]],
  truncated: false,
  ...over,
})

beforeEach(() => {
  fetchTable.mockReset()
})
afterEach(cleanup)

describe('TableViewer', () => {
  it('test_table_renders_headers_rows_and_tabs', async () => {
    serve({ sheets: [sheet('One'), sheet('Two')], note: null })
    show()
    expect(await screen.findByText('One-1')).toBeTruthy()
    expect(screen.getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['a', 'b'])
    fireEvent.click(screen.getByRole('button', { name: 'Two' }))
    expect(screen.getByText('Two-1')).toBeTruthy()
    expect(screen.queryByText('One-1')).toBeNull()
  })

  it('right-aligns numeric columns in mono and leaves text columns alone', async () => {
    serve({
      sheets: [sheet('One', { columns: ['id', 'name'], rows: [['1', 'a'], ['22.5', ''], ['', 'b']] })],
      note: null,
    })
    show()
    const cells = await screen.findAllByRole('cell')
    expect(cells[0].className).toContain('text-right')
    expect(cells[0].className).toContain('font-mono')
    expect(cells[0].className).toContain('tabular-nums')
    expect(cells[1].className).not.toContain('text-right')
    const headers = screen.getAllByRole('columnheader')
    expect(headers[0].className).toContain('text-right')
    expect(headers[1].className).not.toContain('text-right')
  })

  it('does not right-align a column with a non-number in it', async () => {
    serve({ sheets: [sheet('One', { columns: ['v'], rows: [['1'], ['n/a']] })], note: null })
    show()
    const cells = await screen.findAllByRole('cell')
    expect(cells[0].className).not.toContain('text-right')
  })

  it('makes the scrolling region reachable by keyboard and named', async () => {
    serve({ sheets: [sheet('One')], note: null })
    show()
    const region = await screen.findByRole('region', { name: 'd.xlsx preview' })
    expect(region.getAttribute('tabindex')).toBe('0')
  })

  it('a single sheet shows no tabs', async () => {
    serve({ sheets: [sheet('Only')], note: null })
    show()
    await screen.findByText('Only-1')
    expect(screen.queryByRole('button', { name: 'Only' })).toBeNull()
  })

  it('test_truncated_sheet_shows_the_label', async () => {
    serve({ sheets: [sheet('S', { truncated: true })], note: 'Formulas show no values.' })
    show()
    expect(await screen.findByText(/Preview truncated/)).toBeTruthy()
    expect(screen.getByText('Formulas show no values.')).toBeTruthy()
  })

  it('test_table_cell_with_script_renders_as_text', async () => {
    serve({
      sheets: [
        sheet('<b>name</b>', {
          columns: ['<i>h</i>'],
          rows: [['<script>alert(1)</script>'], ['=1+1']],
        }),
      ],
      note: null,
    })
    const { container } = show()
    expect(await screen.findByText('<script>alert(1)</script>')).toBeTruthy()
    expect(screen.getByText('=1+1')).toBeTruthy()
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('i')).toBeNull()
  })

  it('test_empty_sheet_message', async () => {
    serve({ sheets: [sheet('E', { columns: [], rows: [] })], note: null })
    show()
    expect(await screen.findByText('This sheet has no values.')).toBeTruthy()
  })

  it('reports a failed load', async () => {
    fetchTable.mockRejectedValue(httpError(422, 'preview_failed'))
    const onProblem = vi.fn()
    show(onProblem)
    expect(await screen.findByText(/could not be previewed/)).toBeTruthy()
    expect(onProblem).toHaveBeenCalledWith('unreadable')
  })

  it('aborts its request on unmount', async () => {
    let signal: AbortSignal | undefined
    fetchTable.mockImplementation((_w, _id, s) => {
      signal = s
      return new Promise(() => undefined)
    })
    const view = show()
    view.unmount()
    expect(signal?.aborted).toBe(true)
  })
})

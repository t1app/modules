// A table of 100 rows stays quick to type in: only the row that changes is drawn again.
import { fireEvent, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { item, openPanel } from '../test/host.tsx'
import type { Row } from '../wire.ts'
import type { WidgetProps } from './props.ts'

const drawn = vi.hoisted(() => ({ rows: [] as string[] }))
vi.mock('./NumberWidget.tsx', () => ({
  NumberWidget: ({ name }: WidgetProps) => {
    drawn.rows.push(String(name))
    return null
  },
}))

test('typing in one of 100 rows draws that row alone', async () => {
  const [row] = item().parts as Row[]
  const parts = Array.from({ length: 100 }, (_, at) => ({ ...row!, id: `r${at + 1}` }))
  openPanel('/notes/notes/morning-mug', {
    'GET /content/notes/notes/morning-mug': { ...item(), parts },
  })
  const cell = await screen.findByLabelText('SKU, row 50')
  await screen.findByRole('button', { name: 'Remove Gifts' })
  drawn.rows = []
  fireEvent.change(cell, { target: { value: 'NEW' } })
  expect(cell).toHaveValue('NEW')
  expect(drawn.rows).toEqual(['In stock, row 50'])
  fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Cup' } })
  expect(drawn.rows).toHaveLength(1)
})

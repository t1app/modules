import { useCallback, useRef } from 'react'
import { useAfterDraw } from '../afterDraw.ts'
import type { FieldMarks } from '../draft/marks.ts'
import { newRow } from '../draft/values.ts'
import { headOf } from '../format.ts'
import { useForm } from '../form/scope.ts'
import { useShell } from '../shell/shell.ts'
import { moveFocus } from '../focus.ts'
import { T } from '../texts.ts'
import type { Field, Row } from '../wire.ts'
import type { Change } from './props.ts'
import { RowLine } from './RowLine.tsx'

interface Props {
  id: string
  field: Field
  rows: Row[]
  /** The names of the first columns: the tags they are for. */
  tags: string[]
  marks: FieldMarks['within'] | undefined
  change: Change
}

/** Rows stand as blocks where their columns don't fit side by side (widgets.css). */
export const rowsClass = (columns: number) => (columns > 7 ? 'rows blocks many' : 'rows blocks')

/** A table to fill in. Only the row that is typed in is drawn again. */
export function RowsWidget({ id, field, rows, tags, marks, change }: Props) {
  const { currency, tried } = useForm()
  const { say } = useShell()
  const table = useRef<HTMLTableElement>(null)
  const cells = field.fields ?? []
  const most = field.max_items ?? Infinity
  const after = useAfterDraw()
  const focusRow = (index: number) =>
    after(() => {
      const lines = table.current?.querySelectorAll('[data-row]')
      const line = lines?.[Math.min(index, lines.length - 1)]
      const first = line?.querySelector<HTMLElement>('input, select, textarea')
      moveFocus(first ?? document.getElementById(`${id}-add`))
    })

  const setCell = useCallback(
    (row: string, cell: string, next: (now: unknown) => unknown) =>
      change((now) =>
        (now as Row[]).map((each) =>
          each.id === row ? { ...each, [cell]: next(each[cell]) } : each,
        ),
      ),
    [change],
  )
  const remove = useCallback(
    (row: string, index: number) => {
      focusRow(index)
      change((now) => (now as Row[]).filter((each) => each.id !== row))
      say({ text: T.rowRemoved })
    },
    // oxlint-disable-next-line react/exhaustive-deps -- focusRow reads only refs and the id
    [change, say, id],
  )
  const sentRows = (tried?.[field.key] ?? []) as Row[]
  const add = () => {
    focusRow(rows.length)
    change((now) => [...(now as Row[]), newRow(field, [...(now as Row[]), ...sentRows], tags)])
    say({ text: T.rowAdded(rows.length + 1) })
  }
  return (
    <>
      {rows.length > 0 && (
        <div className={rowsClass(tags.length + cells.length)}>
          <table ref={table}>
            <thead>
              <tr>
                {tags.map((tag) => (
                  <th key={tag}>{tag}</th>
                ))}
                {cells.map((cell) => (
                  <th key={cell.key}>{headOf(cell, currency)}</th>
                ))}
                <th>
                  <span className="unseen">{T.remove}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row, index) => (
                <RowLine
                  key={row.id}
                  id={`${id}-${row.id}`}
                  row={row}
                  number={index + 1}
                  cells={cells}
                  tags={tags}
                  marks={marks?.[row.id]}
                  removable={rows.length > (field.min_items ?? 0)}
                  setCell={setCell}
                  onRemove={remove}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div>
        {rows.length >= most ? (
          <span className="help" id={`${id}-add`} tabIndex={-1}>
            {T.mostRows(most)}
          </span>
        ) : (
          <button type="button" className="btn small" id={`${id}-add`} onClick={add}>
            {T.add(field.one || T.oneRow)}
          </button>
        )}
      </div>
    </>
  )
}

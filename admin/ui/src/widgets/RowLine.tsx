import { memo } from 'react'
import { canSet, isEmpty, isNewRow } from '../draft/values.ts'
import { tooLong } from '../form/FieldBox.tsx'
import { useForm } from '../form/scope.ts'
import { headOf } from '../format.ts'
import { T } from '../texts.ts'
import type { Field, Row } from '../wire.ts'
import { CopyButton } from './CopyButton.tsx'
import { Value } from './Value.tsx'
import { Widget } from './Widget.tsx'

interface Props {
  id: string
  row: Row
  number: number
  cells: Field[]
  tags: string[]
  /** What is wrong, by cell; '' for the whole row. */
  marks: Record<string, string> | undefined
  removable: boolean
  setCell: (row: string, cell: string, next: (now: unknown) => unknown) => void
  onRemove: (row: string, index: number) => void
}

/** One row, and below it what is wrong with it. */
export const RowLine = memo(function RowLine(props: Props) {
  const { id, row, number, cells, tags, marks, removable, setCell, onRemove } = props
  const wrong: [string, string][] = Object.entries(marks ?? {})
  for (const cell of cells) {
    const long = tooLong(cell, row[cell.key])
    if (long && !marks?.[cell.key]) wrong.push([cell.key, long])
  }
  const { currency } = useForm()
  const isWrong = (cell: string) => wrong.some(([key]) => key === cell)
  const nameOf = (cell: string) => cells.find((each) => each.key === cell)?.label
  const below = wrong.length ? `${id}-wrong` : undefined
  return (
    <>
      <tr data-row>
        {tags.map((tag, at) => (
          <td key={tag} data-label={tag}>
            <input
              type="text"
              id={`${id}-options-${at}`}
              aria-label={T.cell(tag, number)}
              aria-invalid={isWrong('options') || undefined}
              aria-describedby={isWrong('options') ? below : undefined}
              value={row.options?.[at] ?? ''}
              onChange={(event) => {
                const text = event.target.value
                setCell(row.id, 'options', (now) =>
                  tags.map((_, each) => (each === at ? text : ((now as string[])?.[each] ?? ''))),
                )
              }}
            />
          </td>
        ))}
        {cells.map((cell) => {
          const value = row[cell.key]
          return (
            <td
              key={cell.key}
              data-label={headOf(cell, currency)}
              className={cell.copy ? 'copied' : undefined}
            >
              {canSet(cell, isNewRow(row)) ? (
                <Widget
                  id={`${id}-${cell.key}`}
                  field={cell}
                  value={value}
                  name={T.cell(cell.label, number)}
                  invalid={isWrong(cell.key)}
                  describedBy={isWrong(cell.key) ? below : undefined}
                  change={(next) => setCell(row.id, cell.key, next)}
                />
              ) : (
                <Value field={cell} value={value} />
              )}
              {cell.copy && !isEmpty(value) && (
                <CopyButton label={T.cell(cell.label, number)} value={String(value)} />
              )}
            </td>
          )
        })}
        <td className="out">
          <button
            type="button"
            className="x"
            aria-label={T.rowRemove(number)}
            disabled={!removable}
            onClick={() => onRemove(row.id, number - 1)}
          >
            ×
          </button>
        </td>
      </tr>
      {wrong.length > 0 && (
        <tr className="wrong">
          <td colSpan={tags.length + cells.length + 1} className="err" id={below}>
            {wrong.map(([cell, text]) => (
              <span key={cell}>
                {nameOf(cell) && `${nameOf(cell)}: `}
                {text}
              </span>
            ))}
          </td>
        </tr>
      )}
    </>
  )
})

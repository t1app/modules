import { memo, useCallback, type ReactNode } from 'react'
import type { FieldMarks } from '../draft/marks.ts'
import { isEmpty } from '../draft/values.ts'
import { mailAddress } from '../format.ts'
import { T } from '../texts.ts'
import type { Field, Photo, Row } from '../wire.ts'
import { CopyButton } from '../widgets/CopyButton.tsx'
import { PhotosWidget } from '../widgets/PhotosWidget.tsx'
import { RowsWidget } from '../widgets/RowsWidget.tsx'
import { Value } from '../widgets/Value.tsx'
import { Widget } from '../widgets/Widget.tsx'
import type { Change } from '../widgets/props.ts'
import type { FormChange } from './Form.tsx'

interface Props {
  field: Field
  value: unknown
  mark: FieldMarks | undefined
  /** It can't be changed here: its value is shown. */
  locked: boolean
  /** For rows: the names of their first columns. */
  tags: string[]
  /** For photos: the rows one may belong to. */
  rowsField?: Field | null
  rows?: Row[]
  onChange: FormChange
  /** What its ids start with: another one for a form beside the item's. */
  prefix?: string
}

/** The kinds with several inputs, which are named as a group. */
const GROUPS = new Set(['photos', 'rows', 'tags'])

/** One field: its name, its widget, and below it what is wrong or the help. */
export const FieldBox = memo(function FieldBox(props: Props) {
  const { field, value, mark, locked, tags, rowsField, rows, onChange, prefix = 'tkp' } = props
  const id = `${prefix}-${field.key}`
  const change = useCallback<Change>(
    (next, from) => onChange(field.key, next, from),
    [onChange, field.key],
  )
  const wrong = mark?.text || (locked ? '' : tooLong(field, value))
  // How to fill it in is of no use where it can't be; what is said of one that only the
  // server writes is.
  const help = locked && !field.read_only ? '' : field.help
  const below = wrong ? `${id}-wrong` : help ? `${id}-help` : undefined
  const isGroup = (locked && field.kind !== 'link') || GROUPS.has(field.kind) || (field.kind === 'related' && field.many)

  const mailto = field.mailto ? mailAddress(value) : null

  let widget: ReactNode
  if (locked) widget = <Value field={field} value={value} tags={tags} />
  else if (field.kind === 'photos') {
    widget = (
      <PhotosWidget
        id={id}
        field={field}
        photos={value as Photo[]}
        rowsField={rowsField}
        rows={rows}
        marks={mark?.within}
        change={change}
      />
    )
  } else if (field.kind === 'rows') {
    widget = (
      <RowsWidget
        id={id}
        field={field}
        rows={value as Row[]}
        tags={tags}
        marks={mark?.within}
        change={change}
      />
    )
  } else {
    widget = (
      <Widget
        id={id}
        field={field}
        value={value}
        change={change}
        invalid={Boolean(wrong)}
        describedBy={below}
      />
    )
  }
  return (
    <div
      className={wrong ? 'field wrong' : 'field'}
      role={isGroup ? 'group' : undefined}
      aria-labelledby={isGroup ? `${id}-label` : undefined}
      aria-describedby={isGroup ? below : undefined}
    >
      {/* A yes-or-no one has its name beside the box, and a link is its own name. */}
      {(field.kind !== 'bool' || locked) && !(locked && field.kind === 'link') && (
        <div className="label">
          {isGroup ? (
            <span id={`${id}-label`}>{field.label}</span>
          ) : (
            <label htmlFor={id}>{field.label}</label>
          )}
          {field.copy && !isEmpty(value) && <CopyButton label={field.label} value={String(value)} />}
          {mailto && (
            <a className="btn small" href={mailto}>
              {T.write}
            </a>
          )}
        </div>
      )}
      {widget}
      {wrong ? (
        <span className="err" id={`${id}-wrong`}>
          {wrong}
        </span>
      ) : (
        help && (
          <span className="help" id={`${id}-help`}>
            {help}
          </span>
        )
      )}
    </div>
  )
})

/** Said while typing, before the server has to. */
export function tooLong(field: Field, value: unknown): string {
  const most = field.max_length
  const now = typeof value === 'string' ? value.length : 0
  return most && now > most ? T.tooLong(most, now) : ''
}

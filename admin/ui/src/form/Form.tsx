import { useMemo } from 'react'
import type { Marks } from '../draft/marks.ts'
import { canSet, isEmpty, NEW, tagsOf } from '../draft/values.ts'
import type { ContentType, Field, Item, Row } from '../wire.ts'
import { FieldBox } from './FieldBox.tsx'
import { FormContext } from './scope.ts'

/** Sets a field from its value now. `from`: where each tag was before (withField). */
export type FormChange = (field: string, next: (now: unknown) => unknown, from?: number[]) => void

interface Props {
  module: string
  type: ContentType
  id: string
  values: Item
  /** What stands above the form: it isn't said twice. */
  heading: string
  tried: Item | undefined
  marks: Marks | undefined
  editable: boolean
  saving: boolean
  onChange: FormChange
}

/** An item's fields: the main ones, and the narrow column beside them. */
export function Form(props: Props) {
  const { module, type, id, values, heading, tried, marks, editable, saving, onChange } = props
  const isNew = id === NEW
  const currency = values.currency
  const scope = useMemo(
    () => ({ module, type: type.key, id, currency, tried }),
    [module, type.key, id, currency, tried],
  )
  const isLocked = (field: Field) => !editable || !canSet(field, isNew)
  const box = (field: Field) => {
    const rowsField = field.for_rows ? type.fields.find((each) => each.key === field.for_rows) : null
    return (
      <FieldBox
        key={field.key}
        field={field}
        value={values[field.key]}
        mark={marks?.[field.key]}
        locked={isLocked(field)}
        tags={tagsOf(field, values)}
        rowsField={rowsField}
        rows={rowsField ? (values[rowsField.key] as Row[]) : undefined}
        onChange={onChange}
      />
    )
  }
  const isShown = (field: Field): boolean => {
    if (!isLocked(field) || marks?.[field.key]) return true
    if (isNew && field.read_only) return false // only the server writes it, later
    const value = values[field.key]
    if (field.key === type.title_field && value === heading && !field.copy) return false
    return field.kind === 'bool' || !isEmpty(value)
  }
  const shown = type.fields.filter(isShown)
  const main = shown.filter((field) => !field.aside)
  const aside = shown.filter((field) => field.aside)
  return (
    <FormContext value={scope}>
      <div className="form" aria-busy={saving} inert={saving}>
        {main.length > 0 && <div className="box">{main.map(box)}</div>}
        {aside.length > 0 && <div className="box">{aside.map(box)}</div>}
      </div>
    </FormContext>
  )
}

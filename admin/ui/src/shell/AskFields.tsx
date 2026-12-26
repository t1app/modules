// What an action asks for before it runs (`Action.inputs`): its fields, drawn as the item form
// draws them, and sent as an added item's values are.
import { useCallback, useState } from 'react'
import { addition } from '../draft/changes.ts'
import { emptyPlaces } from '../draft/marks.ts'
import { FieldBox, tooLong } from '../form/FieldBox.tsx'
import type { FormChange } from '../form/Form.tsx'
import type { ContentType, Field } from '../wire.ts'

export type Values = Record<string, unknown>

interface Props {
  id: string
  fields: Field[]
  /** What was sent the last time, when the server refused it; else each one's default. */
  values?: Values
  /** What is wrong, by field: the server's words. */
  marks?: Record<string, string>
  onDone: (values: Values) => void
}

/** A form without buttons of its own: the dialog's submit it. What is required and empty, or
 * too long, is marked here, and nothing is sent. */
export function AskFields({ id, fields, values: before, marks: told = {}, onDone }: Props) {
  const [values, setValues] = useState<Values>(
    () => before ?? Object.fromEntries(fields.map((field) => [field.key, field.default])),
  )
  const [marks, setMarks] = useState(told)
  const onChange = useCallback<FormChange>((key, next) => {
    setValues((now) => ({ ...now, [key]: next(now[key]) }))
    setMarks((now) => Object.fromEntries(Object.entries(now).filter(([at]) => at !== key)))
  }, [])
  const asType = { fields, title_field: '' } as unknown as ContentType
  return (
    <form
      id={id}
      className="fields"
      noValidate
      onSubmit={(event) => {
        event.preventDefault()
        const sent = addition(asType, { id: '', ...values })
        const wrong = emptyPlaces(asType, sent)
        for (const field of fields) {
          const long = tooLong(field, values[field.key])
          if (long && !wrong[field.key]) wrong[field.key] = long
        }
        if (Object.keys(wrong).length) setMarks(wrong)
        else onDone(sent.body)
      }}
    >
      {fields.map((field) => (
        <FieldBox
          key={field.key}
          prefix={id}
          field={field}
          value={values[field.key]}
          mark={marks[field.key] ? { text: marks[field.key]!, within: {} } : undefined}
          locked={false}
          tags={[]}
          onChange={onChange}
        />
      ))}
    </form>
  )
}

import { T } from '../texts.ts'
import { inputProps, type WidgetProps } from './props.ts'

export function ChoiceWidget(props: WidgetProps) {
  const { field, value, change } = props
  const offered = field.choices ?? []
  // A value stored that is no choice now (a visitor's language their browser gave) stays a
  // choice of this item: the form shows it as it is, and saves again with it.
  const stored = value === null || value === undefined || value === '' ? null : String(value)
  const own = stored !== null && !offered.some((choice) => choice.value === stored) ? stored : null
  return (
    <select
      {...inputProps(props)}
      value={String(value ?? '')}
      onChange={(event) => {
        const chosen = event.target.value || null
        change(() => chosen)
      }}
    >
      {/* Empty only where it may be, or still is. */}
      {(value === null || (!field.required && field.default === null)) && (
        <option value="">{T.none}</option>
      )}
      {own !== null && <option value={own}>{own}</option>}
      {offered.map((choice) => (
        <option key={choice.value} value={choice.value}>
          {choice.label}
        </option>
      ))}
    </select>
  )
}

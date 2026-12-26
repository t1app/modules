import { inputProps, type WidgetProps } from './props.ts'

export function BoolWidget(props: WidgetProps) {
  const { id, field, value, name, change } = props
  const box = (
    <input
      type="checkbox"
      {...inputProps(props)}
      checked={Boolean(value)}
      onChange={(event) => {
        const on = event.target.checked
        change(() => on)
      }}
    />
  )
  if (name) return box
  return (
    <label className="check" htmlFor={id}>
      {box}
      {field.label}
    </label>
  )
}

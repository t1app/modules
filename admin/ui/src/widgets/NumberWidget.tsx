import { inputProps, type WidgetProps } from './props.ts'

/** A whole number, kept as it is typed: the server says what isn't one. */
export function NumberWidget(props: WidgetProps) {
  return (
    <input
      type="text"
      inputMode="numeric"
      className="short"
      {...inputProps(props)}
      value={String(props.value ?? '')}
      onChange={(event) => {
        const text = event.target.value
        props.change(() => text)
      }}
    />
  )
}

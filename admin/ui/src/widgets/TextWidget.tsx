import { inputProps, type WidgetProps } from './props.ts'

export function TextWidget(props: WidgetProps) {
  return (
    <input
      type="text"
      {...inputProps(props)}
      value={String(props.value ?? '')}
      onChange={(event) => {
        const text = event.target.value
        props.change(() => text)
      }}
    />
  )
}

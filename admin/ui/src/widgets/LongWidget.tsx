import { inputProps, type WidgetProps } from './props.ts'

export function LongWidget(props: WidgetProps) {
  return (
    <textarea
      {...inputProps(props)}
      value={String(props.value ?? '')}
      onChange={(event) => {
        const text = event.target.value
        props.change(() => text)
      }}
    />
  )
}

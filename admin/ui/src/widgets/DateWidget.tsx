import { inputProps, type WidgetProps } from './props.ts'

export function DateWidget(props: WidgetProps) {
  return (
    <input
      type="date"
      {...inputProps(props)}
      value={String(props.value ?? '')}
      onChange={(event) => {
        const day = event.target.value || null
        props.change(() => day)
      }}
    />
  )
}

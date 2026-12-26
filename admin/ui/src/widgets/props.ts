import type { Field } from '../wire.ts'

/** Sets a value from the one there is now. `from` is for tags only (draft/values.ts). */
export type Change = (next: (now: unknown) => unknown, from?: number[]) => void

export interface WidgetProps {
  id: string
  field: Field
  value: unknown
  change: Change
  /** Its name where no label stands beside it: in a row. */
  name?: string
  describedBy?: string
  invalid?: boolean
}

/** What every single input has. */
export const inputProps = ({ id, name, describedBy, invalid }: WidgetProps) => ({
  id,
  'aria-label': name,
  'aria-describedby': describedBy,
  'aria-invalid': invalid || undefined,
})

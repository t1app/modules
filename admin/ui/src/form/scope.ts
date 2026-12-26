import { createContext, useContext } from 'react'
import type { Item } from '../wire.ts'

/** The item whose form a widget is in. */
export interface FormScope {
  module: string
  type: string
  id: string
  currency: string | undefined
  /** What a save sent whose answer was lost: its new rows keep their ids to themselves. */
  tried: Item | undefined
}

export const FormContext = createContext<FormScope | null>(null)

export function useForm(): FormScope {
  const scope = useContext(FormContext)
  if (!scope) throw new Error('only inside a form')
  return scope
}

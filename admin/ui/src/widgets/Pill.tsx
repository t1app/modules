import type { Choice } from '../wire.ts'

const TONES = new Set(['good', 'warn', 'bad', 'info'])

/** A choice as a small mark in its colour. */
export function Pill({ choices, value }: { choices: Choice[] | undefined; value: unknown }) {
  if (value === null || value === undefined || value === '') return null
  const choice = choices?.find((each) => each.value === value)
  const tone = choice && TONES.has(choice.tone) ? choice.tone : ''
  return <span className={`pill ${tone}`}>{choice?.label ?? String(value)}</span>
}

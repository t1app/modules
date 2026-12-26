// What was typed, as a text to copy where it can't be saved any more.
import { T } from '../texts.ts'
import type { Field, Photo, Row } from '../wire.ts'
import { sentOf, type Draft } from './drafts.ts'
import { isEmpty, tagsOf } from './values.ts'

export function typedText(draft: Draft): string {
  const { type, values } = draft
  const touched = sentOf(draft).body
  return type.fields
    .filter((field) => field.key in touched && !isEmpty(values[field.key]))
    .map((field) => `${field.label}: ${asText(field, values[field.key], tagsOf(field, values))}`)
    .join('\n')
}

function asText(field: Field, value: unknown, tags: string[]): string {
  if (field.kind === 'photos') {
    return (value as Photo[]).map((photo) => photo.alt || photo.media).join(', ')
  }
  if (field.kind === 'rows') {
    const lines = (value as Row[]).map((row) =>
      [
        ...tags.map((tag, at) => `${tag} ${row.options?.[at] ?? ''}`),
        ...(field.fields ?? [])
          .filter((cell) => !isEmpty(row[cell.key]))
          .map((cell) => `${cell.label} ${asText(cell, row[cell.key], [])}`),
      ].join(', '),
    )
    return ['', ...lines].join('\n')
  }
  if (field.kind === 'bool') return value ? T.yes : T.no
  if (field.kind === 'choice') {
    return field.choices?.find((each) => each.value === value)?.label ?? String(value)
  }
  return Array.isArray(value) ? value.join(', ') : String(value)
}

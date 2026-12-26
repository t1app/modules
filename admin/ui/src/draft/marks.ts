// Where a form is wrong. The server names places in what was sent (`parts.2.price`); a form
// keeps them by row and photo, so they stay right while rows come and go.
import { T } from '../texts.ts'
import type { ContentType, Field, Item, Photo, Row } from '../wire.ts'
import type { Sent } from './changes.ts'
import { isEmpty } from './values.ts'

export interface FieldMarks {
  /** About the whole field. */
  text: string
  /** By row or photo, then by cell ('' for the whole row). */
  within: Record<string, Record<string, string>>
}

export type Marks = Record<string, FieldMarks>

/** The server's places as marks; `lost` has the messages whose place isn't on the form. */
export function marksFrom(
  type: ContentType,
  sent: Sent,
  places: Record<string, string>,
): { marks: Marks; lost: string[] } {
  const marks: Marks = {}
  const lost: string[] = []
  for (const [place, message] of Object.entries(places)) {
    const [key = '', position, cell = ''] = place.split('.')
    const field = type.fields.find((each) => each.key === key)
    if (!field) {
      lost.push(message)
      continue
    }
    const mark = (marks[key] ??= { text: '', within: {} })
    const id = position === undefined ? undefined : sent.listed[key]?.[Number(position)]
    if (id === undefined) mark.text = mark.text ? `${mark.text} ${message}` : message
    else (mark.within[id] ??= {})[knownCell(field, cell)] = message
  }
  return { marks, lost }
}

/** A cell the form shows; '' for any other, so that its message is under the row. */
function knownCell(field: Field, cell: string): string {
  if (field.kind === 'photos') return cell === 'alt' || cell === 'for' ? cell : ''
  const known = cell === 'options' || field.fields?.some((each) => each.key === cell)
  return known ? cell : ''
}

/** The places, with what to do about a photo that the server doesn't have: one that was
 * added here and never saved is thrown away after a day. */
export function photosGone(
  type: ContentType,
  sent: Sent,
  base: Item,
  places: Record<string, string>,
): Record<string, string> {
  return Object.fromEntries(
    Object.entries(places).map(([place, message]) => {
      const [key = '', position, cell] = place.split('.')
      const isPhoto = type.fields.some((field) => field.key === key && field.kind === 'photos')
      const media = isPhoto && !cell ? sent.listed[key]?.[Number(position)] : undefined
      const isNew = media && !(base[key] as Photo[]).some((photo) => photo.media === media)
      return [place, isNew ? `${message} ${T.photoAgain}` : message]
    }),
  )
}

/** The places of what is required and empty in what would be sent. */
export function emptyPlaces(type: ContentType, sent: Sent): Record<string, string> {
  const places: Record<string, string> = {}
  for (const field of type.fields) {
    if (!(field.key in sent.body)) continue
    const value = sent.body[field.key]
    if (field.kind === 'rows') {
      const rows = (Array.isArray(value) ? value : (value as { set: Row[] }).set) as Row[]
      rows.forEach((row, position) => {
        for (const cell of field.fields ?? []) {
          if (cell.required && cell.key in row && isEmpty(plain(row[cell.key]))) {
            places[`${field.key}.${position}.${cell.key}`] = T.itCantBeEmpty
          }
        }
      })
    }
    if (field.required && isEmpty(plain(value))) {
      places[field.key] =
        field.key === type.title_field ? T.give(type.one, field.label) : T.cantBeEmpty(field.label)
    }
  }
  return places
}

/** A counted number's `{from, to}` as the number it becomes. */
const plain = (value: unknown) =>
  value && typeof value === 'object' && 'to' in value ? value.to : value

/** The marks without those of what changed from `was` to `now`. */
export function stillWrong(type: ContentType, marks: Marks, was: Item, now: Item): Marks {
  let next = marks
  for (const [key, mark] of Object.entries(marks)) {
    if (was[key] === now[key]) continue
    const kind = type.fields.find((field) => field.key === key)?.kind
    const within: FieldMarks['within'] = {}
    if (kind === 'rows' || kind === 'photos') {
      const before = byId(was[key])
      const after = byId(now[key])
      for (const [id, cells] of Object.entries(mark.within)) {
        const [old, row] = [before.get(id), after.get(id)]
        if (!row) continue
        if (row === old) {
          within[id] = cells
          continue
        }
        // Typing about a photo doesn't bring it back; a whole row may be right now.
        const left = Object.entries(cells).filter(([cell]) =>
          cell ? old?.[cell] === row[cell] : kind === 'photos',
        )
        if (left.length) within[id] = Object.fromEntries(left)
      }
    }
    if (next === marks) next = { ...marks }
    if (Object.keys(within).length) next[key] = { text: '', within }
    else delete next[key]
  }
  return next
}

const byId = (list: unknown) =>
  new Map((list as (Row & Photo)[]).map((each) => [String(each.id ?? each.media), each]))

// What a form sends (design §4): a new item whole, of an existing one only what changed.
import type { ContentType, Field, Item, Photo, Row } from '../wire.ts'
import { canSet, isNewRow, tagsOf } from './values.ts'

/** A body, and the rows and photos it lists, by field: a refusal counts places in these. */
export interface Sent {
  body: Record<string, unknown>
  listed: Record<string, string[]>
}

/** A number as it was typed, as the API has it. What isn't a whole number stays a text, for
 * the server to refuse in words. */
function asNumber(value: unknown): unknown {
  if (typeof value !== 'string') return value ?? null
  const text = value.trim()
  if (!text) return null
  const number = Number(text)
  return /^-?\d+$/.test(text) && Number.isSafeInteger(number) ? number : text
}

const toSend = (field: Field, value: unknown) =>
  field.kind === 'number' ? asNumber(value) : (value ?? null)

export function same(field: Field, one: unknown, other: unknown): boolean {
  const [a, b] = [toSend(field, one), toSend(field, other)]
  if (Object.is(a, b)) return true
  if (field.kind === 'datetime' && a && b) return Date.parse(String(a)) === Date.parse(String(b))
  return Array.isArray(a) && JSON.stringify(a) === JSON.stringify(b)
}

/** The changed value; a counted number says from where, so that a sale meanwhile counts. */
const changed = (field: Field, was: unknown, now: unknown) =>
  field.counted ? { from: asNumber(was) ?? 0, to: asNumber(now) } : toSend(field, now)

function wholeRow(field: Field, row: Row): Record<string, unknown> {
  const sent: Record<string, unknown> = { id: row.id }
  if (field.columns_from) sent.options = row.options ?? []
  for (const cell of field.fields ?? []) {
    if (canSet(cell, true)) sent[cell.key] = toSend(cell, row[cell.key])
  }
  return sent
}

function changedRow(field: Field, was: Row, now: Row, isRenamed: boolean) {
  if (was === now && !isRenamed) return null
  const sent: Record<string, unknown> = { id: now.id }
  const isWritten = JSON.stringify(was.options ?? []) !== JSON.stringify(now.options ?? [])
  if (isRenamed || (field.columns_from && isWritten)) {
    sent.options = now.options ?? []
  }
  for (const cell of field.fields ?? []) {
    if (canSet(cell, false) && !same(cell, was[cell.key], now[cell.key])) {
      sent[cell.key] = changed(cell, was[cell.key], now[cell.key])
    }
  }
  return Object.keys(sent).length > 1 ? sent : null
}

/** `columns`: the names the options are written for. When those changed, every row says its
 * options: the server may have others by now. */
function changedRows(field: Field, was: Row[], now: Row[], tags: { was: string[]; now: string[] }) {
  const isRenamed = JSON.stringify(tags.was) !== JSON.stringify(tags.now)
  const before = new Map(was.map((row) => [row.id, row]))
  const set = now.flatMap((row) => {
    const old = before.get(row.id)
    return (old && !isNewRow(row) ? changedRow(field, old, row, isRenamed) : wholeRow(field, row)) ?? []
  })
  const kept = new Set(now.map((row) => row.id))
  const remove = was.filter((row) => !kept.has(row.id)).map((row) => row.id)
  if (!set.length && !remove.length) return null
  return { set, remove, ...(field.columns_from && { columns: tags.now }) }
}

const photo = ({ media, alt, for: row }: Photo) => ({ media, alt, for: row })

function changedPhotos(was: Photo[], now: Photo[]) {
  const before = new Map(was.map((each) => [each.media, each]))
  const set = now.filter((each) => {
    const old = before.get(each.media)
    return !old || old.alt !== each.alt || old.for !== each.for
  })
  const order = now.map((each) => each.media)
  const kept = new Set(order)
  const remove = was.filter((each) => !kept.has(each.media)).map((each) => each.media)
  const left = was.filter((each) => kept.has(each.media)).map((each) => each.media)
  const moved = left.join() !== order.join() // moved, or a new one came
  if (!set.length && !remove.length && !moved) return null
  return { set: set.map(photo), remove, ...(moved && { order }) }
}

type Listed = { id?: unknown; media?: unknown }
const idsOf = (list: Listed[]) =>
  list.map((each) => String(each.id ?? each.media))

/** A new item: every field the member may set. */
export function addition(type: ContentType, values: Item): Sent {
  const sent: Sent = { body: {}, listed: {} }
  for (const field of type.fields) {
    if (!canSet(field, true)) continue
    let value = toSend(field, values[field.key])
    if (field.kind === 'rows') value = (value as Row[]).map((row) => wholeRow(field, row))
    if (field.kind === 'photos') value = (value as Photo[]).map(photo)
    if (field.kind === 'rows' || field.kind === 'photos') {
      sent.listed[field.key] = idsOf(value as Listed[])
    }
    sent.body[field.key] = value
  }
  return sent
}

/** What changed since `was`, which is what the form showed first. */
export function changes(type: ContentType, was: Item, now: Item): Sent {
  const sent: Sent = { body: {}, listed: {} }
  for (const field of type.fields) {
    const [before, after] = [was[field.key], now[field.key]]
    const tags = { was: tagsOf(field, was), now: tagsOf(field, now) }
    if ((before === after && tags.was === tags.now) || !canSet(field, false)) continue
    if (field.kind === 'rows' || field.kind === 'photos') {
      const list =
        field.kind === 'rows'
          ? changedRows(field, before as Row[], after as Row[], tags)
          : changedPhotos(before as Photo[], after as Photo[])
      if (!list) continue
      sent.body[field.key] = list
      sent.listed[field.key] = idsOf(list.set as Listed[])
    } else if (!same(field, before, after)) {
      sent.body[field.key] = changed(field, before, after)
    }
  }
  return sent
}

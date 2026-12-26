// What was typed, carried over to the item as the server has it now.
import type { ContentType, Field, Item, Photo, Row } from '../wire.ts'
import { same } from './changes.ts'
import { canSet, isNewRow, tagsOf } from './values.ts'

export interface Carry {
  /** The ids the server gave to new rows, by their temporary ones. */
  ids?: ReadonlyMap<string, string>
  /** Whose tags count, with the cells below them, where the owner chose. */
  tags?: 'mine' | 'server'
  /** Only these fields; the others stay as they are. */
  only?: ReadonlySet<string>
}

/** `now` was typed from `was`; the item is `fresh`. Answers what the form shows next, and
 * from what its changes are told: where nobody typed, both are the server's. A counted number
 * keeps its start, so that it still adds the right difference. */
export function carry(
  type: ContentType,
  was: Item,
  now: Item,
  fresh: Item,
  how: Carry = {},
): { base: Item; values: Item } {
  const base: Item = { ...was }
  const values: Item = { ...now }
  const fields = type.fields.filter((field) => !how.only || how.only.has(field.key))
  for (const field of fields) {
    if (field.kind === 'rows' || field.kind === 'photos') continue
    const [old, typed, there] = [was[field.key], now[field.key], fresh[field.key]]
    const isTags = how.tags && type.fields.some((each) => each.columns_from === field.key)
    const isMine = isTags
      ? how.tags === 'mine'
      : canSet(field, false) && !same(field, old, typed)
    base[field.key] = isMine && field.counted ? old : there
    values[field.key] = isMine ? typed : there
  }
  for (const field of fields) {
    if (field.kind !== 'rows') continue
    const rows = carryRows(field, { was, now, fresh, tags: tagsOf(field, values) }, how)
    base[field.key] = rows.base
    values[field.key] = rows.values
  }
  for (const field of fields) {
    if (field.kind !== 'photos') continue
    base[field.key] = fresh[field.key]
    values[field.key] = carryPhotos(field, was, now, fresh, values, how)
  }
  if (!how.only) {
    base.id = values.id = fresh.id
    base.currency = values.currency = fresh.currency
  }
  return { base, values }
}

interface Rows {
  was: Item
  now: Item
  fresh: Item
  /** The columns the rows get. */
  tags: string[]
}

function carryRows(field: Field, { was, now, fresh, tags }: Rows, how: Carry) {
  const idOf = (row: Row) => how.ids?.get(row.id) ?? row.id
  const before = new Map((was[field.key] as Row[]).map((row) => [idOf(row), row]))
  const typed = new Map((now[field.key] as Row[]).map((row) => [idOf(row), row]))
  const options = optionsBy(tags, tagsOf(field, was), tagsOf(field, now), tagsOf(field, fresh))
  const isSameColumns = sameTexts(tags, tagsOf(field, fresh))

  const base: Row[] = []
  const values: Row[] = []
  for (const there of fresh[field.key] as Row[]) {
    const [old, mine] = [before.get(there.id), typed.get(there.id)]
    const start: Row = { ...there }
    base.push(start)
    if (old && !mine) continue // the owner took it out
    const next: Row = { ...there }
    if (field.columns_from) {
      const shown = how.tags === 'server' ? undefined : mine
      const isTyped = shown && !sameTexts(old?.options, shown.options)
      if (isTyped || !isSameColumns) next.options = options(there, shown, old)
    }
    if (old && mine) {
      for (const cell of field.fields ?? []) {
        if (!canSet(cell, false) || same(cell, old[cell.key], mine[cell.key])) continue
        if (cell.counted) start[cell.key] = old[cell.key]
        next[cell.key] = mine[cell.key]
      }
    }
    values.push(next)
  }
  for (const row of now[field.key] as Row[]) {
    // One that was sent is among the server's.
    if (!isNewRow(row) || before.has(idOf(row))) continue
    values.push(field.columns_from ? { ...row, options: options(undefined, row, undefined) } : row)
  }
  return { base, values }
}

export const sameTexts = (one: string[] = [], other: string[] = []) =>
  one.length === other.length && one.every((text, at) => text === other[at])

/** A row's option cells for `tags`, each found by its column's name: the owner's where they
 * changed it, the server's otherwise, and what the form showed where the server has no such
 * column. */
function optionsBy(tags: string[], was: string[], now: string[], fresh: string[]) {
  // A tag that stands where one that is gone stood is that one, by its new name.
  const isRenamed = (at: number) =>
    was.length === now.length && !was.includes(now[at]!) && !now.includes(was[at]!)
  const columns = tags.map((tag) => {
    const [wasAt, nowAt] = [was.indexOf(tag), now.indexOf(tag)]
    const oldName = nowAt >= 0 && isRenamed(nowAt) ? was[nowAt]! : tag
    const freshAt = fresh.indexOf(tag)
    return {
      was: was.indexOf(oldName),
      now: nowAt < 0 && wasAt >= 0 && isRenamed(wasAt) ? wasAt : nowAt,
      fresh: freshAt < 0 ? fresh.indexOf(oldName) : freshAt,
    }
  })
  return (there: Row | undefined, mine: Row | undefined, old: Row | undefined): string[] =>
    columns.map((at) => {
      const typed = mine?.options?.[at.now]
      if (typed !== undefined && typed !== (old?.options?.[at.was] ?? '')) return typed
      return there?.options?.[at.fresh] ?? typed ?? ''
    })
}

function carryPhotos(
  field: Field,
  was: Item,
  now: Item,
  fresh: Item,
  values: Item,
  how: Carry,
): Photo[] {
  const mapped = (photo: Photo): Photo => {
    const id = photo.for && how.ids?.get(photo.for)
    return id ? { ...photo, for: id } : photo
  }
  const listOf = (item: Item) => item[field.key] as Photo[]
  const before = new Map(listOf(was).map((each) => [each.media, mapped(each)]))
  const mine = listOf(now).map(mapped)
  const there = new Map(listOf(fresh).map((each) => [each.media, each]))
  const rows = field.for_rows ? (values[field.for_rows] as Row[]) : []
  const known = new Set(rows.map((row) => row.id))
  if (field.for_rows) {
    // One that came elsewhere, and that the form doesn't show yet.
    const old = new Set((was[field.for_rows] as Row[]).map((row) => row.id))
    for (const row of fresh[field.for_rows] as Row[]) if (!old.has(row.id)) known.add(row.id)
  }

  const kept = mine.flatMap((photo) => {
    const [old, now_] = [before.get(photo.media), there.get(photo.media)]
    if (!now_) return old ? [] : [photo] // taken out elsewhere, or new here
    return [
      {
        ...now_,
        alt: old?.alt === photo.alt ? now_.alt : photo.alt,
        for: old?.for === photo.for ? now_.for : photo.for,
      },
    ]
  })
  const ids = new Set(mine.map((photo) => photo.media))
  const isMoved =
    listOf(was)
      .filter((photo) => ids.has(photo.media))
      .map((photo) => photo.media)
      .join() !== mine.filter((photo) => before.has(photo.media)).map((photo) => photo.media).join()
  const isNewLast = mine.every(
    (photo, at) => before.has(photo.media) || mine.slice(at).every((each) => !before.has(each.media)),
  )
  const added = listOf(fresh).filter(({ media }) => !before.has(media) && !ids.has(media))
  let photos = [...kept, ...added]
  if (!isMoved && isNewLast) {
    // The owner left the order alone: it is the server's.
    const place = [...there.keys()]
    const at = ({ media }: Photo) => (there.has(media) ? place.indexOf(media) : place.length)
    photos = photos.toSorted((one, other) => at(one) - at(other))
  }
  // A photo of a row that isn't on the form any more belongs to none.
  return photos.map((photo) =>
    photo.for === null || known.has(photo.for) || !field.for_rows ? photo : { ...photo, for: null },
  )
}

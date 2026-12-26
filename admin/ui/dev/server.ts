// A pretended server for the dev page: it keeps the items in memory and answers as
// fixtures/wire.json shows. It knows only a few of the real one's rules.
import { PanelError } from '../src/host.ts'
import type { ContentType, Item, Module, Photo, Row } from '../src/wire.ts'

export interface PretendType {
  type: ContentType
  items: Item[]
  /** What the list has besides the fields. */
  list?: (item: Item) => Record<string, unknown>
  /** What each action sets. */
  sets?: Record<string, Record<string, unknown>>
  /** The items that wait for the owner. */
  waits?: (item: Item) => boolean
}

export interface PretendModule extends Omit<Module, 'types'> {
  types: PretendType[]
}

type Body = Record<string, unknown>
const LARGEST_PHOTO = 2 * 1024 * 1024
const PRICE = /^\d+([.,]\d{1,2})?$/

export class PretendServer {
  modules: PretendModule[]
  /** The key of a module that was switched off. */
  off = ''
  #count = 0

  constructor(modules: PretendModule[]) {
    this.modules = structuredCloneTypes(modules)
  }

  answer(method: string, address: string, body: unknown): unknown {
    const { pathname, searchParams } = new URL(address, 'http://pretended')
    const [, , moduleKey, typeKey, id, what] = pathname.split('/')
    const on = this.modules.filter((each) => each.key !== this.off)
    if (!moduleKey) return { modules: on.map(describe) }
    if (typeKey === 'export' || id === 'export') return this.#download(typeKey === 'export' ? moduleKey : typeKey!)
    const kept = on
      .find((each) => each.key === moduleKey)
      ?.types.find((each) => each.type.key === typeKey)
    if (!kept) throw new PanelError(404, 'Not found.')
    if (method === 'GET' && what === 'files') return this.#download(id!)
    if (method === 'GET') return id ? find(kept, id) : list(kept, searchParams)
    const sent = body as Body
    if (method === 'PATCH') return this.#save(kept, find(kept, id!), sent)
    if (!id) return this.#save(kept, null, sent)
    const chosen = kept.items.filter((each) => (sent.ids as string[] | undefined)?.includes(each.id))
    if (id === 'delete') {
      kept.items = kept.items.filter((each) => !chosen.includes(each))
      return { count: chosen.length, notice: '' }
    }
    if (id === 'do') {
      const { when } = kept.type.actions.find((each) => each.key === what)!
      const fitting = chosen.filter((each) => !when || when.values.includes(String(each[when.field])))
      if (chosen.length && !fitting.length) {
        throw new PanelError(400, 'This doesn’t apply to what you chose.')
      }
      for (const each of fitting) Object.assign(each, kept.sets?.[what!])
      return { count: fitting.length, notice: '' }
    }
    const from = kept.items.findIndex((each) => each.id === sent.id)
    const [moved] = kept.items.splice(from, 1)
    kept.items.splice(from + (sent.direction === 'up' ? -1 : 1), 0, moved!)
    return null
  }

  photo(_path: string, file: File) {
    if (file.size > LARGEST_PHOTO) {
      throw new PanelError(413, 'This photo is over 2 MB. Try a smaller one.')
    }
    return { media: `m/${++this.#count}`, url: URL.createObjectURL(file) }
  }

  #download(name: string): File {
    return new File(['An example.\n'], `${name}.csv`, { type: 'text/csv' })
  }

  #save(kept: PretendType, item: Item | null, sent: Body) {
    const { fields, currency } = kept.type
    const wrong: Record<string, string> = {}
    const next: Item = item ? { ...item } : { id: `new${++this.#count}`, currency }
    const ids: Record<string, string> = {}
    for (const { key, kind, fields: cells = [], default: empty } of fields) {
      const value = sent[key]
      if (value === undefined) {
        if (!item) next[key] = empty
      } else if (kind === 'rows') {
        const { set, remove } = lists<Row>(value)
        set.forEach((row, at) => {
          for (const cell of cells) {
            const price = row[cell.key]
            if (cell.kind === 'money' && price && !PRICE.test(String(price))) {
              wrong[`${key}.${at}.${cell.key}`] = 'Write the price as a number, like 24.00.'
            }
          }
        })
        const rows = ((next[key] as Row[] | undefined) ?? []).filter((row) => !remove.includes(row.id))
        for (const row of set) {
          const at = rows.findIndex((each) => each.id === row.id)
          const plain = Object.fromEntries(
            Object.entries(row).map(([cell, now]) => [cell, counted(now, rows[at]?.[cell])]),
          )
          if (at >= 0) rows[at] = { ...rows[at]!, ...plain }
          else rows.push({ ...plain, id: (ids[row.id] = `r${++this.#count}`) })
        }
        next[key] = rows
      } else if (kind !== 'photos') next[key] = value
    }
    for (const { key, kind } of fields) {
      if (kind !== 'photos' || !sent[key]) continue
      const { set, remove, order } = lists<Photo>(sent[key])
      let photos = ((next[key] as Photo[] | undefined) ?? []).filter(
        (photo) => !remove.includes(photo.media),
      )
      for (const photo of set) {
        const row = photo.for && (ids[photo.for] ?? photo.for)
        const at = photos.findIndex((each) => each.media === photo.media)
        if (at >= 0) photos[at] = { ...photos[at]!, ...photo, for: row }
        else photos.push({ ...photo, url: '', for: row })
      }
      if (order) photos = order.flatMap((media) => photos.filter((each) => each.media === media))
      next[key] = photos
    }
    if (Object.keys(wrong).length) {
      throw new PanelError(400, 'Not saved. See what’s marked.', wrong)
    }
    if ('changed' in next || !item) next.changed = '2026-12-22'
    if (item) Object.assign(item, next)
    else kept.items.unshift(next)
    return { item: next, notice: '' }
  }
}

const lists = <T extends { id?: string; media?: string }>(value: unknown) =>
  Array.isArray(value)
    ? { set: value as T[], remove: [] as string[], order: undefined }
    : { ...(value as { set: T[]; remove: string[]; order?: string[] }) }

const counted = (now: unknown, there: unknown) =>
  now && typeof now === 'object' && 'from' in now && 'to' in now
    ? Number(there ?? 0) + Number(now.to) - Number(now.from)
    : now

const describe = ({ types, ...module }: PretendModule) => ({
  ...module,
  types: types.map(({ type, items, waits }) => ({
    ...type,
    attention: waits ? items.filter(waits).length : 0,
  })),
})

function find({ items }: PretendType, id: string): Item {
  const item = items.find((each) => each.id === id)
  if (!item) throw new PanelError(404, 'Not found.')
  return item
}

function list({ type, items, list: more }: PretendType, params: URLSearchParams) {
  const q = (params.get('q') ?? '').toLowerCase()
  const found = items
    .filter((item) => !q || JSON.stringify(item).toLowerCase().includes(q))
    .map((item) => ({ ...item, ...more?.(item) }) as Item)
    .filter((item) =>
      type.filters.every(({ key }) => {
        const wanted = params.get(key)
        const value = item[key]
        return !wanted || (Array.isArray(value) ? value.includes(wanted) : String(value) === wanted)
      }),
    )
  const [page, size] = [Number(params.get('page') ?? 1), Number(params.get('per_page') ?? 50)]
  return {
    items: found.slice((page - 1) * size, page * size),
    total: found.length,
    page,
    per_page: size,
  }
}

/** Its own items, so that two panels don't share them. */
const structuredCloneTypes = (modules: PretendModule[]) =>
  modules.map((module) => ({
    ...module,
    types: module.types.map((each) => ({ ...each, items: structuredClone(each.items) })),
  }))

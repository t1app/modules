// What was typed and isn't saved, for every item, while the panel is open.
import { Store, useStore } from '../store.ts'
import type { ContentType, Field, Item, Row } from '../wire.ts'
import type { ChangeRequest } from '../api.ts'
import { carry, sameTexts } from './carry.ts'
import { addition, changes, type Sent } from './changes.ts'
import type { Marks } from './marks.ts'
import { stillWrong } from './marks.ts'
import { isNewRow, NEW, tagsOf, withField } from './values.ts'

/** A save: its request, and the values it was made from. */
export interface Tried {
  request: ChangeRequest
  sent: Sent
  base: Item
  values: Item
}

export interface Draft {
  type: ContentType
  /** What the form showed before anything was typed: a change is told from this. */
  base: Item
  values: Item
  /** Something would be sent (a new item is a draft before that, once it was refused). */
  changed: boolean
  marks: Marks
  /** Why it wasn't saved, where no field can say it. */
  problem: string
  saving: boolean
  /** The save that is on its way, or whose answer was lost: then the next one sends it
   * again first. */
  tried: Tried | null
  /** The item as somebody else changed it, where its columns no longer fit what was typed:
   * the owner chooses between the two. */
  elsewhere: Item | null
  /** How often it was refused: the form goes to the wrong place each time. */
  refusals: number
}

export const draftKey = (module: string, type: string, id: string) => `${module}/${type}/${id}`

export const sentOf = ({ type, base, values }: Pick<Draft, 'type' | 'base' | 'values'>): Sent =>
  base.id === NEW ? addition(type, values) : changes(type, base, values)

export class Drafts extends Store<ReadonlyMap<string, Draft>> {
  constructor() {
    super(new Map())
  }

  /** The item's draft, or the one it would start with. */
  of(key: string, type: ContentType, base: Item): Draft {
    return this.get().get(key) ?? start(type, base)
  }

  /** Sets a field of an item, whose draft starts from `base` when it has none. Nothing can
   * change while it is being saved. */
  edit(
    key: string,
    type: ContentType,
    base: Item,
    field: string,
    next: (now: unknown) => unknown,
    from?: number[],
  ): void {
    const draft = this.of(key, type, base)
    if (draft.saving) return
    const values = withField(type, draft.values, field, next(draft.values[field]), from)
    if (values === draft.values) return
    this.#keep(key, { ...draft, values, marks: stillWrong(type, draft.marks, draft.values, values) })
  }

  /** Notes how saving goes, on a draft made for it when there is none (a new item). */
  note(key: string, type: ContentType, base: Item, what: Partial<Draft>): void {
    this.#put(key, { ...this.of(key, type, base), ...what })
  }

  /** The item is `fresh` on the server now: what was typed is carried over to it. */
  rebase(key: string, fresh: Item): void {
    const draft = this.get().get(key)
    if (!draft || draft.saving || draft.tried || draft.base.id === NEW) return
    const { type, base, values } = draft
    const torn = type.fields.filter((field) => isTorn(field, draft, fresh))
    const held = new Set(torn.flatMap((field) => [field.key, field.columns_from!]))
    const only = held.size
      ? new Set(type.fields.map((field) => field.key).filter((each) => !held.has(each)))
      : undefined
    const elsewhere = held.size ? fresh : null
    this.#keep(key, { ...draft, ...carry(type, base, values, fresh, { only }), elsewhere })
  }

  /** The owner chose, where the columns changed under what was typed: their own tags and
   * option cells, or the server's. Everything else that was typed stays. */
  choose(key: string, tags: 'mine' | 'server'): void {
    const draft = this.get().get(key)
    if (!draft?.elsewhere) return
    const { type, base, values, elsewhere } = draft
    const next = carry(type, base, values, elsewhere, { tags })
    this.#keep(key, { ...draft, ...next, marks: {}, elsewhere: null })
  }

  /** The save arrived, and the item is `item` now, whose draft is at `to`. True: something
   * was typed since, and isn't saved yet. */
  arrived(key: string, to: string, item: Item): boolean {
    const draft = this.get().get(key)
    if (!draft?.tried) return false
    const { type, tried, values } = draft
    this.drop([key])
    if (values === tried.values) return false
    const next = carry(type, tried.values, values, item, { ids: idsOfNewRows(type, tried, item) })
    this.#keep(to, { ...start(type, item), ...next })
    return this.get().has(to)
  }

  /** The form can be typed in again, however saving ended. */
  unlock(key: string): void {
    const draft = this.get().get(key)
    if (draft?.saving) this.#put(key, { ...draft, saving: false })
  }

  drop(keys: string[]): void {
    const now = this.get()
    if (!keys.some((key) => now.has(key))) return
    this.set(new Map([...now].filter(([key]) => !keys.includes(key))))
  }

  get anyChanged(): boolean {
    return [...this.get().values()].some((draft) => draft.changed)
  }

  /** Puts a draft whose values changed; one with nothing to send is none. */
  #keep(key: string, draft: Draft): void {
    const { type, base, values } = draft
    const isNew = base.id === NEW
    const changed = isNew
      ? bodyOf(type, values) !== bodyOf(type, base)
      : Object.keys(changes(type, base, values).body).length > 0
    if (!changed && !isNew && !draft.tried && !draft.elsewhere) return this.drop([key])
    this.#put(key, { ...draft, changed: changed || draft.tried !== null })
  }

  #put(key: string, draft: Draft): void {
    this.set(new Map(this.get()).set(key, draft))
  }
}

/** Whether the owner typed in the tags or below them, and the server's tags are others now. */
function isTorn(field: Field, { base, values }: Draft, fresh: Item): boolean {
  if (field.kind !== 'rows' || !field.columns_from) return false
  const [was, now, there] = [base, values, fresh].map((each) => tagsOf(field, each))
  if (sameTexts(was, there)) return false
  if (!sameTexts(was, now)) return !sameTexts(now, there) // or the same change, made twice
  const before = new Map((base[field.key] as Row[]).map((row) => [row.id, row]))
  return (values[field.key] as Row[]).some((row) => {
    const old = before.get(row.id)
    return old !== undefined && !sameTexts(old.options, row.options)
  })
}

/** What the server calls the new rows that were sent: they come in the order they had. */
function idsOfNewRows(type: ContentType, { base, values }: Tried, item: Item) {
  const ids = new Map<string, string>()
  for (const { key, kind } of type.fields) {
    if (kind !== 'rows') continue
    const old = new Set((base[key] as Row[]).map((row) => row.id))
    const sent = (values[key] as Row[]).filter(isNewRow)
    const came = (item[key] as Row[]).filter((row) => !old.has(row.id))
    // With another number, somebody added some meanwhile: which are ours isn't known.
    if (came.length === sent.length) sent.forEach((row, at) => ids.set(row.id, came[at]!.id))
  }
  return ids
}

const bodyOf = (type: ContentType, values: Item) => JSON.stringify(addition(type, values).body)

const start = (type: ContentType, base: Item): Draft => ({
  type,
  base,
  values: base,
  changed: false,
  marks: {},
  problem: '',
  saving: false,
  tried: null,
  elsewhere: null,
  refusals: 0,
})

export const useDraft = (drafts: Drafts, key: string) => useStore(drafts, (all) => all.get(key))

export const useUnsaved = (drafts: Drafts, key: string) =>
  useStore(drafts, (all) => all.get(key)?.changed ?? false)

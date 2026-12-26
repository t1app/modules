import { useNavigate } from 'react-router'
import { itemKey, Lost, messageOf, newRequest, pathOf } from '../api.ts'
import { draftKey, sentOf, type Draft, type Tried } from '../draft/drafts.ts'
import { emptyPlaces, marksFrom, photosGone } from '../draft/marks.ts'
import { isUploading, NEW } from '../draft/values.ts'
import { asPanelError, PanelError } from '../host.ts'
import { repick } from '../list/usePicked.ts'
import { useShell } from '../shell/shell.ts'
import { focusTitle } from '../shell/Title.tsx'
import { told } from '../shell/Toast.tsx'
import { T } from '../texts.ts'
import type { ContentType, Item, Saved } from '../wire.ts'

/** Saves what the form of `saved` (or of a new item) has now. The owner may leave the form
 * meanwhile, and come back to it: what happens next is decided by the address. */
export function useSave(module: string, type: ContentType, saved: Item | undefined) {
  const { api, drafts, host, picked, placeRef, renamedRef, say } = useShell()
  const navigate = useNavigate()
  const addressOf = ({ id }: Item) => `${host.base}/${module}/${type.key}/${id}`
  const keyOf = ({ id }: Item) => draftKey(module, type.key, id)
  const draftOf = (item: Item): Draft => drafts.of(keyOf(item), type, item)
  const isHere = (item: Item) => placeRef.current === addressOf(item)

  /** Says why it isn't saved: at its places and above the form, or, when the owner has left
   * it, as `away`, with a way back. */
  function stop(item: Item, what: Partial<Draft>, away: (name: string) => string): void {
    const { values, refusals } = draftOf(item)
    drafts.note(keyOf(item), type, item, { ...what, saving: false, refusals: refusals + 1 })
    if (isHere(item)) {
      if (Object.keys(what.marks ?? {}).length) say({ text: T.refused })
      return
    }
    const name = values[type.title_field] || (item.id === NEW ? T.newOne(type.one) : T.untitled)
    const link = { to: addressOf(item), label: T.goBack }
    say({ text: away(String(name)), bad: true, link })
  }

  function refuse(item: Item, { sent, base }: Omit<Tried, 'request'>, places: Record<string, string>, reason: string) {
    const { marks, lost } = marksFrom(type, sent, photosGone(type, sent, base, places))
    const isMarked = Object.keys(marks).length > 0
    const problem = [...lost, ...(isMarked ? [] : [reason])].join(' ')
    stop(item, { marks, problem, tried: null }, (name) =>
      T.leftUnsaved(name, problem || Object.values(places)[0] || T.signedOut),
    )
  }

  function lose(item: Item, error: unknown): void {
    const { status } = asPanelError(error)
    const isSaid = status < 402 || status >= 500 // signed out: across the top; the rest: lost
    const why = isSaid ? '' : `${messageOf(error, T.goneItem(type.one))} `
    stop(item, { problem: why + T.unsure }, T.unsureAway)
  }

  /** Sends it, or sends it again exactly as it was. Null: it wasn't saved. */
  async function send(item: Item, tried: Tried, before: string): Promise<Saved | 'refused' | null> {
    const key = keyOf(item)
    const { values, tried: last } = draftOf(item)
    say(null)
    drafts.note(key, type, item, { saving: true, changed: true, marks: {}, problem: '', tried })
    try {
      const answer = await api.change<Saved>(tried.request, holdsItem(type))
      await arrived(item, answer, Boolean(last), before)
      return answer
    } catch (error) {
      if (error instanceof Lost || !(error instanceof PanelError)) {
        lose(item, error)
        return null
      }
      // What was typed since goes on its way instead.
      if (last && values !== last.values) {
        drafts.note(key, type, item, { tried: null })
        return 'refused'
      }
      const { status, fields } = asPanelError(error)
      refuse(item, tried, fields, status === 401 ? '' : messageOf(error, T.goneItem(type.one)))
      return null
    } finally {
      drafts.unlock(key)
    }
  }

  async function arrived(was: Item, { item, notice }: Saved, again: boolean, before: string) {
    const [old, now] = [itemKey(module, type.key, was.id), itemKey(module, type.key, item.id)]
    // An older answer on its way would put the item back as it was.
    await api.put(now, item)
    const isRenamed = item.id !== was.id
    if (isRenamed && was.id !== NEW) {
      await api.put(old, item) // until the address is the new one
      repick(picked, `${module}/${type.key}`, was.id, item.id)
    }
    const isLeft = drafts.arrived(keyOf(was), keyOf(item), item)
    void api.refresh(module)
    // The first answer, given again, may be older than the item.
    if (again && !isLeft) void api.again(now)
    say(told(was.id === NEW ? T.added : T.saved, [before, notice].filter(Boolean).join(' ')))
    if (isHere(was)) {
      if (isRenamed) {
        renamedRef.current = keyOf(item)
        await navigate(addressOf(item), { replace: true })
      } else if (!isLeft) focusTitle()
    }
    if (isRenamed) setTimeout(() => api.queries.removeQueries({ queryKey: old }))
  }

  return async function save(): Promise<void> {
    if (!saved) return
    const { saving, elsewhere, tried, values: typed } = draftOf(saved)
    if (saving || elsewhere || isUploading(type, typed)) return
    let item = saved
    let notice = ''
    if (tried) {
      const answer = await send(item, tried, '')
      if (!answer) return
      if (answer !== 'refused') ({ item, notice } = answer)
      if (!drafts.get().has(keyOf(item))) return // nothing was typed since
    }
    const { base, values } = draftOf(item)
    const sent = sentOf({ type, base, values })
    const empty = emptyPlaces(type, sent)
    if (Object.keys(empty).length) return refuse(item, { sent, base, values }, empty, '')
    const request =
      base.id === NEW
        ? newRequest('POST', pathOf(module, type.key), sent.body)
        : newRequest('PATCH', pathOf(module, type.key, `/${item.id}`), sent.body)
    await send(item, { request, sent, base, values }, notice)
  }
}

/** Whether it has the item, whole, as every answer to a save does. */
const holdsItem = (type: ContentType) => (answer: unknown) => {
  const item = (answer as Saved | null)?.item
  return typeof item?.id === 'string' && type.fields.every((field) => field.key in item)
}

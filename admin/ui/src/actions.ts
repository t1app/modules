// What can be done with items besides editing them: the type's own actions, and deleting.
import { useMemo } from 'react'
import { isGone, itemKey, Lost, messageOf, pathOf, type Api } from './api.ts'
import { draftKey } from './draft/drafts.ts'
import { asPanelError } from './host.ts'
import { unpick } from './list/usePicked.ts'
import type { Values } from './shell/AskFields.tsx'
import { useShell } from './shell/shell.ts'
import { told } from './shell/Toast.tsx'
import { T } from './texts.ts'
import type { Action, ContentType, Done, Item } from './wire.ts'

interface How {
  /** They were chosen in the list. */
  bulk?: boolean
  /** What the question says about them. */
  note?: string
  /** After it was done, which may be at the second try. */
  onDone?: (done: Done) => void
}

/** Whether the action is one for the item as it is. */
export const fits = ({ when }: Action, item: Item) =>
  !when || when.values.includes(String(item[when.field]))

export function useActions(module: string, type: ContentType) {
  const { api, ask, fill, say, drafts, picked, guard } = useShell()
  return useMemo(() => {
    const here = `${module}/${type.key}`

    /** These items are gone: nothing of them stays. */
    function forget(ids: string[]): void {
      drafts.drop(ids.map((id) => draftKey(module, type.key, id)))
      unpick(picked, here, ids)
    }

    /** Of what was typed, drops that of items that are gone: the answer doesn't name them. */
    async function forgetGone(ids: string[]): Promise<void> {
      const typed = ids.filter((id) => drafts.get().has(draftKey(module, type.key, id)))
      const gone = await Promise.all(typed.map((id) => isGoneNow(api, module, type.key, id)))
      forget(typed.filter((_, at) => gone[at]))
    }

    /** One at a time in this list. When the answer is lost, the message offers to send the
     * same again. With `inputs`, a refusal that names some of them is answered, not said. */
    async function send(
      rest: string,
      ids: string[],
      onDone: (done: Done) => void,
      inputs?: Values,
    ): Promise<Record<string, string>> {
      if (!guard.start(here)) return {}
      let isAllGone = false
      try {
        const body = inputs ? { ids, inputs } : { ids }
        const done = await api.act<Done>(pathOf(module, type.key, rest), body, isDone)
        isAllGone = rest === '/delete' && done.count === ids.length
        onDone(done)
      } catch (error) {
        const { fields } = asPanelError(error)
        if (error instanceof Lost) {
          const run = () => void send(rest, ids, onDone, inputs)
          say({ text: T.maybeDone, bad: true, action: { label: T.tryAgain, run } })
        } else if (inputs && isRefused(error) && namesInputs(fields, inputs)) {
          return fields
        } else say({ text: messageOf(error, T.goneItem(type.one)), bad: true })
      } finally {
        guard.end(here)
        const tell = isAllGone ? api.gone : api.again
        for (const id of ids) void tell(itemKey(module, type.key, id))
        void api.refresh(module)
      }
      return {}
    }

    /** Runs an action on one item or on the chosen ones. One with inputs asks for them first,
     * and again, with what was wrong, when the server refuses them. */
    async function run(action: Action, ids: string[], how: How = {}): Promise<void> {
      const { bulk, note = '', onDone } = how
      const question = {
        title: bulk ? T.bulkAsk(action.label, ids.length) : action.confirm || action.label,
        text: bulk ? [action.confirm, note].filter(Boolean).join(' ') : '',
        yes: action.label,
        bad: action.destructive,
      }
      const path = `/do/${action.key}`
      const after = (done: Done) => {
        say(told(bulk ? T.doneFor(done.count, ids.length) : T.done, done.notice))
        onDone?.(done)
      }
      if (action.inputs?.length) {
        let values: Values | undefined
        let marks: Record<string, string> = {}
        do {
          const filled = await fill({ ...question, fields: action.inputs, values, marks })
          if (!filled) return
          values = filled
          marks = await send(path, ids, after, filled)
        } while (Object.keys(marks).length)
        return
      }
      if (action.confirm || note) {
        if (!(await ask(question))) return
      }
      await send(path, ids, after)
    }

    async function remove(ids: string[], title: string, how: How = {}): Promise<void> {
      const question = title ? T.deleteOne(title) : T.deleteMany(ids.length, type.one, type.many)
      if (!(await ask({ title: question, text: how.note, yes: T.delete, bad: true }))) return
      await send('/delete', ids, (done) => {
        const isAll = done.count === ids.length
        if (isAll) forget(ids)
        else if (done.count) void forgetGone(ids)
        const text = isAll ? T.deleted : T.doneFor(done.count, ids.length)
        say(told(done.count || !done.notice ? text : '', done.notice))
        how.onDone?.(done)
      })
    }
    return { run, remove }
  }, [api, ask, fill, say, drafts, picked, guard, module, type])
}

const isDone = (answer: unknown) => typeof (answer as Done | null)?.count === 'number'

/** The server read what was sent, and refused it. */
const isRefused = (error: unknown) => [400, 422].includes(asPanelError(error).status)

/** The places of a refusal are some of the inputs, and only those. */
const namesInputs = (fields: Record<string, string>, inputs: Values) =>
  Object.keys(fields).length > 0 && Object.keys(fields).every((key) => key in inputs)

async function isGoneNow(api: Api, module: string, type: string, id: string): Promise<boolean> {
  try {
    await api.call('GET', pathOf(module, type, `/${id}`))
    return false
  } catch (error) {
    return isGone(error)
  }
}

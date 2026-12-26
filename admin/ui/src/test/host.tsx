// The panel over a host that answers what fixtures/wire.json shows, which the server's tests
// write: what the panel understands and sends is what the server says and takes.
import { act, render, screen } from '@testing-library/react'
import { useEffect, useState } from 'react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider } from 'react-router'
import json from '../../fixtures/wire.json'
import { Panel, PanelError, type PanelHost } from '../index.ts'
import type { ContentType, Description, Item, ListAnswer } from '../wire.ts'

export const wire = json
export const BASE = '/sites/salon/content'

export const description = () =>
  structuredClone(json.description.answer.body) as unknown as Description
export const notesType = () => description().modules[0]!.types[0]!
export const item = () => structuredClone(json.item.answer.body) as unknown as Item
export const listOf = (items: Partial<Item>[], total = items.length): ListAnswer => ({
  items: items.map((each) => ({
    ...structuredClone(json.list.answer.body.items[0]!),
    ...each,
  })) as unknown as Item[],
  total,
  page: 1,
  per_page: 50,
})
export const LABELS = ['cups', 'gifts', 'kitchen'].map((id) => ({
  id,
  name: id[0]!.toUpperCase() + id.slice(1),
  parent: null,
  notes: 1,
}))
export const refusal = () => {
  const { message, fields } = json.refused.answer.bodies.app.error
  return new PanelError(400, message, fields)
}

export interface Call {
  method: string
  path: string
  body: unknown
}
type Answer = unknown | ((call: Call) => unknown)

/** What the host answers, by method and path; a list's by its path without the search. An
 * error in place of an answer is thrown. */
const usual = (): Record<string, Answer> => ({
  'GET /content': description(),
  'GET /content/notes/notes': json.list.answer.body,
  'GET /content/notes/notes/morning-mug': item(),
  'GET /content/notes/labels': { items: LABELS, total: 3, page: 1, per_page: 200 },
  'POST /content/notes/notes': json.add.answer.body,
  'GET /content/notes/notes/dinner-plate': json.add.answer.body.item,
  'PATCH /content/notes/notes/morning-mug': json.change.answer.body,
  'POST /content/notes/notes/do/finish': json.action.answer.body,
  'POST /content/notes/notes/delete': json.delete.answer.body,
  'POST /content/notes/labels/move': json.move.answer.body,
  'UPLOAD /content/notes/notes/photos': json.photo.answer.body,
})

/** `over`: the panel lies over the page `/sites/salon/`, which keeps it as `over` says. */
export function openPanel(
  at: string,
  answers: Record<string, Answer> = {},
  over?: Partial<PanelHost>,
  known?: Description,
  more?: Partial<PanelHost>,
) {
  const calls: Call[] = []
  const keys = new Map<Call, string | undefined>()

  const answered = { ...usual(), ...answers }
  async function answer(call: Call): Promise<unknown> {
    calls.push(call)
    const found = answered[`${call.method} ${call.path.split('?')[0]}`]
    const given = typeof found === 'function' ? await found(call) : found
    if (given === undefined) throw new Error(`no answer for ${call.method} ${call.path}`)
    if (given instanceof Error) throw given
    return given instanceof Blob ? given : structuredClone(given)
  }
  const signedIn: string[] = []
  const host: PanelHost = {
    call: (method, path, body, headers) => {
      const call = { method, path, body }
      keys.set(call, headers?.['Idempotency-Key'])
      return answer(call)
    },
    upload: (path, file) => answer({ method: 'UPLOAD', path, body: file }),
    website: { name: 'Salon' },
    base: BASE,
    links: { app: '/app/sites/salon/', website: '/app/sites/salon/open/' },
    signIn: () => signedIn.push('sign in'),
    ...(over && { close: () => void router.navigate('/sites/salon/'), ...over }),
    ...more,
  }
  let setAsOf: (asOf: number) => void = () => {}
  function Page() {
    const [asOf, set] = useState(0)
    useEffect(() => {
      setAsOf = set
    }, [])
    return <Panel host={host} asOf={asOf} known={known} />
  }
  const router = createMemoryRouter(
    [
      { path: over ? '/sites/salon/*' : `${BASE}/*`, element: <Page /> },
      { path: '/elsewhere', element: <p>Elsewhere</p> },
    ],
    { initialEntries: [`${BASE}${at}`] },
  )
  render(<RouterProvider router={router} />)
  return {
    /** From now on, `key` ("GET /content") is answered so. */
    answers: answered,
    calls,
    /** The key a request was sent with. */
    keyOf: (call: Call) => keys.get(call),
    router,
    setAsOf: (asOf: number) => act(() => setAsOf(asOf)),
    signedIn,
    user: userEvent.setup(),
    /** What was sent, reads left out. */
    sent: () => calls.filter(({ method }) => method !== 'GET'),
    asked: (path: string) => calls.filter((call) => call.path.split('?')[0] === path),
  }
}

/** The form of the fixture's item, open. */
export async function openItem(answers?: Record<string, Answer>) {
  const panel = openPanel('/notes/notes/morning-mug', answers)
  await screen.findByRole('heading', { level: 1, name: 'Morning mug' })
  await screen.findByRole('button', { name: 'Remove Gifts' })
  return panel
}

export const save = () => screen.getByRole('button', { name: 'Save' })

/** A description with something changed in its first type. */
export function describedAs(change: (type: ContentType, all: Description) => void): Description {
  const all = description()
  change(all.modules[0]!.types[0]!, all)
  return all
}

// Saving when something goes wrong on the way, or the owner doesn't wait for it.
import { act, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, test } from 'vitest'
import { PanelError } from '../host.ts'
import { describedAs, item, openItem, openPanel, save, wire } from '../test/host.tsx'
import { T } from '../texts.ts'
import type { Item, Row } from '../wire.ts'

const AT = '/content/notes/notes/morning-mug'
const LOST = () => new TypeError('Failed to fetch')
type Panel = Awaited<ReturnType<typeof openItem>>
type Notes = Item & { parts: Row[]; sizes: string[] }
const notes = (change: (item: Notes) => void = () => {}): Notes => {
  const next = item() as Notes
  change(next)
  return next
}
/** An answer that comes when it is told to. */
function later() {
  let give: (answer: unknown) => void = () => {}
  const answer = new Promise((resolve) => (give = resolve))
  return { answer: () => answer, give: (given: unknown) => act(async () => give(given)) }
}
const patches = ({ sent }: Panel) => sent().filter(({ method }) => method === 'PATCH')

async function fill(user: Panel['user'], label: string, text: string) {
  const input = screen.getByLabelText(label)
  await user.clear(input)
  await user.type(input, text)
}
async function addPart(user: Panel['user']) {
  await user.click(screen.getByRole('button', { name: 'Add a part' }))
  await fill(user, 'Colour, row 3', 'Green')
  await fill(user, 'Price, row 3', '27')
}
/** A server that remembers what it did, by key, as the real one: the first answer is given
 * again. `lose`: does it, but the answer doesn't arrive. */
function remembering(panel: { answers: Record<string, unknown>; keyOf: Panel['keyOf'] }) {
  const state = { item: notes(), lose: true, done: 0 }
  const answered = new Map<string, unknown>()
  const apply = (body: Record<string, unknown>) => {
    state.done += 1
    const now = structuredClone(state.item)
    if (typeof body.title === 'string') now.title = body.title
    const { set = [], remove = [] } = (body.parts ?? {}) as { set?: Row[]; remove?: string[] }
    now.parts = now.parts.filter((row) => !remove.includes(row.id))
    for (const { id, ...cells } of set) {
      const row = now.parts.find((each) => each.id === id)
      if (!row) now.parts.push({ ...cells, id: `r${now.parts.length + 1}` })
      else {
        const { stock, ...plain } = cells as { stock?: { from: number; to: number } }
        Object.assign(row, plain)
        if (stock) row.stock = Number(row.stock) + stock.to - stock.from
      }
    }
    state.item = now
    return { item: structuredClone(now), notice: '' }
  }
  panel.answers[`GET ${AT}`] = () => state.item
  panel.answers[`PATCH ${AT}`] = (call: Parameters<Panel['keyOf']>[0]) => {
    const key = panel.keyOf(call)!
    if (!answered.has(key)) answered.set(key, apply(call.body as Record<string, unknown>))
    if (state.lose) throw LOST()
    return answered.get(key)
  }
  return state
}
const stockOf = ({ item: { parts } }: { item: Notes }) => parts.map((row) => row.stock)

test('one added and one sold, and the answer was lost: it counts once', async () => {
  const panel = await openItem()
  const { user, keyOf } = panel
  const server = remembering(panel)
  await fill(user, 'In stock, row 1', '8')
  await addPart(user)
  await user.click(save())
  expect(await screen.findByText(T.unsure)).toBeInTheDocument()
  server.item.parts[0]!.stock = 7 // one was sold: it looks as if nothing had been saved
  server.lose = false
  await user.click(save())
  expect(await screen.findByText('Saved')).toBeInTheDocument()
  expect(stockOf(server)).toEqual([7, 3, 0])
  expect(server.done).toBe(1)
  // The very same request came twice.
  const [first, second] = patches(panel)
  expect(second).toEqual(first)
  expect(keyOf(first!)).toMatch(/^[A-Za-z0-9_-]{32}$/)
  expect(keyOf(second!)).toBe(keyOf(first!))
  // And the form shows what is there now, not that first answer.
  await waitFor(() => expect(screen.getByLabelText('In stock, row 1')).toHaveValue('7'))
  expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
})

test('what was typed since goes on top, as a save of its own', async () => {
  const panel = await openItem()
  const { user, keyOf } = panel
  const server = remembering(panel)
  await fill(user, 'In stock, row 1', '9')
  await addPart(user)
  await user.click(save())
  await screen.findByText(T.unsure)
  await fill(user, 'Title', 'Large mug')
  await fill(user, 'In stock, row 1', '10')
  await fill(user, 'Price, row 3', '28') // of the new row, which has an id of the server's now
  server.lose = false
  await user.click(save())
  await waitFor(() => expect(patches(panel)).toHaveLength(3))
  const [first, again, rest] = patches(panel)
  expect(again).toEqual(first)
  expect(rest!.body).toEqual({
    title: 'Large mug',
    parts: {
      set: [
        { id: 'r1', stock: { from: 9, to: 10 } },
        { id: 'r3', price: '28' },
      ],
      remove: [],
      columns: ['Colour', 'Size'],
    },
  })
  expect(keyOf(rest!)).not.toBe(keyOf(first!))
  await screen.findByRole('heading', { name: 'Large mug' })
  expect(stockOf(server)).toEqual([10, 3, 0])
})

test('while no answer comes, it stays the same request', async () => {
  const panel = await openItem({ [`PATCH ${AT}`]: new PanelError(502, '') })
  const { user, answers, keyOf } = panel
  await fill(user, 'Title', 'Large mug')
  for (const thrown of [LOST(), new PanelError(401, ''), new PanelError(404, '')]) {
    await user.click(save())
    await waitFor(() => expect(save()).toHaveAttribute('aria-disabled', 'false'))
    expect(screen.getByText(T.unsure, { exact: false })).toBeInTheDocument()
    answers[`PATCH ${AT}`] = thrown
  }
  await user.click(save())
  await waitFor(() => expect(patches(panel)).toHaveLength(4))
  expect(new Set(patches(panel).map(keyOf)).size).toBe(1)
})

test('refused at the second try, it wasn’t saved at the first: what is there now is sent', async () => {
  const panel = await openItem({ [`PATCH ${AT}`]: LOST() })
  const { user, answers, keyOf } = panel
  await fill(user, 'Fee', 'much')
  await user.click(save())
  await screen.findByText(T.unsure)
  await fill(user, 'Fee', '4')
  answers[`PATCH ${AT}`] = ({ body }: { body: { fee: string } }) => {
    if (body.fee === 'much') throw new PanelError(400, 'Not saved.', { fee: 'Write a number.' })
    return wire.change.answer.body
  }
  await user.click(save())
  expect(await screen.findByText(/^Saved/)).toBeInTheDocument()
  expect(patches(panel).map(({ body }) => body)).toEqual([{ fee: 'much' }, { fee: 'much' }, { fee: '4' }])
  const [first, second, third] = patches(panel).map(keyOf)
  expect(first).toBe(second)
  expect(third).not.toBe(first)
  expect(screen.queryByText('Write a number.')).not.toBeInTheDocument()
})

test('a new item whose answer was lost is added once, with what was typed since', async () => {
  const { user, sent, answers, keyOf, router } = openPanel('/notes/notes/new', {
    'POST /content/notes/notes': LOST(),
    'PATCH /content/notes/notes/dinner-plate': wire.add.answer.body,
  })
  await user.type(await screen.findByLabelText('Title'), 'Dinner plate')
  await user.type(screen.getByLabelText('Price, row 1'), '29')
  await user.click(save())
  expect(await screen.findByText(T.unsure)).toBeInTheDocument()
  await user.type(screen.getByLabelText('Title'), ', big')
  answers['POST /content/notes/notes'] = wire.add.answer.body
  await user.click(save())
  await waitFor(() => expect(sent()).toHaveLength(3))
  const [first, again, rest] = sent()
  expect(again).toEqual(first)
  expect(keyOf(again!)).toBe(keyOf(first!))
  expect(rest).toEqual({
    method: 'PATCH',
    path: '/content/notes/notes/dinner-plate',
    body: { title: 'Dinner plate, big' },
  })
  await waitFor(() => expect(router.state.location.pathname).toMatch(/dinner-plate$/))
})

test.each([null, {}, 'ok', { item: null }, { item: { id: 'morning-mug' } }])(
  'an answer without a whole item (%j) counts as lost, and the form opens again',
  async (answer) => {
    const { user } = await openItem({ [`PATCH ${AT}`]: () => answer })
    await user.type(screen.getByLabelText('Title'), '!')
    await user.click(save())
    expect(await screen.findByText(T.unsure)).toBeInTheDocument()
    expect(screen.getByLabelText('Title').closest('.form')).not.toHaveAttribute('inert')
  },
)

test('left with an unknown outcome, it isn’t called unsaved', async () => {
  const slow = later()
  const { user } = await openItem({ [`PATCH ${AT}`]: slow.answer })
  await user.type(screen.getByLabelText('Title'), '!')
  await user.click(save())
  await user.click(screen.getByRole('link', { name: 'Labels' }))
  await screen.findByRole('heading', { name: 'Labels' })
  await slow.give(Promise.reject(LOST()))
  expect(
    await screen.findByText(/We couldn’t tell whether “Morning mug!” was saved\./),
  ).toBeInTheDocument()
  expect(screen.queryByText(/wasn’t saved/)).not.toBeInTheDocument()
  await user.click(screen.getByRole('link', { name: 'Go back to it' }))
  expect(await screen.findByText(T.unsure)).toBeInTheDocument()
})

test('an older answer that comes after the save doesn’t bring the old item back', async () => {
  const { user, answers, asked } = await openItem()
  const old = later()
  await user.type(screen.getByLabelText('Title'), '!')
  answers[`GET ${AT}`] = old.answer
  await user.click(screen.getByRole('button', { name: 'Mark as done' })) // reads it again
  await waitFor(() => expect(asked(AT)).toHaveLength(2))
  await user.click(save())
  expect(await screen.findByText(/^Saved/)).toBeInTheDocument()
  await old.give(item())
  await act(() => new Promise((later) => setTimeout(later, 20)))
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Morning mug, large')
  expect(screen.getByLabelText('Title')).toHaveValue('Morning mug, large')
})

test('a save refused after the owner left is said by name, with a way back', async () => {
  const slow = later()
  const { user } = await openItem({ [`PATCH ${AT}`]: slow.answer })
  await user.type(screen.getByLabelText('Title'), '!')
  await user.click(save())
  await user.click(screen.getByRole('link', { name: 'Labels' }))
  await screen.findByRole('heading', { name: 'Labels' })
  await slow.give(Promise.reject(new PanelError(400, 'There is no room left.')))
  expect(
    await screen.findByText(/“Morning mug!” wasn’t saved\. There is no room left\./),
  ).toBeInTheDocument()
  await user.click(screen.getByRole('link', { name: 'Go back to it' }))
  expect(await screen.findByLabelText('Title')).toHaveValue('Morning mug!')
})

test('while it is being saved, nothing can be typed or uploaded', async () => {
  const slow = later()
  const { user } = await openItem({ [`PATCH ${AT}`]: slow.answer })
  await user.type(screen.getByLabelText('Title'), '!')
  await user.click(save())
  const form = screen.getByLabelText('Title').closest('.form')!
  expect(form).toHaveAttribute('inert')
  expect(form).toContainElement(screen.getByLabelText('Add photos'))
  await slow.give(Promise.reject(new PanelError(400, 'No.')))
  await waitFor(() => expect(form).not.toHaveAttribute('inert'))
})

test('coming back during a save that changes the id: the new address, and the old one is forgotten', async () => {
  const slow = later()
  const renamed = { ...item(), id: 'evening-mug', title: 'Evening mug' }
  const { user, router, asked } = await openItem({
    [`PATCH ${AT}`]: slow.answer,
    'GET /content/notes/notes/evening-mug': renamed,
  })
  await user.click(screen.getByRole('link', { name: '← Notes' }))
  await user.click(await screen.findByLabelText('Select Morning mug'))
  await user.click(screen.getByRole('link', { name: /^Morning mug/ }))
  await user.type(await screen.findByLabelText('Title'), '!')
  await user.click(save())
  await user.click(screen.getByRole('link', { name: '← Notes' }))
  await user.click(await screen.findByRole('link', { name: /^Morning mug/ }))
  await screen.findByRole('button', { name: 'Saving…' })
  const reads = asked(AT).length
  await slow.give({ item: renamed, notice: '' })
  await waitFor(() => expect(router.state.location.pathname).toMatch(/evening-mug$/))
  expect(await screen.findByRole('heading', { name: 'Evening mug' })).toBeInTheDocument()
  expect(asked(AT)).toHaveLength(reads)
  // It stays chosen, by its new id.
  await user.click(screen.getByRole('link', { name: '← Notes' }))
  expect(await screen.findByText('1 selected')).toBeInTheDocument()
  expect(screen.getByLabelText('Select Morning mug')).not.toBeChecked()
})

describe('the columns changed elsewhere while the form was open', () => {
  /** Something is typed; then the item is read again, with its columns turned, other
   * sizes and one sold of the first. */
  async function reread(typing: (user: Panel['user']) => Promise<void>) {
    const panel = await openItem()
    const { user, answers } = panel
    await typing(user)
    answers[`GET ${AT}`] = notes((now) => {
      now.sizes = ['Size', 'Colour']
      now.parts[0]!.options = ['Big', 'Clay']
      now.parts[1]!.options = ['Tall', 'Sea blue']
      now.parts[0]!.stock = 6
    })
    await user.click(screen.getByRole('button', { name: 'Mark as done' }))
    await waitFor(() => expect(panel.asked(AT)).toHaveLength(2))
    answers[`PATCH ${AT}`] = wire.change.answer.body
    return panel
  }
  async function torn() {
    const panel = await reread(async (user) => {
      await fill(user, 'Colour, row 1', 'Red')
      await fill(user, 'Price, row 1', '30')
      await fill(user, 'Title', 'Large mug')
      await addPart(user)
    })
    expect(await screen.findByText(/was changed elsewhere/)).toBeInTheDocument()
    expect(save()).toBeDisabled()
    expect(screen.getByLabelText('Colour, row 1')).toHaveValue('Red')
    return panel
  }
  const newPart = (options: string[]) => ({
    id: 'new-1',
    options,
    price: '27',
    counted: true,
    stock: 0,
    sku: '',
  })

  test('keeping the typed ones overwrites only the cells that were typed', async () => {
    const panel = await torn()
    await panel.user.click(screen.getByRole('button', { name: 'Keep what I typed' }))
    expect(screen.getByLabelText('In stock, row 1')).toHaveValue('6')
    expect(screen.getByLabelText('Size, row 2')).toHaveValue('Tall')
    await panel.user.click(save())
    await waitFor(() => expect(patches(panel)).toHaveLength(1))
    expect(patches(panel)[0]!.body).toEqual({
      title: 'Large mug',
      sizes: ['Colour', 'Size'],
      parts: {
        set: [
          { id: 'r1', options: ['Red', 'Big'], price: '30' },
          { id: 'r2', options: ['Sea blue', 'Tall'] }, // what the server has, in these columns
          newPart(['Green', '']),
        ],
        remove: [],
        columns: ['Colour', 'Size'],
      },
    })
  })

  test('taking the new ones puts back only the columns and their cells', async () => {
    const panel = await torn()
    await panel.user.click(screen.getByRole('button', { name: 'Take the new ones' }))
    expect(screen.getByLabelText('Colour, row 1')).toHaveValue('Clay')
    await panel.user.click(save())
    await waitFor(() => expect(patches(panel)).toHaveLength(1))
    expect(patches(panel)[0]!.body).toEqual({
      title: 'Large mug',
      parts: {
        set: [{ id: 'r1', price: '30' }, newPart(['', 'Green'])],
        remove: [],
        columns: ['Size', 'Colour'],
      },
    })
  })

  test('nothing is asked when only prices, stock or new rows were typed', async () => {
    const panel = await reread(async (user) => {
      await fill(user, 'Price, row 1', '30')
      await fill(user, 'In stock, row 2', '5')
      await addPart(user)
    })
    await waitFor(() => expect(screen.getByLabelText('Size, row 2')).toHaveValue('Tall'))
    expect(screen.queryByText(/was changed elsewhere/)).not.toBeInTheDocument()
    await panel.user.click(save())
    await waitFor(() => expect(patches(panel)).toHaveLength(1))
    expect(patches(panel)[0]!.body).toEqual({
      parts: {
        set: [
          { id: 'r1', price: '30' },
          { id: 'r2', stock: { from: 3, to: 5 } },
          newPart(['', 'Green']),
        ],
        remove: [],
        columns: ['Size', 'Colour'],
      },
    })
  })
})

test('the module is switched off with something typed: it can be read, copied and discarded', async () => {
  const { user, answers } = await openItem({
    [`PATCH ${AT}`]: new PanelError(404, 'Not found.'),
  })
  await fill(user, 'Text', 'A long story.')
  await fill(user, 'SKU, row 1', 'NEW')
  answers['GET /content'] = { modules: [] }
  await user.click(save())
  expect(await screen.findByText(/can’t be saved now/)).toBeInTheDocument()
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Morning mug')
  expect(screen.getByText('A long story.')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Copy what I typed' }))
  const copied = await navigator.clipboard.readText()
  expect(copied).toContain('Text: A long story.')
  expect(copied).toContain('Colour Clay, Size Small, Price 24.00, Count stock Yes, In stock 7, SKU NEW')
  // Elsewhere, the menu leads back to it.
  await user.click(screen.getByRole('button', { name: 'Discard' }))
  expect(await screen.findByText(/nothing to manage/)).toBeInTheDocument()
})

test('text of a module that is off is found again from the menu', async () => {
  const { user, answers, router } = await openItem()
  await user.type(screen.getByLabelText('Title'), '!')
  await user.click(screen.getByRole('link', { name: 'Labels' }))
  answers['GET /content'] = describedAs((_, all) => all.modules[0]!.types.shift())
  await user.click(await screen.findByRole('button', { name: 'Move Gifts up' })) // asks again
  const menu = screen.getByRole('navigation', { name: 'Admin' })
  await within(menu).findByText('Not saved')
  await user.click(within(menu).getByRole('link', { name: 'Morning mug!' }))
  expect(router.state.location.pathname).toMatch(/morning-mug$/)
  expect(await screen.findByRole('heading', { level: 1 })).toHaveTextContent('Morning mug!')
})

test('the right to edit is lost with something typed', async () => {
  const { user, answers } = await openItem({ [`PATCH ${AT}`]: new PanelError(403, 'Not allowed.') })
  await user.type(screen.getByLabelText('Title'), '!')
  answers['GET /content'] = describedAs((type) => {
    type.can.edit = false
  })
  await user.click(save())
  expect(await screen.findByText(/can’t be saved now/)).toBeInTheDocument()
  expect(screen.getByRole('group', { name: 'Title' })).toHaveTextContent('Morning mug!')
  await user.click(screen.getByRole('button', { name: 'Discard' }))
  expect(screen.queryByText('Morning mug!')).not.toBeInTheDocument()
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(/^Morning mug$/)
})

/** A new photo, refused at `place`; answers its card. */
async function refusedPhoto(place: string) {
  const { user } = await openItem({
    [`PATCH ${AT}`]: new PanelError(400, 'Not saved.', { [place]: 'This photo isn’t here any more.' }),
  })
  await user.upload(
    screen.getByLabelText('Add photos'),
    new File(['x'], 'green.jpg', { type: 'image/jpeg' }),
  )
  await screen.findByRole('button', { name: 'Remove photo 3' })
  await waitFor(() => expect(save()).toBeEnabled())
  await user.click(save())
  const photo = screen.getByRole('group', { name: 'Photo 3' })
  await within(photo).findByText(/^This photo isn’t here any more\./)
  return { user, photo }
}

test('a photo the server doesn’t have any more has to be added again', async () => {
  const { user, photo } = await refusedPhoto('photos.0')
  expect(photo).toHaveTextContent('Remove it and add it again.')
  expect(screen.getByRole('button', { name: 'Remove photo 3' })).toHaveFocus()
  // Typing what it shows doesn't bring it back.
  await user.type(screen.getByLabelText('What photo 3 shows'), 'Green')
  expect(photo).toHaveTextContent('Remove it and add it again.')
})

test('a photo’s refused text is marked at that photo', async () => {
  const { photo } = await refusedPhoto('photos.0.alt')
  expect(photo).not.toHaveTextContent('add it again')
  expect(within(photo).getByLabelText('What photo 3 shows')).toBeInvalid()
})

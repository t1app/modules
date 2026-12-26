import { act, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, test } from 'vitest'
import { PanelError } from '../host.ts'
import { T } from '../texts.ts'
import {
  describedAs,
  item,
  listOf,
  openItem,
  openPanel,
  refusal,
  save,
  wire,
} from '../test/host.tsx'

const ITEM = '/content/notes/notes/morning-mug'
const photo = (name: string) => new File(['x'], name, { type: 'image/jpeg' })

test('a change sends exactly what the wire shows', async () => {
  const { user, sent } = await openItem()
  const title = screen.getByLabelText('Title')
  await user.clear(title)
  await user.type(title, 'Morning mug, large')
  await user.selectOptions(screen.getByLabelText('State'), 'Done')
  await user.click(screen.getByRole('button', { name: 'Remove Gifts' }))
  const stock = screen.getByLabelText('In stock, row 1')
  await user.clear(stock)
  await user.type(stock, '9')

  await user.click(screen.getByRole('button', { name: 'Remove row 2' }))
  await user.click(screen.getByRole('button', { name: 'Add a part' }))
  await user.type(screen.getByLabelText('Colour, row 2'), 'Green')
  await user.type(screen.getByLabelText('Size, row 2'), 'Large')
  await user.type(screen.getByLabelText('Price, row 2'), '27.00')
  await user.clear(screen.getByLabelText('In stock, row 2'))
  await user.type(screen.getByLabelText('In stock, row 2'), '4')
  await user.type(screen.getByLabelText('SKU, row 2'), 'MUG-GR')

  await user.click(screen.getByRole('button', { name: 'Remove photo 2' }))
  const shows = screen.getByLabelText('What photo 1 shows')
  await user.clear(shows)
  await user.type(shows, 'Brown mug beside a book')
  await user.selectOptions(screen.getByLabelText('What photo 1 is for'), 'Clay, Small')
  await user.upload(screen.getByLabelText('Add photos'), photo('green.jpg'))
  await user.selectOptions(await screen.findByLabelText('What photo 2 is for'), 'Green, Large')
  await user.click(screen.getByRole('button', { name: 'Move photo 2 earlier' }))

  await user.click(save())
  // What happened is said, with what the server adds, and the form shows its answer.
  expect(await screen.findByText(/^Saved\. It's done/)).toBeInTheDocument()
  const { set, ...photos } = wire.change.request.body.photos
  expect(sent().at(-1)).toEqual({
    method: 'PATCH',
    path: ITEM,
    body: {
      ...wire.change.request.body,
      photos: { ...photos, set: set.toReversed() }, // `order` has their order
    },
  })
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Morning mug, large')
  expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
  expect(screen.getByLabelText('Due')).toHaveValue('')
})

test('a new item sends its defaults and what was typed, and becomes the item in the answer', async () => {
  const { user, sent, router } = openPanel('/notes/notes/new')
  await user.type(await screen.findByLabelText('Title'), 'Dinner plate')
  await user.type(screen.getByLabelText('Price, row 1'), '29.00')
  expect(screen.getByText('€')).toBeInTheDocument() // the fee, in the type's currency
  expect(screen.queryByText('Priority')).not.toBeInTheDocument() // only the server writes it
  await user.selectOptions(await screen.findByLabelText('Notebook'), 'Kitchen')
  await user.click(save())
  expect(await screen.findByText('Added')).toBeInTheDocument()
  expect(sent()[0]).toEqual({
    method: 'POST',
    path: '/content/notes/notes',
    body: {
      title: 'Dinner plate',
      body: '',
      photos: [],
      sizes: [],
      parts: [{ id: 'new-1', options: [], price: '29.00', counted: true, stock: 0, sku: '' }],
      state: 'open',
      pinned: false,
      labels: [],
      notebook: 'kitchen',
      due: null,
      remind_at: null,
      fee: null,
      writer: '',
    },
  })
  expect(router.state.location.pathname).toMatch(/\/notes\/notes\/dinner-plate$/)
  expect(await screen.findByRole('heading', { name: 'Dinner plate' })).toHaveFocus()
})

test('a refusal stands at its field and its row, though others were removed or left alone', async () => {
  const { user, sent } = await openItem({ [`PATCH ${ITEM}`]: refusal() })
  await user.type(screen.getByLabelText('Title'), '!') // the server refuses it, not the panel
  await user.type(screen.getByLabelText('SKU, row 2'), 'X')
  for (const [row, price] of [
    [3, '27.00'],
    [4, 'about 30'],
  ]) {
    await user.click(screen.getByRole('button', { name: 'Add a part' }))
    await user.type(screen.getByLabelText(`Price, row ${row}`), String(price))
  }
  await user.click(screen.getByRole('button', { name: 'Remove row 1' }))
  await user.click(save())

  expect(await screen.findByText(T.refused)).toBeInTheDocument()
  // `parts.2` counts in what was sent: r2, new-1, new-2. The last is the third row now.
  const { parts } = sent()[0]!.body as typeof wire.refused.request.body
  expect(parts.set.map(({ id }) => id)).toEqual(['r2', 'new-1', 'new-2'])
  const price = screen.getByLabelText('Price, row 3')
  expect(price).toBeInvalid()
  expect(price).toHaveAccessibleDescription('Price: Write the price as a number, like 24.00.')
  expect(screen.getByLabelText('Price, row 2')).not.toBeInvalid()
  expect(screen.getByLabelText('Title')).toHaveAccessibleDescription('Give the note a title.')
  await waitFor(() => expect(screen.getByLabelText('Title')).toHaveFocus())

  // It moves with its row, and goes when the cell changes.
  await user.click(screen.getByRole('button', { name: 'Remove row 1' }))
  expect(screen.getByLabelText('Price, row 2')).toBeInvalid()
  await user.type(screen.getByLabelText('Price, row 2'), '0')
  expect(screen.queryByText(/Write the price as a number/)).not.toBeInTheDocument()
})

test('a refusal without a place stands above the form', async () => {
  const { user } = await openItem({ [`PATCH ${ITEM}`]: new PanelError(400, 'There is no room left.') })
  await user.type(screen.getByLabelText('Title'), '!')
  await user.click(save())
  expect(await screen.findByText('There is no room left.')).toBeInTheDocument()
  expect(screen.getByLabelText('Title')).toHaveValue('Morning mug!')
})

test('what is required and empty is said here, without asking the server', async () => {
  const { user, sent } = openPanel('/notes/notes/new')
  await user.click(await screen.findByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Give the note a title.')).toBeInTheDocument()
  expect(screen.getByText('Price: it can’t be empty.')).toBeInTheDocument()
  expect(sent()).toEqual([])
})

test('what was typed stays while another item is looked at, and is marked in the list', async () => {
  const { user, sent } = openPanel('/notes/notes', {
    'GET /content/notes/notes': listOf([{}, { id: 'tall-vase', title: 'Tall vase' }]),
    'GET /content/notes/notes/tall-vase': { ...item(), id: 'tall-vase', title: 'Tall vase' },
  })
  await user.click(await screen.findByRole('link', { name: /^Morning mug/ }))
  await user.type(await screen.findByLabelText('Title'), '!')
  await user.click(screen.getByRole('link', { name: '← Notes' }))
  const row = (await screen.findByRole('link', { name: /^Morning mug/ })).closest('tr')!
  expect(within(row).getByText('Not saved')).toBeInTheDocument()
  expect(screen.getAllByText('Not saved')).toHaveLength(1)

  await user.click(screen.getByRole('link', { name: /^Tall vase/ }))
  expect(await screen.findByDisplayValue('Tall vase')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
  await user.click(screen.getByRole('link', { name: '← Notes' }))
  await user.click(await screen.findByRole('link', { name: /^Morning mug/ }))
  expect(await screen.findByLabelText('Title')).toHaveValue('Morning mug!')
  await user.click(screen.getByRole('button', { name: 'Discard' }))
  expect(screen.getByLabelText('Title')).toHaveValue('Morning mug')
  expect(sent()).toEqual([])
})

test('a new item that isn’t saved is offered again', async () => {
  const { user } = openPanel('/notes/notes/new')
  await user.type(await screen.findByLabelText('Title'), 'Bowl')
  await user.click(screen.getByRole('link', { name: '← Notes' }))
  await user.click(await screen.findByRole('link', { name: 'Go on with the new note' }))
  expect(await screen.findByLabelText('Title')).toHaveValue('Bowl')
  await user.click(screen.getByRole('button', { name: 'Discard' }))
  expect(await screen.findByRole('link', { name: 'Add a note' })).toBeInTheDocument()
})

test('after saving, the panel follows the id in the answer', async () => {
  const saved = { item: { ...item(), id: 'evening-mug', title: 'Evening mug' }, notice: '' }
  const { user, router } = await openItem({
    [`PATCH ${ITEM}`]: saved,
    'GET /content/notes/notes/evening-mug': saved.item,
  })
  await user.type(screen.getByLabelText('Title'), '!')
  await user.click(save())
  await waitFor(() => expect(router.state.location.pathname).toMatch(/evening-mug$/))
})

test('an item that was deleted: opening it, and saving it', async () => {
  const gone = new PanelError(404, 'Not found.')
  const { user } = await openItem({ [`PATCH ${ITEM}`]: gone })
  await user.type(screen.getByLabelText('Title'), '!')
  await user.click(save())
  expect(await screen.findByText(T.goneItem('note'))).toBeInTheDocument()
  expect(screen.getByLabelText('Title')).toHaveValue('Morning mug!') // to copy it
})

test('opening an item that isn’t there', async () => {
  openPanel('/notes/notes/morning-mug', { [`GET ${ITEM}`]: new PanelError(404, 'Not found.') })
  expect(await screen.findByText(T.goneItem('note'))).toBeInTheDocument()
  expect(screen.getByRole('link', { name: '← Notes' })).toBeInTheDocument()
})

test('without a network, saving says so and keeps the text', async () => {
  const { user } = await openItem({ [`PATCH ${ITEM}`]: new TypeError('Failed to fetch') })
  await user.type(screen.getByLabelText('Title'), '!')
  await user.click(save())
  expect(await screen.findByText(T.unsure)).toBeInTheDocument()
  expect(save()).toBeEnabled()
})

test('an action fits the saved state, and what was typed stays after it', async () => {
  const { user, answers, sent } = await openItem()
  expect(screen.queryByRole('button', { name: 'Open again' })).not.toBeInTheDocument()
  await user.type(screen.getByLabelText('Title'), '!')
  answers[`GET ${ITEM}`] = { ...item(), state: 'done' }
  await user.click(screen.getByRole('button', { name: 'Mark as done' }))
  expect(await screen.findByRole('button', { name: 'Open again' })).toBeInTheDocument()
  expect(sent()[0]!.body).toEqual({ ids: ['morning-mug'] })
  expect(screen.getByLabelText('State')).toHaveValue('done')
  expect(screen.getByLabelText('Title')).toHaveValue('Morning mug!')
})

test('deleting an item asks, and leads to the list; one that was kept stays open', async () => {
  const { user, answers, router } = await openItem({
    'POST /content/notes/notes/delete': { count: 0, notice: 'It is pinned, so it was kept.' },
  })
  const remove = async () => {
    await user.click(screen.getByRole('button', { name: 'Delete' }))
    const dialog = await screen.findByRole('dialog', { name: /^Delete “Morning mug”\?/ })
    await user.click(within(dialog).getByRole('button', { name: 'Delete' }))
  }
  await remove()
  expect(await screen.findByText('It is pinned, so it was kept.')).toBeInTheDocument()
  expect(router.state.location.pathname).toMatch(/morning-mug$/)
  answers['POST /content/notes/notes/delete'] = { count: 1, notice: '' }
  await remove()
  await waitFor(() => expect(router.state.location.pathname).toMatch(/\/notes\/notes$/))
  expect(await screen.findByText('Deleted')).toBeInTheDocument()
})

test('a deleted item is not asked for again, until somebody opens it', async () => {
  const { user, answers, router, asked } = await openItem()
  answers['POST /content/notes/notes/delete'] = { count: 1, notice: '' }
  answers[`GET ${ITEM}`] = new PanelError(404, 'Not found.')
  const before = asked(ITEM).length
  await user.click(screen.getByRole('button', { name: 'Delete' }))
  await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }))
  await waitFor(() => expect(router.state.location.pathname).toMatch(/\/notes\/notes$/))
  await screen.findByRole('link', { name: /^Morning mug/ })
  expect(asked(ITEM)).toHaveLength(before)
  await act(() => router.navigate(-1))
  expect(await screen.findByText(T.goneItem('note'))).toBeInTheDocument()
})

test('a member who may not edit reads the same form', async () => {
  const answer = describedAs((type) => {
    type.can.edit = false
  })
  openPanel('/notes/notes/morning-mug', { 'GET /content': answer })
  await screen.findByRole('heading', { level: 1 })
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  expect(screen.getByRole('group', { name: 'Fee' })).toHaveTextContent('€3.50')
  expect(screen.getByRole('group', { name: 'Remind me' })).toHaveTextContent('23 Dec 2026, 08:00')
  expect(screen.getByRole('group', { name: 'Keep it at the top' })).toHaveTextContent('No')
  expect(screen.getByRole('link', { name: 'Where it\'s from' })).toBeInTheDocument()
  await waitFor(() =>
    expect(screen.getByRole('group', { name: 'Notebook' })).toHaveTextContent('Kitchen'),
  )
  const rows = within(screen.getByRole('group', { name: 'Parts and prices' })).getAllByRole('row')
  expect(rows[1]).toHaveTextContent('ClaySmall€24.00Yes7MUG-CL')
})

test('related items without their list are shown by their ids', async () => {
  openPanel('/notes/notes/morning-mug', { 'GET /content/notes/labels': new TypeError('offline') })
  expect(await screen.findByRole('button', { name: 'Remove cups' })).toBeInTheDocument()
})

test('what can’t be filled in and is empty is left out, rows and photos too', async () => {
  const empty = { ...item(), body: '', photos: [], parts: [], due: null, fee: null, source: null }
  const answer = describedAs((type) => {
    type.can.edit = false
  })
  openPanel('/notes/notes/morning-mug', { 'GET /content': answer, [`GET ${ITEM}`]: empty })
  expect(await screen.findByRole('group', { name: 'Priority' })).toBeInTheDocument()
  expect(screen.getByRole('group', { name: 'Keep it at the top' })).toHaveTextContent('No')
  for (const name of ['Text', 'Photos', 'Parts and prices', 'Due', 'Fee', 'Where it\'s from']) {
    expect(screen.queryByText(name)).not.toBeInTheDocument()
  }
  // How to fill it in is no help here.
  expect(screen.queryByText('Colour or size, for example.', { exact: false })).not.toBeInTheDocument()
})

test('an empty field that can be filled in stays', async () => {
  await openItem({ [`GET ${ITEM}`]: { ...item(), body: '', photos: [], due: null } })
  expect(screen.getByLabelText('Text')).toHaveValue('')
  expect(screen.getByLabelText('Add photos')).toBeInTheDocument()
  expect(screen.getByLabelText('Due')).toHaveValue('')
})

test('a title that only the server writes isn’t said twice, unless it can be copied', async () => {
  const titled = (copy: boolean) =>
    describedAs((type) => {
      Object.assign(type.fields[0]!, { read_only: true, required: false, copy })
    })
  const { answers, router } = openPanel('/notes/notes/morning-mug', { 'GET /content': titled(false) })
  await screen.findByRole('heading', { name: 'Morning mug' })
  expect(screen.queryByRole('group', { name: 'Title' })).not.toBeInTheDocument()
  answers['GET /content'] = titled(true)
  window.dispatchEvent(new Event('visibilitychange')) // back in the tab: it is asked again
  expect(await screen.findByRole('group', { name: 'Title' })).toBeInTheDocument()
  expect(router.state.location.pathname).toMatch(/morning-mug$/)
})

describe('a related field with nothing to choose from', () => {
  const none = { items: [], total: 0, page: 1, per_page: 200 }

  test('says so in the type’s words, and leads to adding one', async () => {
    const { user, router } = openPanel('/notes/notes/new', { 'GET /content/notes/labels': none })
    const labels = await screen.findByRole('group', { name: 'Labels' })
    await waitFor(() => expect(labels).toHaveTextContent('No labels yet. Add a label'))
    expect(screen.getAllByText('No labels yet.', { exact: false })).toHaveLength(2) // Notebook too
    await user.click(within(labels).getByRole('link', { name: 'Add a label' }))
    expect(router.state.location.pathname).toMatch(/\/notes\/labels\/new$/)
  })

  test('without a link for who may not add one', async () => {
    const answer = describedAs((_, all) => {
      all.modules[0]!.types[1]!.can.add = false
    })
    openPanel('/notes/notes/new', { 'GET /content': answer, 'GET /content/notes/labels': none })
    expect(await screen.findAllByText('No labels yet.')).toHaveLength(2)
    expect(screen.queryByRole('link', { name: 'Add a label' })).not.toBeInTheDocument()
  })
})

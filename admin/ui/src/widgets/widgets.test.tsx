import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { PanelError } from '../host.ts'
import { T } from '../texts.ts'
import { describedAs, item, openItem, save } from '../test/host.tsx'

const ITEM = 'PATCH /content/notes/notes/morning-mug'
const photo = (name: string) => new File(['x'], name, { type: 'image/jpeg' })

/** Opens the item, does `change`, saves, and answers the body. */
async function sentAfter(
  change: (panel: Awaited<ReturnType<typeof openItem>>) => Promise<void>,
  answers?: Parameters<typeof openItem>[0],
) {
  const panel = await openItem(answers)
  await change(panel)
  await panel.user.click(save())
  await waitFor(() => expect(panel.sent()).toHaveLength(1))
  return panel.sent()[0]!.body
}

test('long, bool, number, price, date and time', async () => {
  const body = await sentAfter(async ({ user }) => {
    await user.type(screen.getByLabelText('Text'), ' More.')
    await user.click(screen.getByLabelText('Keep it at the top'))
    await user.clear(screen.getByLabelText('Fee'))
    await user.type(screen.getByLabelText('Fee'), '4,5')
    fireEvent.change(screen.getByLabelText('Due'), { target: { value: '2027-01-02' } })
    fireEvent.change(screen.getByLabelText('Remind me'), { target: { value: '2027-01-04T08:00' } })
  })
  expect(body).toEqual({
    body: `${item().body} More.`,
    pinned: true,
    fee: '4,5',
    due: '2027-01-02',
    remind_at: '2027-01-04T08:00:00.000Z',
  })
})

// A value that is no choice now (a visitor's language their browser gave) is shown as it is,
// and the item saves again without it.
test('a stored value that is no choice is offered for that item, and kept', async () => {
  const body = await sentAfter(
    async ({ user }) => {
      const state = screen.getByLabelText('State')
      expect(state).toHaveValue('later')
      expect(within(state).getAllByRole('option').map((each) => each.textContent)).toEqual([
        'later',
        'Open',
        'Done',
      ])
      await user.type(screen.getByLabelText('Text'), ' More.')
    },
    { 'GET /content/notes/notes/morning-mug': { ...item(), state: 'later' } },
  )
  expect(body).toEqual({ body: `${item().body} More.` })
})

test('what is only read or fixed is a value, with no input', async () => {
  await openItem()
  expect(screen.getByRole('group', { name: 'Priority' })).toHaveTextContent('2')
  expect(screen.getByRole('group', { name: 'Notebook' })).toHaveTextContent('Kitchen')
})

test('related items: chips, and a list of the others', async () => {
  const body = await sentAfter(async ({ user }) => {
    const add = screen.getByLabelText('Add to Labels')
    expect(within(add).getAllByRole('option').map((each) => each.textContent)).toEqual([
      'Add…',
      'Kitchen',
    ])
    await user.selectOptions(add, 'Kitchen')
    expect(screen.queryByLabelText('Add to Labels')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Remove Cups' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Remove Gifts' })).toHaveFocus())
  })
  expect(body).toEqual({ labels: ['gifts', 'kitchen'] })
})

test('related items by keyboard: the arrows only choose, Enter adds', async () => {
  const { user } = await openItem()
  const add = screen.getByLabelText('Add to Labels')
  add.focus()
  await user.keyboard('{ArrowDown}')
  fireEvent.change(add, { target: { value: 'kitchen' } })
  expect(screen.queryByRole('button', { name: 'Remove Kitchen' })).not.toBeInTheDocument()
  await user.keyboard('{Enter}')
  expect(screen.getByRole('button', { name: 'Remove Kitchen' })).toBeInTheDocument()
})

test('a tag is a column of the rows: added, renamed, removed', async () => {
  const { user, sent } = await openItem()
  const more = screen.getByLabelText('Add to What the parts differ in')
  await user.type(more, 'Lid{Enter}')
  expect(screen.getByText('At most 3. Remove one to add another.')).toBeInTheDocument()
  expect(screen.getByLabelText('Lid, row 1')).toHaveValue('')

  await user.click(screen.getByRole('button', { name: 'Rename Colour' }))
  const name = screen.getByLabelText('New name for Colour')
  await user.clear(name)
  await user.type(name, 'Glaze{Enter}')
  expect(screen.getByLabelText('Glaze, row 2')).toHaveValue('Sea blue')

  await user.click(screen.getByRole('button', { name: 'Remove Size' }))
  expect(screen.queryByLabelText('Size, row 1')).not.toBeInTheDocument()
  await user.click(save())
  await waitFor(() => expect(sent()).toHaveLength(1))
  expect(sent()[0]!.body).toEqual({
    sizes: ['Glaze', 'Lid'],
    parts: {
      set: [
        { id: 'r1', options: ['Clay', ''] },
        { id: 'r2', options: ['Sea blue', ''] },
      ],
      remove: [],
      columns: ['Glaze', 'Lid'],
    },
  })
})

test('a tag that is there isn’t added twice, and one that was typed counts without Enter', async () => {
  const body = await sentAfter(async ({ user }) => {
    const more = screen.getByLabelText('Add to What the parts differ in')
    await user.type(more, 'Size{Enter}')
    await user.type(more, 'Lid')
    await user.tab()
  })
  expect(body).toHaveProperty('sizes', ['Colour', 'Size', 'Lid'])
})

test('rows: the focus goes to a new row, and to a neighbour of a removed one', async () => {
  const { user } = await openItem()
  await user.click(screen.getByRole('button', { name: 'Add a part' }))
  await waitFor(() => expect(screen.getByLabelText('Colour, row 3')).toHaveFocus())
  expect(screen.getByText('Row 3 added')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Remove row 3' }))
  await waitFor(() => expect(screen.getByLabelText('Colour, row 2')).toHaveFocus())
  await user.click(screen.getByRole('button', { name: 'Remove row 2' }))
  expect(screen.getByRole('button', { name: 'Remove row 1' })).toBeDisabled() // one is the least
})

test('rows: a full table says so', async () => {
  const answer = describedAs((type) => {
    type.fields.find((field) => field.key === 'parts')!.max_items = 2
  })
  await openItem({ 'GET /content': answer })
  expect(screen.getByText('At most 2 rows.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Add a part' })).not.toBeInTheDocument()
})

test('photos: moving and removing keep the focus and say what happened', async () => {
  const { user } = await openItem()
  expect(screen.getByRole('button', { name: 'Move photo 1 earlier' })).toBeDisabled()
  await user.click(screen.getByRole('button', { name: 'Move photo 1 later' }))
  expect(screen.getByLabelText('What photo 2 shows')).toHaveValue('Brown mug on a table')
  expect(screen.getByText('Now photo 2')).toBeInTheDocument()
  // It can't go further, so its other button has the focus.
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Move photo 2 earlier' })).toHaveFocus(),
  )
  await user.click(screen.getByRole('button', { name: 'Remove photo 2' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Remove photo 1' })).toHaveFocus())
})

test('a photo that is too big is refused by its name, and the others go on', async () => {
  const { user, sent } = await openItem({
    'UPLOAD /content/notes/notes/photos': ({ body }: { body: unknown }) =>
      (body as File).name === 'big.jpg' ? new PanelError(413) : { media: 'm/ok', url: '/media/ok.jpg' },
  })
  await user.upload(screen.getByLabelText('Add photos'), [photo('big.jpg'), photo('ok.jpg')])
  expect(await screen.findByText(`big.jpg: ${T.photoTooBig}`)).toBeInTheDocument()
  expect(screen.getAllByRole('group', { name: /^Photo \d/ })).toHaveLength(3)
  await user.click(save())
  await waitFor(() => expect(sent().at(-1)!.body).toHaveProperty('photos'))
  expect(sent().at(-1)!.body).toEqual({
    photos: {
      set: [{ media: 'm/ok', alt: '', for: null }],
      remove: [],
      order: ['m/clayMug000000001', 'm/blueMug000000002', 'm/ok'],
    },
  })
})

test('more photos than fit are left out, in words', async () => {
  const answer = describedAs((type) => {
    type.fields.find((field) => field.key === 'photos')!.max_items = 3
  })
  const { user } = await openItem({ 'GET /content': answer })
  await user.upload(screen.getByLabelText('Add photos'), [photo('a.jpg'), photo('b.jpg')])
  expect(await screen.findByText('At most 3 photos. 1 photo left out.')).toBeInTheDocument()
  expect(screen.queryByLabelText('Add photos')).not.toBeInTheDocument()
})

test('nothing is saved while a photo is on its way', async () => {
  let arrived: (photo: unknown) => void = () => {}
  const { user } = await openItem({
    'UPLOAD /content/notes/notes/photos': () => new Promise((resolve) => (arrived = resolve)),
  })
  await user.upload(screen.getByLabelText('Add photos'), photo('a.jpg'))
  expect(await screen.findByText(T.uploading)).toBeInTheDocument()
  expect(save()).toBeDisabled()
  arrived({ media: 'm/a', url: '/media/a.jpg' })
  await waitFor(() => expect(save()).toBeEnabled())
})

test('a text that is too long is said while typing', async () => {
  const { user } = await openItem()
  await user.click(screen.getByLabelText('Title'))
  await user.paste('x'.repeat(80))
  expect(screen.getByLabelText('Title')).toHaveAccessibleDescription(
    'At most 80 characters. It has 91 now.',
  )
})

test('a value is copied', async () => {
  const { user } = await openItem()
  await user.click(screen.getByRole('button', { name: 'Copy SKU, row 1' }))
  expect(await navigator.clipboard.readText()).toBe('MUG-CL')
  expect(await screen.findByText('Copied')).toBeInTheDocument()
})

test('an unknown answer to a save doesn’t lose anything', async () => {
  const { user } = await openItem({ [ITEM]: new PanelError(500, '') })
  await user.type(screen.getByLabelText('Title'), '!')
  await user.click(save())
  expect(await screen.findByText(T.unsure)).toBeInTheDocument()
})

test('what somebody filled in: each text under its name, as plain text', async () => {
  await openItem()
  const asked = screen.getByRole('group', { name: 'What was asked' })
  expect(within(asked).getAllByRole('term').map((each) => each.textContent)).toEqual(['Which size?', 'Until when?'])
  expect(within(asked).getAllByRole('definition')[0]).toHaveTextContent('The small one, if there is one.')
})

test('a file is only saved, under its own name', async () => {
  const saved: string[] = []
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: () => 'blob:x', revokeObjectURL: () => {} }))
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    saved.push(`${this.download} ${this.href}`)
  })
  const path = '/content/notes/notes/morning-mug/files/1'
  const { user, asked } = await openItem({ [`GET ${path}`]: new File(['x'], '_____.pdf') })
  const attached = screen.getByRole('group', { name: 'Attached' })
  expect(attached).toHaveTextContent('Скица.pdf2 KB')
  expect(within(attached).queryByRole('link')).not.toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Download Скица.pdf' }))
  await waitFor(() => expect(saved).toEqual(['Скица.pdf blob:x']))
  expect(asked(path)).toHaveLength(1)
  click.mockRestore()
  vi.unstubAllGlobals()
})

test('an email address begins an email, to nobody else', async () => {
  const { user } = await openItem()
  const write = () => screen.queryByRole('link', { name: T.write })
  expect(write()).toHaveAttribute('href', 'mailto:ana@example.com')
  const writer = screen.getByLabelText('Writer')
  await user.clear(writer)
  expect(write()).not.toBeInTheDocument()
  await user.type(writer, 'a?bcc=x@example.com')
  expect(write()).toHaveAttribute('href', 'mailto:a%3Fbcc%3Dx@example.com')
  await user.type(writer, ',b@example.com')
  expect(write()).not.toBeInTheDocument()
})

import { screen, waitFor, within } from '@testing-library/react'
import { expect, test } from 'vitest'
import { PanelError } from '../host.ts'
import { T } from '../texts.ts'
import { describedAs, LABELS, listOf, openPanel, wire } from '../test/host.tsx'

const LIST = 'GET /content/notes/notes'
const lastSearch = (panel: ReturnType<typeof openPanel>) =>
  panel.asked('/content/notes/notes').at(-1)!.path.split('?')[1]

test('a row shows each column by its kind', async () => {
  openPanel('/notes/notes')
  const row = (await screen.findByRole('link', { name: /^Morning mug/ })).closest('tr')!
  await waitFor(() => expect(row).toHaveTextContent('Cups, Gifts'))
  const cells = within(row).getAllByRole('cell').map((cell) => cell.textContent)
  expect(cells.slice(1)).toEqual([
    '',
    'Morning mugA 300 ml mug, thrown by hand.',
    'Open',
    '€24.00',
    '10',
    'Cups, Gifts',
    '20 Dec 2026',
  ])
  expect(row.querySelector('img')).toHaveAttribute('src', '/media/clayMug000000001.jpg')
  expect(screen.getByText('Changes are on the website at once.')).toBeInTheDocument()
  expect(screen.getByText('1 in total')).toBeInTheDocument()
})

test('search and filters are in the address, asked for as the wire shows, and stay on the way back', async () => {
  const panel = openPanel('/notes/notes')
  const { user, router } = panel
  await user.type(await screen.findByRole('searchbox', { name: 'Search notes' }), 'm')
  await waitFor(() => expect(router.state.location.search).toBe('?q=m'))
  await user.selectOptions(screen.getByLabelText('Any state'), 'Open')
  await user.selectOptions(await screen.findByLabelText('Any label'), 'Gifts')
  await user.click(screen.getByLabelText('Low stock'))
  await waitFor(() =>
    expect(lastSearch(panel)).toBe('q=m&state=open&labels=gifts&low=true&page=1&per_page=50'),
  )
  expect(await screen.findByText('1 found')).toBeInTheDocument()

  await user.click(await screen.findByRole('link', { name: /^Morning mug/ }))
  await user.click(await screen.findByRole('link', { name: '← Notes' }))
  expect(router.state.location.search).toBe('?q=m&state=open&labels=gifts&low=true')
  expect(await screen.findByRole('searchbox')).toHaveValue('m')
})

test('nothing yet, and nothing found', async () => {
  const { user } = openPanel('/notes/notes', { [LIST]: listOf([]) })
  expect(await screen.findByText('No notes yet.')).toBeInTheDocument()
  expect(screen.queryByText('0 in total')).not.toBeInTheDocument()
  await user.type(screen.getByRole('searchbox'), 'x')
  expect(await screen.findByText(T.noMatch)).toBeInTheDocument()
})

test('pages, and back to the last one when it went away', async () => {
  const panel = openPanel('/notes/notes?page=3', {
    [LIST]: ({ path }: { path: string }) => {
      const page = Number(new URLSearchParams(path.split('?')[1]).get('page'))
      return { ...listOf(page > 2 ? [] : [{ id: `n${page}`, title: `Note ${page}` }]), page, total: 80 }
    },
  })
  expect(await screen.findByText('Page 2 of 2')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled()
  await panel.user.click(screen.getByRole('button', { name: 'Previous' }))
  expect(await screen.findByText('Note 1')).toBeInTheDocument()
  expect(panel.router.state.location.search).toBe('')
})

test('an action on the chosen ones says for how many it was done', async () => {
  const { user, sent } = openPanel('/notes/notes', {
    [LIST]: listOf([{}, { id: 'tall-vase', title: 'Tall vase' }]),
  })
  await user.click(await screen.findByLabelText(T.selectAll))
  expect(screen.getByText('2 selected')).toBeInTheDocument()
  expect(screen.getByLabelText('Select Tall vase')).toBeChecked()
  await user.click(screen.getByRole('button', { name: 'Mark as done' }))
  expect(await screen.findByText('Done for 1. 1 left as it was.')).toBeInTheDocument()
  expect(sent()).toEqual([
    { method: 'POST', path: wire.action.request.path, body: wire.action.request.body },
  ])
  expect(screen.queryByText('2 selected')).not.toBeInTheDocument()
})

test('deleting the chosen ones asks first, and says what was kept', async () => {
  const { user, sent } = openPanel('/notes/notes', {
    [LIST]: listOf([
      { id: 'ramen-bowl', title: 'Ramen bowl' },
      { id: 'tall-vase', title: 'Tall vase' },
    ]),
  })
  await user.click(await screen.findByLabelText('Select Ramen bowl'))
  await user.click(screen.getByLabelText('Select Tall vase'))
  await user.click(screen.getByRole('button', { name: 'Delete' }))
  const dialog = await screen.findByRole('dialog', { name: 'Delete 2 notes? This can’t be undone.' })
  await user.click(within(dialog).getByRole('button', { name: T.keep }))
  expect(sent()).toEqual([])
  await user.click(screen.getByRole('button', { name: 'Delete' }))
  await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }))
  expect(await screen.findByText(/Pinned notes were kept: 1\./)).toBeInTheDocument()
  expect(sent()[0]!.body).toEqual(wire.delete.request.body)
})

test('a refused action keeps the choice and says why, until it is closed', async () => {
  const { user } = openPanel('/notes/notes', {
    'POST /content/notes/notes/do/finish': new PanelError(400, 'This doesn’t apply.'),
  })
  await user.click(await screen.findByLabelText('Select Morning mug'))
  await user.click(screen.getByRole('button', { name: 'Mark as done' }))
  expect(await screen.findByText('This doesn’t apply.')).toBeInTheDocument()
  expect(screen.getByText('1 selected')).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: T.close }))
  expect(screen.queryByText('This doesn’t apply.')).not.toBeInTheDocument()
})

test('at most a hundred at once', async () => {
  const items = Array.from({ length: 101 }, (_, n) => ({ id: `n${n}`, title: `Note ${n}` }))
  const { user } = openPanel('/notes/notes', { [LIST]: listOf(items) })
  await user.click(await screen.findByLabelText(T.selectAll))
  expect(screen.getByText(T.tooMany(100))).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Delete' })).toBeDisabled()
})

test('what this member may not do isn’t offered', async () => {
  const answer = describedAs((type) => {
    type.can = { add: false, edit: false, delete: false, move: false }
    for (const action of type.actions) action.allowed = false
  })
  openPanel('/notes/notes', { 'GET /content': answer })
  await screen.findByRole('link', { name: /^Morning mug/ })
  expect(screen.queryByRole('checkbox', { name: /Select/ })).not.toBeInTheDocument()
  expect(screen.queryByRole('link', { name: 'Add a note' })).not.toBeInTheDocument()
})

test('moving keeps the focus on the button of the moved one', async () => {
  let order = LABELS
  const { user, sent } = openPanel('/notes/labels', {
    'GET /content/notes/labels': () => ({ items: order, total: 3, page: 1, per_page: 50 }),
    'POST /content/notes/labels/move': () => {
      order = [LABELS[1]!, LABELS[0]!, LABELS[2]!]
      return null
    },
  })
  expect(await screen.findByLabelText('Move Cups up')).toBeDisabled()
  expect(screen.getByLabelText('Move Kitchen down')).toBeDisabled()
  await user.click(screen.getByLabelText('Move Gifts up'))
  await waitFor(() => expect(screen.getByLabelText('Move Gifts up')).toBeDisabled())
  // It is the first now, so its other button has the focus.
  await waitFor(() => expect(screen.getByLabelText('Move Gifts down')).toHaveFocus())
  expect(sent()[0]!.body).toEqual({ id: 'gifts', direction: 'up' })
  expect(screen.getByText('Gifts moved up')).toBeInTheDocument()
})

test('the names of related items come from every page of their list', async () => {
  const many = Array.from({ length: 201 }, (_, n) => ({ ...LABELS[0]!, id: `l${n}`, name: `Label ${n}` }))
  const { asked } = openPanel('/notes/notes', {
    [LIST]: listOf([{ labels: ['l200', 'l0'] }]),
    'GET /content/notes/labels': ({ path }: { path: string }) => {
      const page = Number(new URLSearchParams(path.split('?')[1]).get('page'))
      return { items: many.slice((page - 1) * 200, page * 200), total: 201, page, per_page: 200 }
    },
  })
  expect(await screen.findByText('Label 200, Label 0')).toBeInTheDocument()
  expect(asked('/content/notes/labels')).toHaveLength(2)
})

// What opening an item does (`on_open`): the fixture's notes have "Open again" for the ones that
// are done.
import { act, screen, waitFor } from '@testing-library/react'
import { expect, test } from 'vitest'
import { PanelError } from '../host.ts'
import { describedAs, item, openPanel, save, wire } from '../test/host.tsx'

const PATH = '/content/notes/notes'
const ITEM = `${PATH}/morning-mug`
const OPENED = { method: 'POST', path: `${PATH}/do/reopen`, body: { ids: ['morning-mug'] } }

/** A server that keeps the note's state; `state` is how it is before it is opened. */
function openNote(state: string, answers: Parameters<typeof openPanel>[1] = {}, at = '/notes/notes/morning-mug') {
  const note = { ...item(), state }
  const set = (to: string) => () => {
    note.state = to
    return { count: 1, notice: '' }
  }
  const panel = openPanel(at, {
    [`GET ${ITEM}`]: () => ({ ...note }),
    [`POST ${PATH}/do/reopen`]: set('open'),
    [`POST ${PATH}/do/finish`]: set('done'),
    ...answers,
  })
  return { ...panel, note }
}

const opened = () => screen.findByRole('heading', { level: 1, name: 'Morning mug' })

test('opening an item runs its action once, quietly, and the menu’s number is asked for again', async () => {
  const { sent, asked } = openNote('done')
  await opened()
  await waitFor(() => expect(screen.getByLabelText('State')).toHaveValue('open'))
  expect(sent()).toEqual([OPENED])
  await waitFor(() => expect(asked('/content')).toHaveLength(2))
  expect(document.querySelector('.toast')).toBeNull()
})

test('what is undone while the item is open stays so, until it is opened again', async () => {
  const { user, sent, answers, router } = openNote('done')
  await opened()
  await user.click(await screen.findByRole('button', { name: 'Mark as done' }))
  await screen.findByRole('button', { name: 'Open again' })
  answers['GET /content/notes/notes/morning-mug'] = { ...item(), state: 'done', body: 'Read again.' }
  await user.type(screen.getByLabelText('Title'), '!')
  await user.click(save()) // its answer is done too, and it is read again
  await screen.findByText(/^Saved/)
  expect(sent().filter(({ path }) => path === OPENED.path)).toHaveLength(1)

  await user.click(screen.getByRole('link', { name: '← Notes' }))
  await screen.findByRole('heading', { level: 1, name: 'Notes' })
  await act(() => router.navigate('/sites/salon/content/notes/notes/morning-mug'))
  await waitFor(() => expect(sent().filter(({ path }) => path === OPENED.path)).toHaveLength(2))
})

test('it is decided by the item as it is now, not as it was remembered', async () => {
  const { user, sent, note, router } = openNote('open')
  await opened()
  await user.click(screen.getByRole('link', { name: '← Notes' }))
  await screen.findByRole('heading', { level: 1, name: 'Notes' })
  expect(sent()).toEqual([])
  note.state = 'done' // somebody else
  await new Promise((later) => setTimeout(later, 2100)) // longer than an answer counts as new
  await act(() => router.navigate('/sites/salon/content/notes/notes/morning-mug'))
  await waitFor(() => expect(sent()).toEqual([OPENED]))
})

test('it doesn’t run where it doesn’t fit', async () => {
  const { sent } = openNote('open')
  await opened()
  await screen.findByRole('button', { name: 'Mark as done' })
  expect(sent()).toEqual([])
})

test('a member who may not do it changes nothing by looking', async () => {
  const answer = describedAs((type) => {
    type.on_open = '' // as the server says it to them
    for (const action of type.actions) action.allowed = false
  })
  const { sent } = openNote('done', { 'GET /content': answer })
  await opened()
  await waitFor(() => expect(screen.getByLabelText('State')).toHaveValue('done'))
  expect(sent()).toEqual([])
})

test('a failure isn’t the reader’s: nothing is said, and it isn’t tried again', async () => {
  const { sent, user } = openNote('done', {
    [`POST ${PATH}/do/reopen`]: new PanelError(500, 'That didn’t work.'),
  })
  await opened()
  await waitFor(() => expect(sent()).toHaveLength(1))
  await user.type(screen.getByLabelText('Title'), '!')
  expect(screen.queryByText(/didn’t work/)).not.toBeInTheDocument()
  expect(screen.getAllByRole('alert').every((alert) => !alert.textContent)).toBe(true)
  expect(sent()).toHaveLength(1)
})

test('an item whose id a save changed was open already', async () => {
  const renamed = { item: { ...item(), id: 'large-mug', title: 'Large mug', state: 'done' }, notice: '' }
  const { user, sent } = openNote('open', { [`PATCH ${ITEM}`]: renamed })
  await opened()
  await user.type(screen.getByLabelText('Title'), '!')
  await user.click(save())
  await screen.findByRole('heading', { level: 1, name: 'Large mug' })
  await screen.findByRole('button', { name: 'Open again' })
  expect(sent().map(({ method }) => method)).toEqual(['PATCH'])
})

test('adding an item isn’t opening it', async () => {
  const added = { ...wire.add.answer.body, item: { ...wire.add.answer.body.item, state: 'done' } }
  const { user, sent } = openNote('open', { [`POST ${PATH}`]: added }, '/notes/notes/new')
  await user.type(await screen.findByLabelText('Title'), 'Dinner plate')
  await user.type(screen.getByLabelText('Price, row 1'), '29.00')
  await user.click(save())
  await screen.findByRole('heading', { name: 'Dinner plate' })
  await screen.findByRole('button', { name: 'Open again' })
  expect(sent()).toHaveLength(1)
})

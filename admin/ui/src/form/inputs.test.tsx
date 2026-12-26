// An action that asks for something first (`inputs`): the fixture's "Mark as done" with two
// fields, one of them with the key of a field of the item's form behind it.
import { screen, waitFor, within } from '@testing-library/react'
import { expect, test } from 'vitest'
import { PanelError } from '../host.ts'
import { describedAs, listOf, openItem, openPanel } from '../test/host.tsx'
import { T } from '../texts.ts'
import type { Field } from '../wire.ts'

const PATH = '/content/notes/notes/do/finish'
const field = (more: Partial<Field>): Field => ({
  key: '',
  kind: 'text',
  label: '',
  help: '',
  required: false,
  read_only: false,
  fixed: false,
  aside: false,
  copy: false,
  default: '',
  ...more,
})
const INPUTS = [
  field({ key: 'title', label: 'What was done', required: true, max_length: 20 }),
  field({ key: 'hours', kind: 'number', label: 'Hours', default: null }),
]
const asking = () =>
  describedAs((type) => {
    type.actions[0]!.inputs = INPUTS
  })

const dialog = () => screen.findByRole('dialog', { name: 'Mark as done' })

test('an action with inputs asks for them in a small form, and sends them', async () => {
  const { user, sent } = await openItem({ 'GET /content': asking() })
  await user.click(screen.getByRole('button', { name: 'Mark as done' }))
  const form = await dialog()
  const what = within(form).getByLabelText('What was done')
  expect(within(form).getByRole('button', { name: T.cancel })).toBeInTheDocument()
  await user.type(what, 'Glazed')
  await user.type(within(form).getByLabelText('Hours'), '3')
  await user.click(within(form).getByRole('button', { name: 'Mark as done' }))
  await waitFor(() => expect(sent()).toHaveLength(1))
  expect(sent()).toEqual([
    { method: 'POST', path: PATH, body: { ids: ['morning-mug'], inputs: { title: 'Glazed', hours: 3 } } },
  ])
  // The item's own field of the same key stays as it was.
  expect(screen.getByLabelText('Title')).toHaveValue('Morning mug')
})

test('what is required and empty is marked, and Cancel sends nothing', async () => {
  const { user, sent } = await openItem({ 'GET /content': asking() })
  await user.click(screen.getByRole('button', { name: 'Mark as done' }))
  const form = await dialog()
  await user.click(within(form).getByRole('button', { name: 'Mark as done' }))
  expect(within(form).getByText(T.cantBeEmpty('What was done'))).toBeInTheDocument()
  await user.type(within(form).getByLabelText('What was done'), 'x'.repeat(21))
  await user.keyboard('{Enter}')
  expect(within(form).getByText(T.tooLong(20, 21))).toBeInTheDocument()
  await user.click(within(form).getByRole('button', { name: T.cancel }))
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  expect(sent()).toEqual([])
})

test('a refusal of the inputs asks again, with what was typed and what is wrong', async () => {
  let tries = 0
  const { user, sent } = await openItem({
    'GET /content': asking(),
    [`POST ${PATH}`]: () =>
      ++tries === 1 ? new PanelError(400, 'Not saved.', { hours: 'Use at most 24.' }) : { count: 1, notice: '' },
  })
  await user.click(screen.getByRole('button', { name: 'Mark as done' }))
  let form = await dialog()
  await user.type(within(form).getByLabelText('What was done'), 'Glazed')
  await user.type(within(form).getByLabelText('Hours'), '30')
  await user.click(within(form).getByRole('button', { name: 'Mark as done' }))
  form = await screen.findByRole('dialog', { name: 'Mark as done' })
  expect(await within(form).findByText('Use at most 24.')).toBeInTheDocument()
  expect(within(form).getByLabelText('What was done')).toHaveValue('Glazed')
  await user.clear(within(form).getByLabelText('Hours'))
  await user.type(within(form).getByLabelText('Hours'), '3')
  await user.click(within(form).getByRole('button', { name: 'Mark as done' }))
  await waitFor(() => expect(sent()).toHaveLength(2))
  expect(sent().map(({ body }) => body)).toEqual([
    { ids: ['morning-mug'], inputs: { title: 'Glazed', hours: 30 } },
    { ids: ['morning-mug'], inputs: { title: 'Glazed', hours: 3 } },
  ])
})

test('for the chosen ones, the same inputs go with all of them', async () => {
  const { user, sent } = openPanel('/notes/notes', {
    'GET /content': asking(),
    'GET /content/notes/notes': listOf([{}, { id: 'tall-vase', title: 'Tall vase' }]),
  })
  await user.click(await screen.findByLabelText(T.selectAll))
  await user.click(screen.getByRole('button', { name: 'Mark as done' }))
  const form = await screen.findByRole('dialog', { name: T.bulkAsk('Mark as done', 2) })
  await user.type(within(form).getByLabelText('What was done'), 'Glazed')
  await user.click(within(form).getByRole('button', { name: 'Mark as done' }))
  await screen.findByText(/^Done for/)
  expect(sent()[0]!.body).toEqual({
    ids: ['morning-mug', 'tall-vase'],
    inputs: { title: 'Glazed', hours: null },
  })
})

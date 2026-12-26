// The chosen rows, and what is done with them, when lists and items change meanwhile.
import { act, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, test } from 'vitest'
import { PanelError } from '../host.ts'
import { describedAs, item, LABELS, listOf, openPanel } from '../test/host.tsx'
import { T } from '../texts.ts'

const LIST = 'GET /content/notes/notes'
const TWO = [{}, { id: 'tall-vase', title: 'Tall vase' }]
const isGone = new PanelError(404, 'Not found.')
type Asked = { path: string }

test('while a filter’s list is on its way, the old one can’t be chosen from', async () => {
  let give: (answer: unknown) => void = () => {}
  const { user, sent } = openPanel('/notes/notes', {
    [LIST]: ({ path }: Asked) =>
      path.includes('state=done') ? new Promise((resolve) => (give = resolve)) : listOf(TWO),
  })
  await user.click(await screen.findByLabelText('Select Morning mug'))
  await user.selectOptions(screen.getByLabelText('Any state'), 'Done')
  const all = screen.getByLabelText('Select all on this page')
  await waitFor(() => expect(all).toBeDisabled())
  expect(screen.getByLabelText('Select Tall vase')).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Delete' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Mark as done' })).toBeDisabled()
  await act(async () => give(listOf([{ id: 'bowl', title: 'Bowl' }])))
  // The one chosen before isn't here: that is said, in the question too.
  await user.click(await screen.findByLabelText('Select Bowl'))
  expect(screen.getByText('1 of them isn’t on this page.', { exact: false })).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Delete' }))
  const dialog = await screen.findByRole('dialog', { name: /^Delete 2 notes/ })
  expect(dialog).toHaveTextContent('1 of them isn’t on this page.')
  expect(sent()).toEqual([])
})

test('nothing moves in a list that is the one before', async () => {
  const answer = describedAs((_, all) => {
    all.modules[0]!.types[1]!.search = true
  })
  const { user, router } = openPanel('/notes/labels', {
    'GET /content': answer,
    'GET /content/notes/labels': ({ path }: Asked) =>
      path.includes('page=2')
        ? new Promise(() => {})
        : { items: LABELS, total: 60, page: 1, per_page: 50 },
  })
  expect(await screen.findByLabelText('Move Gifts up')).toBeEnabled()
  await user.click(screen.getByRole('button', { name: 'Next' }))
  await waitFor(() => expect(router.state.location.search).toBe('?page=2'))
  expect(screen.getByLabelText('Move Gifts up')).toBeDisabled()
})

describe('an answer that was lost', () => {
  const lost = new TypeError('Failed to fetch')

  test('“Try again” sends the same action again, and ends it', async () => {
    const { user, sent, answers, keyOf } = openPanel('/notes/notes', {
      'POST /content/notes/notes/do/finish': lost,
    })
    await user.click(await screen.findByLabelText('Select Morning mug'))
    await user.click(screen.getByRole('button', { name: 'Mark as done' }))
    expect(await screen.findByText(T.maybeDone)).toBeInTheDocument()
    expect(screen.getByText('1 selected')).toBeInTheDocument()
    answers['POST /content/notes/notes/do/finish'] = { count: 1, notice: '' }
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('Done for 1.')).toBeInTheDocument()
    expect(screen.queryByText('1 selected')).not.toBeInTheDocument()
    const [first, second] = sent()
    expect(second).toEqual(first)
    expect(keyOf(first!)).toMatch(/^[A-Za-z0-9_-]{32}$/)
    expect(keyOf(second!)).toBe(keyOf(first!))
  })

  test('pressing the button again is the same as trying again; the next time is another', async () => {
    const { user, sent, answers, keyOf } = openPanel('/notes/labels', {
      'POST /content/notes/labels/move': lost,
    })
    const up = async () => user.click(await screen.findByRole('button', { name: 'Move Gifts up' }))
    await up()
    expect(await screen.findByText(T.maybeDone)).toBeInTheDocument()
    answers['POST /content/notes/labels/move'] = null
    await up()
    expect(await screen.findByText('Gifts moved up')).toBeInTheDocument()
    await waitFor(async () => {
      await up()
      expect(sent()).toHaveLength(3)
    })
    const [first, second, third] = sent().map(keyOf)
    expect(second).toBe(first)
    expect(third).not.toBe(first)
  })

  test('it is forgotten once something else was done to the same item', async () => {
    let state = 'open'
    const { user, sent, answers, keyOf } = openPanel('/notes/notes/morning-mug', {
      'GET /content/notes/notes/morning-mug': () => ({ ...item(), state }),
      'POST /content/notes/notes/do/finish': () => {
        state = 'done' // it arrived all the same
        throw lost
      },
      'POST /content/notes/notes/do/reopen': () => {
        state = 'open'
        return { count: 1, notice: '' }
      },
    })
    await user.click(await screen.findByRole('button', { name: 'Mark as done' }))
    await user.click(await screen.findByRole('button', { name: 'Open again' }))
    // The first answer, given again, would say it is done, and it is open.
    answers['POST /content/notes/notes/do/finish'] = { count: 1, notice: '' }
    await user.click(await screen.findByRole('button', { name: 'Mark as done' }))
    await waitFor(() => expect(sent()).toHaveLength(3))
    const [first, , again] = sent().map(keyOf)
    expect(again).not.toBe(first)
  })

  test('it stays when something was done to another item; a move forgets those of its list', async () => {
    const { user, sent, answers, keyOf } = openPanel('/notes/labels', {
      'POST /content/notes/labels/move': lost,
      'POST /content/notes/labels/delete': lost,
    })
    const move = async (what: string) => user.click(await screen.findByRole('button', { name: what }))
    const remove = async (name: string) => {
      await user.click(await screen.findByLabelText(`Select ${name}`))
      await user.click(screen.getByRole('button', { name: 'Delete' }))
      await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }))
    }
    const keys = () => sent().map(keyOf)
    await move('Move Gifts up')
    await waitFor(() => expect(sent()).toHaveLength(1))
    await remove('Cups')
    await waitFor(() => expect(sent()).toHaveLength(2))
    answers['POST /content/notes/labels/move'] = null
    await move('Move Kitchen up')
    await waitFor(() => expect(sent()).toHaveLength(3))
    await move('Move Gifts up') // the order is another one now
    await waitFor(() => expect(sent()).toHaveLength(4))
    expect(keys()[3]).not.toBe(keys()[0])
    answers['POST /content/notes/labels/delete'] = { count: 1, notice: '' }
    await user.click(screen.getByRole('button', { name: 'Delete' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(sent()).toHaveLength(5))
    expect(keys()[4]).toBe(keys()[1]) // no move says anything about the deletion
  })

  test('a deletion that is done at the second try leads to the list', async () => {
    const { user, answers, router } = openPanel('/notes/notes/morning-mug', {
      'POST /content/notes/notes/delete': lost,
    })
    await user.click(await screen.findByRole('button', { name: 'Delete' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }))
    answers['POST /content/notes/notes/delete'] = { count: 1, notice: '' }
    await user.click(await screen.findByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(router.state.location.pathname).toMatch(/\/notes\/notes$/))
  })
})

test('a refused deletion keeps what was typed', async () => {
  const { user, answers } = openPanel('/notes/notes/morning-mug')
  await user.type(await screen.findByLabelText('Title'), '!')
  await user.click(screen.getByRole('button', { name: 'Delete' }))
  // The module is switched off while the question is open.
  answers['GET /content'] = { modules: [] }
  answers['GET /content/notes/notes/morning-mug'] = isGone
  answers['POST /content/notes/notes/delete'] = isGone
  await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }))
  expect(await screen.findByText(/can’t be saved now/)).toBeInTheDocument()
  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Morning mug!')
})

test('a deleted item isn’t chosen any more', async () => {
  const { user } = openPanel('/notes/notes', {
    [LIST]: listOf(TWO),
    'POST /content/notes/notes/delete': { count: 1, notice: '' },
  })
  await user.click(await screen.findByLabelText('Select all on this page'))
  await user.click(screen.getByRole('link', { name: /^Morning mug/ }))
  await user.click(await screen.findByRole('button', { name: 'Delete' }))
  await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }))
  expect(await screen.findByText('1 selected')).toBeInTheDocument()
})

test('after a delete that kept some, only what was typed for those stays', async () => {
  const vase = { ...item(), id: 'tall-vase', title: 'Tall vase' }
  const { user, answers } = openPanel('/notes/notes', {
    [LIST]: listOf(TWO),
    'GET /content/notes/notes/tall-vase': vase,
  })
  for (const name of [/^Morning mug/, /^Tall vase/]) {
    await user.click(await screen.findByRole('link', { name }))
    await user.type(await screen.findByLabelText('Title'), '!')
    await user.click(screen.getByRole('link', { name: '← Notes' }))
  }
  expect(await screen.findAllByText('Not saved')).toHaveLength(2)
  answers['GET /content/notes/notes/morning-mug'] = isGone
  await user.click(screen.getByLabelText('Select all on this page'))
  await user.click(screen.getByRole('button', { name: 'Delete' }))
  await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }))
  expect(await screen.findByText(/Pinned notes were kept/)).toBeInTheDocument()
  const row = (name: RegExp) => screen.getByRole('link', { name }).closest('tr')!
  expect(within(row(/^Morning mug/)).queryByText('Not saved')).not.toBeInTheDocument()
  expect(within(row(/^Tall vase/)).getByText('Not saved')).toBeInTheDocument()
})

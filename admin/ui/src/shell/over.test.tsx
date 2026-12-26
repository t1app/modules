// The panel over another page (`host.close`), which keeps it while it is closed (`keptUnder`).
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'
import { T } from '../texts.ts'
import type { Description } from '../wire.ts'
import { BASE, describedAs, description, item, LABELS, openPanel, refusal, save, wire } from '../test/host.tsx'

const PLACE = '/notes/notes/morning-mug'
const PAGE = '/sites/salon/'

/** The panel over a page that keeps it; `close` goes to that page. */
function openOver(at: string, answers: Parameters<typeof openPanel>[1] = {}, known?: Description) {
  const onUnsaved = vi.fn<(isUnsaved: boolean) => void>()
  const panel = openPanel(at, answers, { keptUnder: '/sites/salon', onUnsaved }, known)
  const go = (to: string) => act(() => panel.router.navigate(to))
  return { ...panel, onUnsaved, go, reopen: () => go(BASE + at) }
}
const isOpen = () => document.querySelector('.tkp')!.hasAttribute('data-open')
const typed = async (panel: ReturnType<typeof openOver>) => {
  await screen.findByRole('heading', { level: 1, name: 'Morning mug' })
  await panel.user.type(screen.getByLabelText('Title'), '!')
}

test('its bar has the menu, the website and Close, and nothing of the page around it', async () => {
  const { user, router } = openOver('/notes/notes')
  await screen.findByRole('link', { name: /^Morning mug/ })
  const bar = within(screen.getByRole('banner'))
  expect(bar.getByRole('link', { name: T.openWebsite })).toBeInTheDocument()
  expect(bar.queryByText('take.one')).not.toBeInTheDocument()
  expect(bar.queryByRole('link', { name: T.backToApp })).not.toBeInTheDocument()
  expect(screen.queryByRole('main')).not.toBeInTheDocument() // the page has one
  await user.click(bar.getByRole('button', { name: 'Close' }))
  await waitFor(() => expect(isOpen()).toBe(false))
  expect(router.state.location.pathname).toBe(PAGE)
  expect(screen.queryByRole('navigation')).not.toBeInTheDocument()
})

test('with what the page knows already it starts at once, in one sheet, and asks again', async () => {
  let answer: (what: unknown) => void = () => {}
  const late = () => new Promise((done) => (answer = done))
  const { asked } = openOver('/notes/notes', { 'GET /content': late }, description())
  expect(screen.queryByText(T.loading, { selector: '[role="status"]' })).not.toBeInTheDocument()
  const sheet = document.querySelector('.sheet')!
  expect(sheet).not.toHaveClass('still') // it comes with its movement, once
  await screen.findByRole('link', { name: /^Morning mug/ })
  expect(asked('/content')).toHaveLength(1)
  await act(async () => answer(description()))
  expect(document.querySelector('.sheet')).toBe(sheet)
})

test('without it, the sheet that takes the place of "Loading…" comes without a movement', async () => {
  openOver('/notes/notes')
  expect(document.querySelector('.sheet')).not.toHaveClass('still')
  await screen.findByRole('link', { name: /^Morning mug/ })
  expect(document.querySelector('.sheet')).toHaveClass('still')
})

test('closing asks nothing and keeps what was typed; leaving the page asks', async () => {
  const panel = openOver(PLACE)
  await typed(panel)
  expect(panel.onUnsaved).toHaveBeenLastCalledWith(true)
  await panel.user.click(screen.getByRole('button', { name: 'Close' }))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(isOpen()).toBe(false)

  // The question is there although the panel is closed.
  await panel.go('/elsewhere')
  await panel.user.click(await screen.findByRole('button', { name: T.keep }))
  expect(panel.router.state.location.pathname).toBe(PAGE)

  await panel.reopen()
  expect(isOpen()).toBe(true)
  expect(screen.getByLabelText('Title')).toHaveValue('Morning mug!')
  await panel.user.click(screen.getByRole('button', { name: 'Discard' }))
  expect(panel.onUnsaved).toHaveBeenLastCalledWith(false)
})

test('Escape closes the panel, but first what is open in it', async () => {
  const panel = openOver(PLACE)
  await screen.findByRole('heading', { level: 1, name: 'Morning mug' })
  await panel.user.click(screen.getByRole('button', { name: T.menu }))
  await panel.user.keyboard('{Escape}')
  expect(screen.getByRole('button', { name: T.menu })).toHaveAttribute('aria-expanded', 'false')
  expect(isOpen()).toBe(true)

  await panel.user.click(screen.getByRole('button', { name: 'Rename Colour' }))
  await panel.user.keyboard('{Escape}')
  expect(isOpen()).toBe(true)

  await panel.user.click(screen.getByRole('button', { name: 'Delete' }))
  await screen.findByRole('dialog')
  await panel.user.keyboard('{Escape}')
  expect(isOpen()).toBe(true)
  await panel.user.click(screen.getByRole('button', { name: T.keep }))

  fireEvent.keyDown(screen.getByLabelText('State'), { key: 'Escape' }) // its list may be open
  expect(isOpen()).toBe(true)
  const chat = document.body.appendChild(document.createElement('textarea'))
  fireEvent.keyDown(chat, { key: 'Escape' })
  chat.remove()
  expect(isOpen()).toBe(true)

  await panel.user.click(screen.getByLabelText('Title'))
  await panel.user.keyboard('{Escape}')
  expect(isOpen()).toBe(false)
})

test('a save that ends after closing is said, and doesn’t open the panel', async () => {
  let arrive: (answer: unknown) => void = () => {}
  const panel = openOver(PLACE, {
    [`PATCH /content${PLACE}`]: () => new Promise((resolve) => (arrive = resolve)),
  })
  await typed(panel)
  await panel.user.click(save())
  await panel.user.click(screen.getByRole('button', { name: 'Close' }))
  await act(async () => arrive({ item: { ...item(), id: 'large-mug' }, notice: '' }))
  expect(await screen.findByText('Saved')).toBeInTheDocument()
  expect(panel.router.state.location.pathname).toBe(PAGE)
})

test('a description that comes after closing doesn’t open the panel', async () => {
  let arrive: (answer: unknown) => void = () => {}
  const panel = openOver('', { 'GET /content': () => new Promise((resolve) => (arrive = resolve)) })
  await panel.user.click(await screen.findByRole('button', { name: 'Close' })) // while it loads
  await act(async () => arrive(wire.description.answer.body))
  expect(panel.router.state.location.pathname).toBe(PAGE)
  await panel.reopen()
  await waitFor(() => expect(panel.router.state.location.pathname).toBe(`${BASE}/notes/notes`))
})

test('it asks again when it is opened again, and once something may have changed', async () => {
  const panel = openOver('/notes/notes')
  const lists = () => panel.asked('/content/notes/notes').length
  await screen.findByRole('link', { name: /^Morning mug/ })
  expect(lists()).toBe(1)
  panel.setAsOf(1)
  await waitFor(() => expect(lists()).toBe(2))
  await panel.user.click(screen.getByRole('button', { name: 'Close' }))
  panel.setAsOf(2)
  await act(() => new Promise((later) => setTimeout(later, 20)))
  expect(lists()).toBe(2) // nobody sees it
  await panel.reopen()
  await waitFor(() => expect(lists()).toBe(3))
})

test('a search that rests after closing stays in the panel', async () => {
  const panel = openOver('/notes/notes', { 'GET /content': describedAs(() => {}) })
  await panel.user.type(await screen.findByRole('searchbox'), 'mug')
  await panel.go(PAGE)
  await act(() => new Promise((later) => setTimeout(later, 300)))
  expect(panel.router.state.location).toMatchObject({ pathname: PAGE, search: '' })
})

describe('an answer that comes later', () => {
  let arrive: (answer: unknown) => void = () => {}
  const later = () => new Promise((resolve) => (arrive = resolve))
  let chat: HTMLTextAreaElement
  beforeEach(() => {
    chat = document.body.appendChild(document.createElement('textarea'))
  })
  afterEach(() => chat.remove())

  test.each([
    ['saved', { item: item(), notice: '' }],
    ['refused', refusal()],
  ])('%s: the focus stays in the chat', async (_what, answer) => {
    const panel = openOver(PLACE, { [`PATCH /content${PLACE}`]: async () => {
      const given = await later()
      if (given instanceof Error) throw given
      return given
    } })
    await typed(panel)
    await panel.user.click(save())
    chat.focus()
    await act(async () => arrive(answer))
    await screen.findByText(answer instanceof Error ? T.refused : 'Saved')
    expect(chat).toHaveFocus()
  })

  test('moved: the focus stays in the chat', async () => {
    const panel = openOver('/notes/labels', { 'POST /content/notes/labels/move': later })
    await panel.user.click(await screen.findByRole('button', { name: 'Move Gifts up' }))
    chat.focus()
    const items = [...LABELS].reverse()
    panel.answers['GET /content/notes/labels'] = { items, total: 3, page: 1, per_page: 200 }
    await act(async () => arrive(null))
    await screen.findByText('Gifts moved up')
    await act(() => new Promise((rest) => setTimeout(rest, 20)))
    expect(chat).toHaveFocus()
  })

  test('a new item and a deletion lead nowhere once the panel is gone', async () => {
    const panel = openOver('/notes/notes/new', { 'POST /content/notes/notes': later })
    await panel.user.type(await screen.findByLabelText('Title'), 'Dinner plate')
    await panel.user.type(screen.getByLabelText('Price, row 1'), '29.00')
    await panel.user.click(save())
    await panel.go('/elsewhere')
    await panel.user.click(await screen.findByRole('button', { name: T.leaveYes }))
    await screen.findByText('Elsewhere')
    await act(async () => arrive(wire.add.answer.body))
    await act(() => new Promise((rest) => setTimeout(rest, 20)))
    expect(panel.router.state.location.pathname).toBe('/elsewhere')

    panel.answers['POST /content/notes/notes/delete'] = later
    await panel.reopen()
    await panel.go(BASE + PLACE)
    await panel.user.click(await screen.findByRole('button', { name: 'Delete' }))
    const question = within(await screen.findByRole('dialog'))
    await panel.user.click(question.getByRole('button', { name: 'Delete' }))
    await panel.go('/elsewhere')
    await act(async () => arrive({ count: 1, notice: '' }))
    await act(() => new Promise((rest) => setTimeout(rest, 20)))
    expect(panel.router.state.location.pathname).toBe('/elsewhere')
  })
})

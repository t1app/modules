import { act, screen, waitFor, within } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { PanelError } from '../host.ts'
import { T } from '../texts.ts'
import { describedAs, description, item, listOf, openItem, openPanel, save, wire } from '../test/host.tsx'

const menu = () => screen.findByRole('navigation', { name: 'Admin' })

test('opens on the first content type, with the menu and its numbers', async () => {
  const { router } = openPanel('')
  const nav = await menu()
  await screen.findByRole('heading', { name: 'Notes' })
  const entry = within(nav).getByRole('link', { name: 'Notes 2 waiting for you' })
  expect(entry).toHaveAttribute('aria-current', 'page')
  expect(within(nav).getAllByRole('link').map((link) => link.textContent.trim())).toEqual([
    'Notes',
    'Notes 2 waiting for you',
    'Labels',
  ])
  expect(router.state.location.pathname).toBe('/sites/salon/content/notes/notes')
})

test('a module whose one content type has its name is one entry', async () => {
  const answer = describedAs((type, all) => {
    all.modules[0]!.types = [type]
  })
  openPanel('', { 'GET /content': answer })
  expect(within(await menu()).getAllByRole('link')).toHaveLength(1)
})

test('the links out: the website and the app', async () => {
  openPanel('')
  await menu()
  expect(screen.getByRole('link', { name: 'Open website' })).toHaveAttribute(
    'href',
    '/app/sites/salon/open/',
  )
  expect(screen.getByRole('link', { name: 'Back to the app' })).toHaveAttribute(
    'href',
    '/app/sites/salon/',
  )
})

test('on the website itself nothing is of take.one', async () => {
  openPanel('', {}, undefined, undefined, { links: { website: '/about/', isBack: true } })
  await menu()
  const bar = within(document.querySelector('header')!)
  expect(document.querySelector('header')).toHaveTextContent('AdminSalon')
  expect(bar.getAllByRole('link')).toEqual([bar.getByRole('link', { name: 'Back to website' })])
  expect(bar.queryByRole('button', { name: 'Close' })).toBeNull()
})

test('the page of a module: how many of each, and the download of everything', async () => {
  const { calls } = openPanel('/notes')
  expect(await screen.findByText('Short notes on your site')).toBeInTheDocument()
  expect(await screen.findByText('3')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Add a label' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Download everything' })).toBeInTheDocument()
  expect(calls.filter(({ path }) => path.endsWith('?page=1&per_page=1'))).toHaveLength(2)
})

test('an address that leads nowhere says so', async () => {
  openPanel('/gone/things')
  expect(await screen.findByText(T.gonePlace)).toBeInTheDocument()
  expect(screen.getByRole('link', { name: T.toStart })).toBeInTheDocument()
})

test('nothing is switched on', async () => {
  openPanel('', { 'GET /content': { modules: [] } })
  expect(await screen.findByText(T.nothing)).toBeInTheDocument()
})

test('without a network it says so, and tries again', async () => {
  const { answers, user } = openPanel('', { 'GET /content': new TypeError('Failed to fetch') })
  expect(await screen.findByText(T.offline)).toBeInTheDocument()
  answers['GET /content'] = description()
  await user.click(screen.getByRole('button', { name: T.tryAgain }))
  expect(await menu()).toBeInTheDocument()
})

test('the sign-in ended while the panel is open: it says so, and what was typed stays', async () => {
  const { answers, user, signedIn } = await openItem({
    'PATCH /content/notes/notes/morning-mug': new PanelError(401, 'Sign in first.'),
  })
  await user.type(screen.getByLabelText('Title'), '!')
  await user.click(save())
  expect(await screen.findByText(T.signedOutUnsaved)).toBeInTheDocument()
  expect(screen.queryByText(T.signedOut)).not.toBeInTheDocument() // once is enough
  expect(screen.getByLabelText('Title')).toHaveValue('Morning mug!')
  await user.click(screen.getByRole('button', { name: 'Sign in' }))
  expect(signedIn).toHaveLength(1)
  // Signed in again, in another tab.
  answers['PATCH /content/notes/notes/morning-mug'] = wire.change.answer.body
  await user.click(save())
  await waitFor(() => expect(screen.queryByText(T.signedOutUnsaved)).not.toBeInTheDocument())
})

test('the module is switched off while the panel is open', async () => {
  const { answers, user } = openPanel('/notes/notes')
  await user.click(await screen.findByRole('link', { name: /^Morning mug/ }))
  await screen.findByRole('heading', { name: 'Morning mug' })
  answers['GET /content'] = { modules: [] }
  answers['GET /content/notes/labels'] = new PanelError(404, 'Not found.')
  await user.click(screen.getByRole('link', { name: 'Labels' }))
  expect(await screen.findByText(T.gonePlace)).toBeInTheDocument()
})

test('closing the tab warns only while something isn’t saved', async () => {
  const { user } = await openItem()
  const closing = () => {
    const event = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(event)
    return event.defaultPrevented
  }
  expect(closing()).toBe(false)
  await user.type(screen.getByLabelText('Title'), '!')
  expect(closing()).toBe(true)
  await user.click(screen.getByRole('button', { name: 'Discard' }))
  expect(closing()).toBe(false)
})

test('leaving the panel asks first while something isn’t saved', async () => {
  const { user, router } = await openItem()
  await user.type(screen.getByLabelText('Title'), '!')
  await act(() => router.navigate('/elsewhere'))
  await user.click(await screen.findByRole('button', { name: T.keep }))
  expect(screen.getByLabelText('Title')).toHaveValue('Morning mug!')
  await act(() => router.navigate('/elsewhere'))
  await user.click(await screen.findByRole('button', { name: T.leaveYes }))
  expect(await screen.findByText('Elsewhere')).toBeInTheDocument()
})

test('another place in the panel starts at its heading', async () => {
  const { user } = openPanel('/notes/notes', { 'GET /content/notes/notes/morning-mug': item() })
  await user.click(await screen.findByRole('link', { name: /^Morning mug/ }))
  await waitFor(() =>
    expect(screen.getByRole('heading', { name: 'Morning mug' })).toHaveFocus(),
  )
})

test('a small download is handed over; a big one is prepared first', async () => {
  const clicked: string[] = []
  const click = vi
    .spyOn(HTMLAnchorElement.prototype, 'click')
    .mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push(`${this.getAttribute('href')?.replace(/\d+$/, '')} ${this.download}`)
    })
  const { answers, user } = openPanel('/notes/notes', {
    'GET /content/notes/notes': listOf([]),
    'GET /content/notes/notes/export': new File(['a'], 'notes.csv'),
  })
  const download = await screen.findByRole('button', { name: 'Download' })
  await user.click(download)
  await waitFor(() => expect(clicked).toEqual(['blob: notes.csv']))
  answers['GET /content/notes/notes/export'] = wire.export.answer.body
  answers['GET /content/notes/export/7'] = wire.export_ready.answer.body
  await user.click(download)
  expect(await screen.findByText(T.preparing)).toBeInTheDocument()
  await waitFor(() => expect(clicked[1]).toContain('/app/api/sites/salon/content/notes/export/7/file'), {
    timeout: 3000,
  })
  click.mockRestore()
})

test('a prepared download whose address opens nothing by itself is asked for', async () => {
  const clicked: string[] = []
  const click = vi
    .spyOn(HTMLAnchorElement.prototype, 'click')
    .mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push(`${this.getAttribute('href')?.replace(/\d+$/, '')} ${this.download}`)
    })
  const { user } = openPanel(
    '/notes/notes',
    {
      'GET /content/notes/notes': listOf([]),
      'GET /content/notes/notes/export': wire.export.answer.body,
      'GET /content/notes/export/7': wire.export_ready.answer.body,
      'GET /content/notes/export/7/file': new File(['a'], 'all-notes.zip'),
    },
    undefined,
    undefined,
    { asksForFiles: true },
  )
  await user.click(await screen.findByRole('button', { name: 'Download' }))
  await waitFor(() => expect(clicked).toEqual(['blob: all-notes.zip']), { timeout: 3000 })
  click.mockRestore()
})

import { screen, waitFor } from '@testing-library/react'
import { expect, test } from 'vitest'
import { PanelError } from '../host.ts'
import { describedAs, item, openItem, openPanel, save } from '../test/host.tsx'

const file = () => new File(['x'], 'new.jpg', { type: 'image/jpeg' })
const CLAY = 'm/clayMug000000001'

/** The fixture's notes with one photo each, which has no text of its own and can't be missing. */
const answers = (more = {}) => ({
  'GET /content': describedAs((type) => {
    const photos = type.fields.find((field) => field.key === 'photos')!
    Object.assign(photos, { min_items: 1, max_items: 1, captions: false, for_rows: '' })
  }),
  'GET /content/notes/notes/morning-mug': {
    ...item(),
    photos: [{ media: CLAY, url: '/media/clay.jpg', alt: '', for: null }],
  },
  ...more,
})

test('the only photo is changed for another in one step', async () => {
  const { user, sent } = await openItem(answers())
  expect(screen.queryByRole('button', { name: 'Remove photo 1' })).not.toBeInTheDocument()
  expect(screen.queryByLabelText('What photo 1 shows')).not.toBeInTheDocument()
  await user.upload(screen.getByLabelText('Choose another photo'), file())
  await waitFor(() => expect(save()).toBeEnabled())
  expect(screen.getAllByRole('group', { name: /^Photo \d/ })).toHaveLength(1)
  await user.click(save())
  await waitFor(() => expect(sent().at(-1)!.method).toBe('PATCH'))
  const media = 'm/greenMug00000004'
  expect(sent().at(-1)!.body).toEqual({
    photos: { set: [{ media, alt: '', for: null }], remove: [CLAY], order: [media] },
  })
})

test('the photo stays when the other one can’t be used', async () => {
  const { user } = await openItem(
    answers({ 'UPLOAD /content/notes/notes/photos': new PanelError(400, 'No image.') }),
  )
  await user.upload(screen.getByLabelText('Choose another photo'), file())
  expect(await screen.findByText('new.jpg: No image.')).toBeInTheDocument()
  expect(screen.getAllByRole('group', { name: /^Photo \d/ })).toHaveLength(1)
  expect(screen.getByLabelText('Choose another photo')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
})

test('a double click on an action that asks first does it once', async () => {
  const { user, sent } = await openItem(
    answers({
      'GET /content': describedAs((type) => {
        type.actions.find((action) => action.key === 'finish')!.confirm = 'Finish it?'
      }),
      'GET /content/notes/notes/morning-mug': item(),
    }),
  )
  await user.dblClick(screen.getByRole('button', { name: 'Mark as done' }))
  expect(sent()).toEqual([])
  const yes = screen.getByRole('dialog', { name: 'Finish it?' }).querySelector('.btn.main')!
  await user.dblClick(yes)
  await waitFor(() => expect(sent()).toHaveLength(1))
  await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/^Done/))
  expect(sent()).toHaveLength(1)
})

test('a new item starts without the photo it needs', async () => {
  openPanel('/notes/notes/new', answers())
  expect(await screen.findByLabelText('Add a photo')).toBeInTheDocument()
})

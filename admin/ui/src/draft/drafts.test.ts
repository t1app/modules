import { expect, test } from 'vitest'
import { item, notesType } from '../test/host.tsx'
import type { Item, Row } from '../wire.ts'
import { Drafts, sentOf } from './drafts.ts'
import { marksFrom, stillWrong } from './marks.ts'

const type = notesType()
const stock = (to: string) => (now: unknown) =>
  (now as Row[]).map((row) => (row.id === 'r1' ? { ...row, stock: to } : row))

test('a draft that is as before is none', () => {
  const drafts = new Drafts()
  drafts.edit('a', type, item(), 'title', () => 'Cup')
  expect(drafts.anyChanged).toBe(true)
  drafts.edit('a', type, item(), 'title', () => 'Morning mug')
  expect(drafts.get().size).toBe(0)
})

test('nothing changes while it is being saved', () => {
  const drafts = new Drafts()
  drafts.edit('a', type, item(), 'title', () => 'Cup')
  drafts.note('a', type, item(), { saving: true })
  drafts.edit('a', type, item(), 'title', () => 'Bowl')
  expect(drafts.get().get('a')!.values.title).toBe('Cup')
})

test('a sale while the form is open: the untouched is shown fresh, the stock keeps its start', () => {
  const drafts = new Drafts()
  drafts.edit('a', type, item(), 'parts', stock('9'))
  const fresh = item() as Item & { parts: Row[] }
  fresh.parts[0]!.stock = 5
  fresh.state = 'done'
  drafts.rebase('a', fresh)
  const draft = drafts.get().get('a')!
  expect(draft.values.state).toBe('done')
  expect(sentOf(draft).body).toEqual({
    parts: { set: [{ id: 'r1', stock: { from: 7, to: 9 } }], remove: [], columns: ['Colour', 'Size'] },
  })
})

test('a refusal’s places are kept by row, and go when that place changes', () => {
  const places = {
    'parts.1.price': 'No price.',
    'parts.0': 'Twice.',
    'photos.0.alt': 'Too long.',
    title: 'Give it one.',
    elsewhere: 'Lost.',
  }
  const sent = { body: {}, listed: { parts: ['r2', 'r1'], photos: ['p'] } }
  const { marks, lost } = marksFrom(type, sent, places)
  expect(lost).toEqual(['Lost.'])
  expect(marks).toEqual({
    parts: { text: '', within: { r1: { price: 'No price.' }, r2: { '': 'Twice.' } } },
    photos: { text: '', within: { p: { alt: 'Too long.' } } },
    title: { text: 'Give it one.', within: {} },
  })
  const was = item()
  const now = { ...was, title: 'x', parts: stock('9')(was.parts) }
  expect(stillWrong(type, marks, was, now).parts).toEqual(marks.parts) // another cell of r1
  expect(stillWrong(type, marks, was, now)).not.toHaveProperty('title')
  const gone = { ...was, parts: [(was.parts as Row[])[1]] }
  expect(stillWrong(type, marks, was, gone).parts!.within).toEqual({ r2: { '': 'Twice.' } })
})

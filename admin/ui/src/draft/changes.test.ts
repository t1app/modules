import { describe, expect, test } from 'vitest'
import { item, notesType } from '../test/host.tsx'
import type { Item, Photo, Row } from '../wire.ts'
import { addition, changes } from './changes.ts'
import { newItem, newRow, withField } from './values.ts'

const type = notesType()
const rows = (values: Item) => values.parts as Row[]
const photos = (values: Item) => values.photos as Photo[]
const changed = (what: Partial<Item>) => {
  const was = item()
  return changes(type, was, { ...was, ...what }).body
}
const withRows = (change: (rows: Row[]) => Row[]) => changed({ parts: change(rows(item())) })

describe('what a change sends', () => {
  test('nothing when nothing changed, however it was typed', () => {
    expect(changed({})).toEqual({})
    expect(withRows((all) => all.map((row) => ({ ...row, stock: String(row.stock) })))).toEqual({})
    expect(changed({ remind_at: '2026-12-23T08:00:00.000Z' })).toEqual({})
    expect(changed({ labels: ['cups', 'gifts'] })).toEqual({})
  })
  test('an emptied value is null, a text is ""', () => {
    expect(changed({ due: null, fee: null, title: '' })).toEqual({ due: null, fee: null, title: '' })
  })
  test('never what is only read or fixed', () => {
    expect(changed({ priority: '3', notebook: 'cups' })).toEqual({})
  })
  test('a price as it was typed', () => {
    expect(changed({ fee: ' 4,5 ' })).toEqual({ fee: ' 4,5 ' })
  })
  test('of a row, its changed cells; a counted number from and to', () => {
    expect(withRows(([one, two]) => [{ ...one!, stock: '9' }, { ...two!, sku: 'X' }])).toEqual({
      parts: {
        set: [
          { id: 'r1', stock: { from: 7, to: 9 } },
          { id: 'r2', sku: 'X' },
        ],
        remove: [],
        columns: ['Colour', 'Size'],
      },
    })
  })
  test('what isn’t a whole number goes as it is, for the server to refuse', () => {
    expect(withRows(([one, two]) => [{ ...one!, stock: 'ten' }, two!])).toEqual({
      parts: { set: [{ id: 'r1', stock: { from: 7, to: 'ten' } }], remove: [], columns: ['Colour', 'Size'] },
    })
  })
  test('a removed row, and a new one that is whole', () => {
    const field = type.fields.find((each) => each.key === 'parts')!
    const all = rows(item())
    const added = { ...newRow(field, all, ['Colour', 'Size']), price: '5' }
    expect(changed({ parts: [all[1]!, added] })).toEqual({
      parts: {
        set: [{ id: 'new-1', options: ['', ''], price: '5', counted: true, stock: 0, sku: '' }],
        remove: ['r1'],
        columns: ['Colour', 'Size'],
      },
    })
  })
  test('names that changed bring the options of every row, under the names there are now', () => {
    const was = item()
    const now = withField(type, was, 'sizes', ['Glaze', 'Size'], [0, 1])
    const { parts } = changes(type, was, now).body as { parts: { set: Row[]; columns: string[] } }
    expect(parts.set).toEqual([
      { id: 'r1', options: ['Clay', 'Small'] },
      { id: 'r2', options: ['Sea blue', 'Small'] },
    ])
    expect(parts.columns).toEqual(['Glaze', 'Size'])
    // Also when nothing touched the rows themselves.
    expect(changed({ sizes: ['Size', 'Colour'] })).toMatchObject({
      parts: { set: [{ id: 'r1' }, { id: 'r2' }], columns: ['Size', 'Colour'] },
    })
  })
  test('photos: an order only when it is another', () => {
    const [clay, blue] = photos(item())
    const green = { media: 'g', url: '/g.jpg', alt: '', for: null }
    expect(changed({ photos: [{ ...clay!, alt: 'Clay' }, blue!] })).toEqual({
      photos: { set: [{ media: clay!.media, alt: 'Clay', for: null }], remove: [] },
    })
    expect(changed({ photos: [blue!] })).toEqual({ photos: { set: [], remove: [clay!.media] } })
    expect(changed({ photos: [blue!, clay!] })).toEqual({
      photos: { set: [], remove: [], order: [blue!.media, clay!.media] },
    })
    expect(changed({ photos: [clay!, blue!, green] })).toEqual({
      photos: {
        set: [{ media: 'g', alt: '', for: null }],
        remove: [],
        order: [clay!.media, blue!.media, 'g'],
      },
    })
  })
})

test('a new item starts with its defaults and its smallest number of rows', () => {
  const fresh = newItem(type)
  expect(fresh.currency).toBe('EUR')
  expect(rows(fresh)).toEqual([
    { id: 'new-1', options: [], price: null, counted: true, stock: 0, sku: '' },
  ])
  const { body } = addition(type, fresh)
  expect(body).not.toHaveProperty('priority') // only read
  expect(body).toHaveProperty('notebook', null) // fixed, but not yet
})

describe('what a field does to the others', () => {
  const options = (values: Item) => rows(values).map((row) => row.options)
  test('a renamed tag keeps its column, a removed one takes it away, a new one is empty', () => {
    const was = item()
    expect(options(withField(type, was, 'sizes', ['Glaze', 'Size'], [0, 1]))).toEqual([
      ['Clay', 'Small'],
      ['Sea blue', 'Small'],
    ])
    expect(options(withField(type, was, 'sizes', ['Size'], [1]))).toEqual([['Small'], ['Small']])
    expect(options(withField(type, was, 'sizes', ['Colour', 'Size', 'Lid'], [0, 1, -1]))[0]).toEqual([
      'Clay',
      'Small',
      '',
    ])
  })
  test('the photo of a removed row belongs to none', () => {
    const was = item()
    const next = withField(type, was, 'parts', [rows(was)[0]])
    expect(photos(next).map((photo) => photo.for)).toEqual([null, null])
  })
})

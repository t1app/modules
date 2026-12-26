import { expect, test } from 'vitest'
import { item, notesType } from '../test/host.tsx'
import type { Item, Photo, Row } from '../wire.ts'
import { carry } from './carry.ts'
import { changes } from './changes.ts'

type Note = Item & { parts: Row[]; photos: Photo[]; sizes: string[] }
const type = notesType()
const note = (change: (item: Note) => void = () => {}): Note => {
  const next = item() as Note
  change(next)
  return next
}
const added: Row = { id: 'r9', options: ['Red', 'Big'], price: '1.00', counted: true, stock: 1, sku: '' }
const photo = (media: string, row: string | null = null): Photo => ({
  media,
  url: `/${media}.jpg`,
  alt: '',
  for: row,
})
/** What would be sent after `typed` was carried over to `fresh`. */
function sentAfter(typed: Note, fresh: Note, how = {}) {
  const { base, values } = carry(type, note(), typed, fresh, how)
  return changes(type, base, values).body
}

test('nothing typed sends nothing, whatever changed elsewhere', () => {
  const fresh = note((now) => {
    now.parts = [now.parts[1]!, added]
    now.photos = [photo('import', 'r9'), ...now.photos.toReversed()]
    now.sizes = ['Size', 'Colour', 'Lid']
    now.title = 'Other'
  })
  expect(sentAfter(note(), fresh)).toEqual({})
})

test('a photo from an import stays, and so does its row', () => {
  const typed = note((now) => {
    now.photos[0]!.alt = 'Clay'
  })
  const fresh = note((now) => {
    now.parts.push(added)
    now.photos.push(photo('import', 'r9'))
  })
  expect(sentAfter(typed, fresh)).toEqual({
    photos: { set: [{ media: 'm/clayMug000000001', alt: 'Clay', for: null }], remove: [] },
  })
})

test('a tag renamed here keeps the cells of a row that came elsewhere', () => {
  const typed = note((now) => {
    now.sizes = ['Glaze', 'Size']
  })
  const fresh = note((now) => now.parts.push(added))
  const { values } = carry(type, note(), typed, fresh)
  expect((values.parts as Row[]).map((row) => row.options)).toEqual([
    ['Clay', 'Small'],
    ['Sea blue', 'Small'],
    ['Red', 'Big'],
  ])
  // Every row says its options under the new names, the one from elsewhere too.
  expect(sentAfter(typed, fresh)).toEqual({
    sizes: ['Glaze', 'Size'],
    parts: {
      set: [
        { id: 'r1', options: ['Clay', 'Small'] },
        { id: 'r2', options: ['Sea blue', 'Small'] },
        { id: 'r9', options: ['Red', 'Big'] },
      ],
      remove: [],
      columns: ['Glaze', 'Size'],
    },
  })
})

test('a row removed here stays removed; one removed elsewhere is gone', () => {
  const typed = note((now) => {
    now.parts = [{ ...now.parts[1]!, sku: 'X' }]
  })
  const fresh = note((now) => {
    now.parts = [now.parts[0]!]
    now.photos[1]!.for = null
  })
  expect(sentAfter(typed, fresh)).toEqual({
    parts: { set: [], remove: ['r1'], columns: ['Colour', 'Size'] },
  })
})

test('a tag renamed elsewhere takes the cell of a new row along', () => {
  const typed = note((now) => {
    now.parts.push({ ...added, id: 'new-1' })
  })
  const fresh = note((now) => {
    now.sizes = ['Size', 'Colour', 'Lid']
    for (const row of now.parts) row.options = [row.options![1]!, row.options![0]!, 'none']
  })
  const { values } = carry(type, note(), typed, fresh)
  expect((values.parts as Row[]).map((row) => row.options)).toEqual([
    ['Small', 'Clay', 'none'],
    ['Small', 'Sea blue', 'none'],
    ['Big', 'Red', ''],
  ])
})

test('keeping one’s columns loses no cell the server hasn’t', () => {
  const typed = note((now) => {
    now.parts[0]!.options = ['Red', 'Small']
  })
  const fresh = note((now) => {
    now.sizes = ['Glaze', 'Size']
  })
  const { values } = carry(type, note(), typed, fresh, { tags: 'mine' })
  expect((values.parts as Row[]).map((row) => row.options)).toEqual([
    ['Red', 'Small'],
    ['Sea blue', 'Small'],
  ])
})

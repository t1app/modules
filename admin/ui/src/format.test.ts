import { describe, expect, test } from 'vitest'
import { day, dayAndTime, firstLine, fromLocalInput, httpsAddress, money, toLocalInput } from './format.ts'
import { a } from './texts.ts'

describe('money', () => {
  test.each([
    ['24.00', 'EUR', '€24.00'],
    ['1234567.5', 'EUR', '€1,234,567.5'],
    ['-3.00', 'GBP', '-£3.00'],
    ['1200', 'JPY', 'JP¥1,200'],
    ['5.00', 'CHF', 'CHF 5.00'],
    ['', 'EUR', ''],
    [null, 'EUR', ''],
    ['5.00', undefined, '5.00'],
    ['5.00', 'not a currency', 'not a currency 5.00'],
  ])('%s %s is %s', (price, currency, shown) => {
    expect(money(price, currency)).toBe(shown)
  })
})

test('dates and times', () => {
  expect(day('2026-12-24')).toBe('24 Dec 2026')
  expect(day('')).toBe('')
  expect(day('soon')).toBe('')
  expect(dayAndTime('2026-12-23T08:00:00+00:00')).toBe('23 Dec 2026, 08:00')
  expect(toLocalInput('2026-12-23T08:00:00+00:00')).toBe('2026-12-23T08:00')
  expect(fromLocalInput('2027-01-04T08:00')).toBe('2027-01-04T08:00:00.000Z')
  expect(fromLocalInput('')).toBeNull()
})

test('only an https address is a link', () => {
  expect(httpsAddress('https://example.com/a')).toBe('https://example.com/a')
  expect(httpsAddress('javascript:alert(1)')).toBeNull()
  expect(httpsAddress('/a')).toBeNull()
})

test('the first line, cut', () => {
  expect(firstLine('One\nTwo')).toBe('One')
  expect(firstLine('x'.repeat(100))).toHaveLength(71)
})

test('a or an', () => {
  expect(['product', 'order', 'option', 'user', 'hour'].map(a)).toEqual([
    'a product',
    'an order',
    'an option',
    'a user',
    'an hour',
  ])
})

// Values as an owner reads them. A price stays the text the server wrote: only its currency's
// sign and the thousands' commas are added.

import type { Field } from './wire.ts'

export function currencySign(currency: string | undefined): string {
  if (!currency) return ''
  try {
    const parts = new Intl.NumberFormat('en-GB', { style: 'currency', currency }).formatToParts(0)
    return parts.find((part) => part.type === 'currency')?.value ?? currency
  } catch {
    return currency
  }
}

/** The heading of a column of rows: a price's has the currency. */
export const headOf = ({ kind, label }: Field, currency: string | undefined) =>
  kind === 'money' && currency ? `${label} (${currencySign(currency)})` : label

export function money(price: unknown, currency: string | undefined): string {
  if (price === null || price === undefined || price === '') return ''
  const [, minus, whole, rest] = /^(-?)(\d+)(.*)$/.exec(String(price)) ?? [null, '', String(price), '']
  const sign = currencySign(currency)
  const space = /[a-z]$/i.test(sign) ? ' ' : ''
  return `${minus}${sign}${space}${whole!.replace(/\B(?=(\d{3})+$)/g, ',')}${rest}`
}

const DAY = { day: 'numeric', month: 'short', year: 'numeric' } as const

function moment(value: unknown): Date | null {
  if (typeof value !== 'string' || !value) return null
  // A date without a time is a day on the calendar, wherever the reader is.
  const date = new Date(/^\d{4}-\d\d-\d\d$/.test(value) ? `${value}T12:00` : value)
  return Number.isNaN(date.getTime()) ? null : date
}

export const day = (value: unknown) => moment(value)?.toLocaleDateString('en-GB', DAY) ?? ''

export const dayAndTime = (value: unknown) =>
  moment(value)?.toLocaleString('en-GB', { ...DAY, hour: '2-digit', minute: '2-digit' }) ?? ''

/** An ISO time as a `datetime-local` input has it, in the reader's own time; and back. */
export function toLocalInput(value: unknown): string {
  const date = moment(value)
  if (!date) return ''
  const two = (n: number) => String(n).padStart(2, '0')
  const days = `${String(date.getFullYear()).padStart(4, '0')}-${two(date.getMonth() + 1)}-${two(date.getDate())}`
  return `${days}T${two(date.getHours())}:${two(date.getMinutes())}`
}

export function fromLocalInput(value: string): string | null {
  const date = moment(value)
  return date ? date.toISOString() : null
}

/** The value when it is an https address; null for anything else. */
export function httpsAddress(value: unknown): string | null {
  if (typeof value !== 'string') return null
  try {
    return new URL(value).protocol === 'https:' ? value : null
  } catch {
    return null
  }
}

/** The address that begins an email to `value`; null when it is no plain email address. Whatever stands
 * in it, it stays the address: no other recipient and no text can come in with it. */
export function mailAddress(value: unknown): string | null {
  if (typeof value !== 'string' || !/^[^\s@,;]+@[^\s@,;]+$/.test(value)) return null
  return `mailto:${value.split('@').map(encodeURIComponent).join('@')}`
}

/** A file's size, as the server writes it (`human_size` in takeone_core.text). */
export function size(bytes: number): string {
  if (bytes < 1024) return `${bytes} bytes`
  const tenths = (unit: number) => Math.ceil((bytes * 10) / unit)
  const isBig = tenths(1024) >= 10240
  return `${tenths(isBig ? 1024 ** 2 : 1024) / 10} ${isBig ? 'MB' : 'KB'}`
}

/** The first line of a long text, cut to fit under a title. */
export function firstLine(value: unknown): string {
  const line = String(value ?? '').split('\n')[0]!
  return line.length > 70 ? `${line.slice(0, 70).trimEnd()}…` : line
}

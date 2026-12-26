import { afterEach, expect, test, vi } from 'vitest'
import { Api, LONGEST_CHANGE_MS, Lost, newRequest } from './api.ts'
import type { PanelHost } from './host.ts'

afterEach(() => vi.useRealTimers())

test('a change that never ends counts as lost after a minute', async () => {
  vi.useFakeTimers()
  const call = vi.fn<() => Promise<unknown>>(() => new Promise(() => {}))
  const api = new Api({ call } as unknown as PanelHost)
  const ended = vi.fn<(error: unknown) => void>()
  api.change(newRequest('POST', '/content/a/b', {}), () => true).catch(ended)
  await vi.advanceTimersByTimeAsync(LONGEST_CHANGE_MS - 1)
  expect(ended).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(1)
  expect(LONGEST_CHANGE_MS).toBe(60_000)
  expect(ended).toHaveBeenCalledExactlyOnceWith(expect.any(Lost))
})

test('every request has a key of its own', () => {
  const keys = Array.from({ length: 500 }, () => newRequest('POST', '/a', null).key)
  expect(keys.every((key) => /^[A-Za-z0-9_-]{32}$/.test(key))).toBe(true)
  expect(new Set(keys).size).toBe(500)
})

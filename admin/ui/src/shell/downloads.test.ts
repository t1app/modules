import { afterEach, expect, test, vi } from 'vitest'
import type { Api } from '../api.ts'
import { Downloads, KEPT_MS, safeAddress } from './downloads.ts'

afterEach(() => vi.useRealTimers())

test('a file’s address stays until the browser has surely read it', async () => {
  vi.useFakeTimers()
  URL.createObjectURL = vi.fn<typeof URL.createObjectURL>(() => 'blob:a')
  URL.revokeObjectURL = vi.fn<typeof URL.revokeObjectURL>()
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  const api = { call: async () => new Blob(['x']) } as unknown as Api
  await new Downloads(api, () => {}).file('/content/post/letters/7/files/1', 'cv.pdf')
  expect(click).toHaveBeenCalledTimes(1)
  expect(URL.revokeObjectURL).not.toHaveBeenCalled()
  vi.advanceTimersByTime(KEPT_MS)
  expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:a')
  click.mockRestore()
})

test.each([
  ['/app/api/file', `${window.location.origin}/app/api/file`],
  ['https://files.example/a.zip', 'https://files.example/a.zip'],
  ['/\\host.example/a', null],
  ['//host.example/a', null],
  ['http://host.example/a', null],
  ['javascript:alert(1)', null],
  ['', null],
  [null, null],
])('%s is followed as %s', (given, followed) => {
  // The page of the tests is http: what only takes over its protocol is refused.
  expect(safeAddress(given)).toBe(followed)
})

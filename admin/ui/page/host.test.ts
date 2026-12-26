import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { PanelError } from '../src/index.ts'
import { hostOf, told } from './host.ts'

const ORIGIN = window.location.origin
const fetched = vi.fn<typeof fetch>()
const host = hostOf({ key: 'k1', api: '/_tk/admin/api/salon', website: 'Salon', from: `${ORIGIN}/about/` })

const answers = (body: unknown, init: ResponseInit = {}) =>
  fetched.mockResolvedValueOnce(new Response(body === null ? null : JSON.stringify(body), init))

beforeEach(() => vi.stubGlobal('fetch', fetched))
afterEach(() => {
  fetched.mockReset()
  vi.unstubAllGlobals()
  document.head.innerHTML = ''
  window.history.replaceState(null, '', '/')
})

function open(address: string) {
  window.history.replaceState(null, '', address)
  document.head.innerHTML =
    '<meta name="tk-admin-key" content="k1"><meta name="tk-admin-api" content="/_tk/admin/api/salon"><meta name="tk-website" content="Salon">'
  return told()
}

test('the page forgets what the server told it, and where the owner came from', () => {
  expect(open('/admin/shop?q=1&from=%2Fabout%2F%3Fa%3D1')).toEqual({
    key: 'k1',
    api: '/_tk/admin/api/salon',
    website: 'Salon',
    from: `${ORIGIN}/about/?a=1`,
  })
  expect(document.querySelector('meta')).toBeNull()
  expect(window.location.pathname + window.location.search).toBe('/admin/shop?q=1')
})

test.each(['', 'javascript:alert(1)', '//evil.example/', '/\\evil.example', '/.//evil.example', 'https://evil.example/'])(
  'the way back never leaves the website: %s',
  (from) => {
    const back = open(`/admin?from=${encodeURIComponent(from)}`).from
    expect(new URL(back).origin).toBe(ORIGIN)
  },
)

test('every request has the key of the page, and what the panel gave it', async () => {
  answers({ items: [] })
  expect(await host.call('GET', '/content/shop/products?q=a')).toEqual({ items: [] })
  answers(null, { status: 204 })
  expect(await host.call('POST', '/content/shop/products/move', { id: '7' }, { 'Idempotency-Key': 'i1' })).toBeNull()
  answers({ media: 'm/1', url: '/p.jpg' })
  expect(await host.upload('/content/shop/products/photos', new File(['x'], 'p.jpg'))).toEqual({ media: 'm/1', url: '/p.jpg' })
  const [read, moved, sent] = fetched.mock.calls.map(([url, init]) => ({ url, ...init, headers: new Headers(init?.headers) }))
  expect(read!.url).toBe('/_tk/admin/api/salon/content/shop/products?q=a')
  for (const { headers } of [read!, moved!, sent!]) expect(headers.get('X-Admin-Key')).toBe('k1')
  expect([moved!.method, moved!.body, moved!.headers.get('Idempotency-Key')]).toEqual(['POST', '{"id":"7"}', 'i1'])
  expect(sent!.headers.get('Content-Type')).toBeNull() // the browser says it, with the form's boundary
})

test('a file keeps its name', async () => {
  fetched.mockResolvedValueOnce(new Response('a,b', { headers: { 'Content-Disposition': 'attachment; filename="p.csv"' } }))
  expect(((await host.call('GET', '/content/shop/products/export')) as File).name).toBe('p.csv')
})

test('a refusal says why, and a lost answer is told from it', async () => {
  answers({ error: { message: 'Too long.', fields: { name: 'Shorter' } } }, { status: 400 })
  await expect(host.call('GET', '/content')).rejects.toMatchObject({ status: 400, message: 'Too long.', fields: { name: 'Shorter' } })
  fetched.mockResolvedValueOnce(new Response('<html>', { status: 502 }))
  await expect(host.call('GET', '/content')).rejects.toMatchObject({ status: 502 })
  fetched.mockResolvedValueOnce(new Response('<html>'))
  await expect(host.call('GET', '/content')).rejects.toEqual(new PanelError(0))
  fetched.mockRejectedValueOnce(new TypeError('offline'))
  await expect(host.call('GET', '/content')).rejects.toEqual(new PanelError(0))
})

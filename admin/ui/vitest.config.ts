import { defineConfig } from 'vitest/config'

// The panel's tests (`npm run test`, part of `make quick`): jsdom, Testing Library, and a
// host that answers from fixtures/wire.json (src/test/host.ts).
export default defineConfig({
  test: {
    environment: 'jsdom',
    // The panel shows local time: the tests' local time is UTC.
    env: { TZ: 'UTC' },
    setupFiles: ['src/test/setup.ts'],
    include: ['{src,page}/**/*.test.{ts,tsx}'],
  },
})

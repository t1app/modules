import { defineConfig } from 'vite'

// `npm run build` builds the panel's own page (page/), which a website shows at /admin
// (takeone_admin/views.py); its files are served from /static/panel/. `npm run dev` shows the dev
// page (dev/): the panel over a pretended server.
export default defineConfig(({ command }) => ({
  root: command === 'build' ? 'page' : 'dev',
  base: command === 'build' ? '/static/panel/' : '/',
  build: {
    outDir: '../dist',
    emptyOutDir: true,
    chunkSizeWarningLimit: 1000,
    assetsInlineLimit: 0, // its policy takes files from that folder only, no data: address
  },
  server: { port: 5180, strictPort: true, fs: { allow: ['..'] } },
}))

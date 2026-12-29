import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'
import { checkBackend, contentPolicy } from './content-policy.js'

const securityPolicy = (api) => ({
  name: 'content-security-policy',
  apply: 'build',
  buildStart: () => checkBackend(api, process.env),
  transformIndexHtml: () => [
    { tag: 'meta', attrs: { 'http-equiv': 'Content-Security-Policy', content: contentPolicy(api) }, injectTo: 'head-prepend' },
  ],
})

export default defineConfig(({ mode }) => ({
  plugins: [react(), securityPolicy(loadEnv(mode, process.cwd(), 'VITE_').VITE_API_BASE_URL)],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: './src/test/setup.js',
  },
}))

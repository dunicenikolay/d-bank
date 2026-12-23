import { defineConfig } from 'vite'

export default defineConfig({
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:8780',
      '/health': 'http://127.0.0.1:8780',
      '/ws': { target: 'ws://127.0.0.1:8780', ws: true },
      '/lab': 'http://127.0.0.1:8780',
    },
  },
})

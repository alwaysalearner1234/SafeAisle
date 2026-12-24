import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const target = process.env.SAFEAISLE_API || 'http://localhost:12000'

export default defineConfig({
  plugins: [react()],
  server: {
    host: '0.0.0.0',
    port: 12001,
    proxy: {
      '/api': { target, changeOrigin: true },
      '/clips': { target, changeOrigin: true },
      '/ws': { target: target.replace('http', 'ws'), ws: true },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    chunkSizeWarningLimit: 900,
  },
})

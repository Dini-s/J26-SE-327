/* global process */
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// The C4 pages read real data from the Python API (python -m apps.api.server, port 8000 by default).
// Override with C4_API=http://127.0.0.1:8001 when the API runs on another port.
const api = process.env.C4_API || 'http://127.0.0.1:8000'

// The C2 (Repository Intelligence) pages call the FastAPI app in apps/api/main.py. Both APIs default to port 8000,
// so in the combined dashboard C2 runs on 8002 (uvicorn apps.api.main:app --port 8002) and the dev server sends
// its two route groups there. 8001 is taken by the C4 GitHub webhook receiver. Override with C2_API=...
const c2Api = process.env.C2_API || 'http://127.0.0.1:8002'

export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
  ],
  // The C2 services use VITE_API_BASE_URL (default http://127.0.0.1:8000/api). Without an explicit value, point them
  // at the dev server's /api so the proxy below routes them to the C2 API instead of the C4 API on port 8000.
  define: process.env.VITE_API_BASE_URL ? {} : { 'import.meta.env.VITE_API_BASE_URL': JSON.stringify('/api') },
  server: {
    proxy: {
      '/api/repositories': { target: c2Api, changeOrigin: true },
      '/api/neo4j': { target: c2Api, changeOrigin: true },
      // changeOrigin stays false on purpose: the API checks that a POST's Origin equals its Host header, so the browser's host must reach it unchanged
      '/api': { target: api, changeOrigin: false },
    },
  },
})

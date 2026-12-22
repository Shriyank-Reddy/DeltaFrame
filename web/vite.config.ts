import { readFileSync } from 'node:fs'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// `vite preview` sends the same headers as Firebase Hosting, so the browser tests run under them.
const hosting = JSON.parse(readFileSync(new URL('./firebase.json', import.meta.url), 'utf-8')).hosting
const headers = Object.fromEntries(
  hosting.headers[0].headers.map((h: { key: string; value: string }) => [h.key, h.value]),
)

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  preview: { headers },
})

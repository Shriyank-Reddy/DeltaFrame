import { defineConfig, devices } from '@playwright/test'

// End-to-end tests against the production build (`npm run e2e` builds first).
// Locally, PW_CHANNEL=msedge or chrome uses an installed Chromium browser; CI installs Playwright's Chromium.
const channel = process.env.PW_CHANNEL || undefined

export default defineConfig({
  testDir: 'e2e',
  outputDir: 'test-results',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    ...devices['Desktop Chrome'],
    channel,
    trace: 'retain-on-failure',
    serviceWorkers: 'block',
  },
  // The whole suite runs against both builds: at / and under /DeltaFrame/ as on GitHub Pages.
  projects: [
    { name: 'root', use: { baseURL: 'http://127.0.0.1:4179/' } },
    { name: 'subpath', use: { baseURL: 'http://127.0.0.1:4180/DeltaFrame/' } },
  ],
  webServer: [
    {
      command: 'npx vite preview --host 127.0.0.1 --port 4179 --strictPort',
      url: 'http://127.0.0.1:4179',
      reuseExistingServer: false,
    },
    {
      command: 'npx vite preview --host 127.0.0.1 --port 4180 --strictPort --outDir dist-subpath --base /DeltaFrame/ --bypass-lock',
      url: 'http://127.0.0.1:4180/DeltaFrame/',
      reuseExistingServer: false,
    },
  ],
})

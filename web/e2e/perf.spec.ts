import { expect, test } from '@playwright/test'
import { writeFileSync, statSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'

// Measures the viewer on large real recordings. Runs only when PERF_DIR names a folder holding
// baseline.json, modified.json and comparison.json (see benchmarks/README.md). Results describe
// this machine only.
const dir = process.env.PERF_DIR
const out = process.env.PERF_OUT

test.skip(!dir, 'set PERF_DIR to run the viewer performance measurement')

test('large recordings: import, timeline and playback', async ({ page, browserName }) => {
  test.setTimeout(180_000)
  const files = ['comparison.json', 'baseline.json', 'modified.json'].map((f) => path.join(dir!, f))
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('./#demo=orders')
  await expect(page.locator('section.hero h2')).toContainText('81 database queries')

  const t0 = Date.now()
  await page.getByTestId('import-input').setInputFiles(files)
  await expect(page.getByLabel('Demo')).toHaveValue('', { timeout: 120_000 })
  await expect(page.locator('.runstrip')).toBeVisible()
  const importMs = Date.now() - t0

  const t1 = Date.now()
  await page.getByRole('tab', { name: 'Timeline' }).click()
  await expect(page.locator('.tl-canvas-wrap canvas')).toBeVisible()
  await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))))
  const timelineMs = Date.now() - t1

  // Frame rate during playback, measured in the page for 3 seconds.
  await page.getByRole('button', { name: /Play/ }).click()
  const frames = await page.evaluate(
    () =>
      new Promise<{ fps: number; worstMs: number; p95Ms: number }>((resolve) => {
        const gaps: number[] = []
        let last = performance.now()
        const end = last + 3000
        const tick = (now: number) => {
          gaps.push(now - last)
          last = now
          if (now < end) requestAnimationFrame(tick)
          else {
            gaps.sort((a, b) => a - b)
            resolve({
              fps: Math.round((gaps.length / 3) * 10) / 10,
              worstMs: Math.round(gaps[gaps.length - 1]),
              p95Ms: Math.round(gaps[Math.floor(gaps.length * 0.95)]),
            })
          }
        }
        requestAnimationFrame(tick)
      }),
  )
  await page.getByRole('button', { name: /Pause/ }).click()

  // Zoom interaction latency: 10 zoom steps.
  const t2 = Date.now()
  for (let i = 0; i < 10; i++) await page.getByRole('button', { name: 'Zoom in' }).click()
  const zoomMs = (Date.now() - t2) / 10

  const heap = await page.evaluate(() => {
    const m = (performance as unknown as { memory?: { usedJSHeapSize: number } }).memory
    return m ? Math.round(m.usedJSHeapSize / 1024 / 1024) : null
  })
  const segments = await page.locator('.runstrip').textContent()

  const result = {
    measured_at: new Date().toISOString(),
    machine: { platform: `${os.platform()} ${os.release()}`, cpus: os.cpus()[0]?.model, cores: os.cpus().length },
    browser: `${browserName} ${page.context().browser()?.version()}`,
    viewport: '1440x900',
    inputs: Object.fromEntries(files.map((f) => [path.basename(f), statSync(f).size])),
    runstrip: segments?.replace(/\s+/g, ' ').trim(),
    import_to_overview_ms: importMs,
    open_timeline_ms: timelineMs,
    playback: frames,
    zoom_click_roundtrip_ms: zoomMs,
    js_heap_mib: heap,
    note: 'Wall-clock times include Playwright round trips; one run on this machine.',
  }
  console.log(JSON.stringify(result, null, 2))
  if (out) writeFileSync(out, JSON.stringify(result, null, 2) + '\n')
  expect(frames.fps).toBeGreaterThan(0)
})

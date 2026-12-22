import { expect, test, type Page } from '@playwright/test'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

const here = path.dirname(fileURLToPath(import.meta.url))
const repo = path.resolve(here, '..', '..')
const artifact = (scenario: string, file: string) => path.join(repo, 'examples', 'artifacts', scenario, file)
const shared = (file: string) => path.join(repo, 'tests', 'fixtures', 'shared', file)
const ORDERS = {
  cmp: artifact('orders', 'comparison.json'),
  base: artifact('orders', 'baseline.trace-v1.json'),
  mod: artifact('orders', 'modified.trace-v1.json'),
}

async function importFiles(page: Page, files: string[]) {
  await page.getByTestId('import-input').setInputFiles(files)
}

const lead = (page: Page) => page.locator('section.hero')
// The Orders demo leads with plain words (curated) and counts (from the finding).
const ORDERS_HEADLINE = 'Same report. 2 to 81 database queries'
const ordersHeadline = (page: Page) => lead(page).getByRole('heading', { level: 2, name: ORDERS_HEADLINE })
const openDetails = (page: Page) => page.locator('.overview-details > summary').click()
const showInspector = (page: Page) => page.getByRole('button', { name: 'Show inspector' }).click()
const openMore = async (page: Page) => {
  const menu = page.locator('details.more-menu', { has: page.locator('summary', { hasText: 'More' }) })
  if ((await menu.getAttribute('open')) === null) await menu.locator('summary').click()
}

test('welcome opens the example and returns home', async ({ page }) => {
  await page.goto('./')
  await expect(page.getByRole('heading', { name: 'See what changed when your code ran.' })).toBeVisible()
  await expect(page.getByRole('tab', { name: 'Timeline' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Try an example' }).click()
  await expect(ordersHeadline(page)).toBeVisible()
  await expect(page.locator('#main')).toBeFocused() // keyboard focus follows the content
  await page.getByRole('button', { name: 'DeltaFrame home' }).click()
  await expect(page.getByRole('button', { name: 'Try an example' })).toBeVisible()
  await expect(page).not.toHaveURL(/#demo=/)
})

test('compares before and after source files entirely in the browser', async ({ page, baseURL }) => {
  await page.goto('./')
  const after = "print('new')\n"
  const requests: string[] = []
  await page.waitForLoadState('networkidle')
  page.on('request', (r) => requests.push(`${r.method()} ${r.url()}${r.postData() ? ' +body' : ''}`))
  await page.getByLabel('Before Python file', { exact: true }).setInputFiles({
    name: 'before.py', mimeType: 'text/x-python', buffer: Buffer.from("print('old')\n"),
  })
  const data = await page.evaluateHandle((text) => {
    const transfer = new DataTransfer()
    transfer.items.add(new File([text], 'after.py', { type: 'text/x-python' }))
    return transfer
  }, after)
  await page.getByRole('button', { name: 'Choose after Python file' }).dispatchEvent('drop', { dataTransfer: data })
  const result = page.getByRole('region', { name: 'What changed?' })
  await expect(result.getByRole('status')).toContainText('adds 1 line and removes 1 line')
  await expect(result.locator('.code-added')).toHaveText("+ print('new')")
  await expect(result.locator('.code-removed')).toHaveText("− print('old')")
  await expect(result).toContainText('text changes only')
  // The page's own icon and example list can still be loading. Nothing else may be requested.
  const startup = ['favicon.svg', 'demo/manifest.json'].map((file) => `GET ${baseURL}${file}`)
  expect(requests.filter((r) => !startup.includes(r))).toEqual([])
})

test('opens a recorded comparison from the welcome page', async ({ page }) => {
  await page.goto('./')
  await expect(page.getByRole('button', { name: 'Drop or open DeltaFrame recordings' })).toBeVisible()
  await importFiles(page, [ORDERS.cmp, ORDERS.base, ORDERS.mod])
  await expect(page.getByRole('button', { name: 'Replay finding' })).toBeVisible()
  await expect(page).not.toHaveURL(/#demo=/)
})

test.describe('demo', () => {
  test('Orders opens beginner-first: one headline, one sentence, one button', async ({ page }) => {
    await page.goto('./#demo=orders')
    const hero = lead(page)
    await expect(ordersHeadline(page)).toBeVisible()
    const activity = hero.getByRole('figure', { name: /Activity Calls over time/ })
    await expect(activity.locator('dt')).toHaveText(['Baseline', 'Modified'])
    const counts = await Promise.all([ORDERS.base, ORDERS.mod].map(async (file) =>
      String(JSON.parse(await readFile(file, 'utf8')).invocations.filter((inv: { entry: string }) => inv.entry === 'call').length),
    ))
    await expect(activity.locator('dd.num')).toHaveText(counts)
    const totalCalls = page.locator('.metric').filter({ hasText: 'Total function calls' })
    await expect(totalCalls.locator('.num')).toHaveText(['Baseline 16', 'Modified 173'])
    const evidenceSummary = page.getByRole('region', { name: 'Evidence', exact: true })
    await expect(evidenceSummary.locator('code')).toHaveText(['run_query', 'run_query'])
    await expect(evidenceSummary.locator('strong')).toHaveText(['2 calls', '81 calls'])
    expect(await page.locator('.hero + .metrics + .evidence-summary').count()).toBe(1)
    // The cause, from the caller-edge counts, kept apart from the 81 total.
    await expect(hero.locator('.cause-line')).toHaveText(
      'The updated code looks up customers one order at a time, so the database does more work to produce the same report.',
    )
    await expect(hero.locator('.sev').first()).toContainText('high')
    // One primary action in the hero; the rest wait under Details, the inspector is closed.
    await expect(hero.locator('button')).toHaveCount(1)
    const primary = hero.getByRole('button', { name: 'Replay finding' })
    await expect(primary).toHaveClass(/primary/)
    await expect(page.locator('.overview-details')).not.toHaveAttribute('open', '')
    await expect(page.locator('#inspector')).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Import…' })).toBeVisible()
    // Above the fold at 1280x720.
    const box = await primary.boundingBox()
    expect(box && box.y + box.height).toBeLessThan(720)

    // Everything else is still there under Details.
    await openDetails(page)
    const details = page.locator('.overview-details')
    const evidence = details.locator('.big-evidence')
    await expect(evidence.locator('.big').nth(0)).toHaveText('2')
    await expect(evidence.locator('.big').nth(1)).toHaveText('81')
    await expect(evidence).toContainText('+79')
    await expect(evidence).toContainText('40.5×')
    await expect(details).toContainText('added >= 10 calls and modified/baseline >= 5x')
    await expect(details.locator('.cause-line')).toContainText('load_customer called run_query 80 times')
    await expect(details.locator('.cause-rest')).toHaveText('The 81 total also counts 1 call from load_orders.')
    await expect(details.locator('.output-check')).toHaveText('✓ Both versions printed identical output')
    await details.getByText('Source of these numbers').click()
    await expect(details.locator('details.source')).toContainText('compared byte for byte: identical')
    await expect(page.getByText('Curated explanation of the planted change, not detected by DeltaFrame')).toBeVisible()
    // The real caller edge that changed.
    const callers = page.locator('aside.facts table')
    await expect(callers.locator('tr', { hasText: 'load_customer' }).first()).toContainText('80')
    await expect(details.getByRole('button', { name: 'Show callers in the call graph' })).toBeVisible()
    await expect(details.getByRole('button', { name: /All findings/ })).toBeVisible()
  })

  test('hover sheen is decorative and respects reduced motion', async ({ page }) => {
    await page.goto('./#demo=orders')
    const replay = page.getByRole('button', { name: 'Replay finding' })
    const sheen = () => replay.evaluate((button) => getComputedStyle(button, '::after').opacity)
    await expect.poll(sheen).toBe('0')
    await replay.hover()
    await expect.poll(sheen).toBe('1')
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await expect.poll(() => replay.evaluate((button) => getComputedStyle(button, '::after').content)).toBe('none')
    await replay.click()
    await expect(page.getByRole('tab', { name: 'Timeline' })).toHaveAttribute('aria-selected', 'true')
  })

  test('Pricing and Inventory show their detected regressions', async ({ page }) => {
    await page.goto('./#demo=orders')
    await page.getByLabel('Demo').selectOption('pricing')
    await expect(lead(page).getByRole('heading', { level: 2 })).toHaveText('rules.py:parse_rules')
    await expect(lead(page).locator('.big').nth(0)).toHaveText('1')
    await expect(lead(page).locator('.big').nth(1)).toHaveText('60')
    await page.getByRole('tab', { name: /Findings/ }).click()
    await expect(page.locator('.finding', { hasText: 'parse_rule' }).filter({ hasText: '360' }).first()).toBeAttached()

    await page.getByLabel('Demo').selectOption('inventory')
    await expect(lead(page).getByRole('heading', { level: 2 })).toHaveText('parsing.py:parse_quantity')
    await expect(lead(page).locator('.big-evidence')).toContainText('ValueError')
    await expect(lead(page).locator('.big').nth(1)).toHaveText('0')
    await expect(lead(page).locator('.big').nth(2)).toHaveText('6')
    await expect(page.locator('.runstrip')).toContainText('47 calls')
    await expect(page.locator('.facts')).toContainText('completed → completed')
  })

  test('share links restore demo state, and tabs work from the keyboard', async ({ page }) => {
    await page.goto('./#demo=pricing&tab=findings')
    await expect(page.getByRole('tab', { name: /Findings/ })).toHaveAttribute('aria-selected', 'true')
    await expect(page.getByLabel('Demo')).toHaveValue('pricing')
    await page.getByRole('tab', { name: /Findings/ }).focus()
    await page.keyboard.press('ArrowLeft')
    await expect(page.getByRole('tab', { name: 'Call graph' })).toHaveAttribute('aria-selected', 'true')
    await expect(page.getByRole('tab', { name: 'Call graph' })).toBeFocused()
    await expect(page).toHaveURL(/tab=graph/)
    await page.keyboard.press('ArrowDown')
    await expect(page.getByRole('tab', { name: /Findings/ })).toBeFocused()
  })

  test('timeline replay: play, pause, step through occurrences', async ({ page }) => {
    await page.goto('./#demo=orders')
    await page.getByRole('button', { name: 'Replay finding' }).click()
    await expect(page.getByRole('tab', { name: 'Timeline' })).toHaveAttribute('aria-selected', 'true')
    // Opens at the first call made by load_customer (occurrence 1 is load_orders' call).
    await expect(page).toHaveURL(/tab=timeline&fn=db\.py%3Arun_query/)
    await expect(page.locator('.occ')).toHaveText(/occurrence 2 of 81 in modified/)
    await expect(page.locator('#inspector')).toHaveCount(0)
    await showInspector(page)
    await expect(page.locator('.inspector ol')).toContainText('load_customer')
    await page.getByRole('button', { name: 'Next occurrence or segment' }).click()
    await expect(page.locator('.occ')).toHaveText(/occurrence 3 of 81 in modified/)
    await page.getByRole('button', { name: 'Previous occurrence or segment' }).click()
    await expect(page.locator('.occ')).toHaveText(/occurrence 2 of 81 in modified/)
    await expect(page.locator('.inspector')).toContainText('Modified segment')

    const time = page.locator('output.time')
    const before = await time.textContent()
    await page.getByRole('button', { name: /Play/ }).click()
    await expect(page.getByRole('button', { name: /Pause/ })).toHaveAttribute('aria-pressed', 'true')
    await expect(time).not.toHaveText(before ?? '', { timeout: 5000 })
    await page.locator('.tl-canvas-wrap').focus()
    await page.keyboard.press(' ')
    await expect(page.getByRole('button', { name: /Play/ })).toHaveAttribute('aria-pressed', 'false')
    await expect(page.locator('.tl-text')).toContainText('(recorded time)')
    await expect(page.locator('.replay-label')).toContainText('Replay of recorded timings')
  })

  test('call graph shows the focus neighborhood', async ({ page }) => {
    await page.goto('./#demo=orders&tab=graph&fn=db.py%3Arun_query')
    await expect(page.locator('.react-flow__node').first()).toBeVisible()
    await expect(page.locator('.react-flow__node.gnode-selected')).toContainText('run_query')
    await page.locator('.react-flow__node', { hasText: 'load_customer' }).first().click()
    await showInspector(page)
    await expect(page.locator('.inspector .fn-big').first()).toContainText('load_customer')
  })

  test('downloads the comparison', async ({ page }) => {
    await page.goto('./#demo=orders')
    await openMore(page)
    const [download] = await Promise.all([page.waitForEvent('download'), page.getByRole('button', { name: /JSON/ }).click()])
    expect(download.suggestedFilename()).toBe('deltaframe-comparison.json')
    await openMore(page)
    const [md] = await Promise.all([page.waitForEvent('download'), page.getByRole('button', { name: /Markdown/ }).click()])
    expect(md.suggestedFilename()).toBe('deltaframe-report.md')
  })

  test('works under a /DeltaFrame/ subpath', async ({ page }) => {
    await page.goto('http://127.0.0.1:4180/DeltaFrame/#demo=orders')
    await expect(ordersHeadline(page)).toBeVisible()
    await page.getByLabel('Demo').selectOption('inventory')
    await expect(lead(page).getByRole('heading', { level: 2 })).toHaveText('parsing.py:parse_quantity')
  })
})

test.describe('local import', () => {
  test('comparison plus both traces in any order, with no network use', async ({ page, baseURL }) => {
    await page.goto('./#demo=orders')
    await expect(ordersHeadline(page)).toBeVisible()
    await page.waitForLoadState('networkidle')
    const requests: string[] = []
    page.on('request', (r) => requests.push(`${r.method()} ${r.url()}${r.postData() ? ' +body' : ''}`))

    await importFiles(page, [ORDERS.mod, ORDERS.cmp, ORDERS.base])
    await expect(page.getByLabel('Demo')).toHaveValue('')
    await expect(lead(page).locator('.big').nth(1)).toHaveText('81')
    await page.getByRole('tab', { name: 'Timeline' }).click()
    await expect(page.locator('.tl-canvas-wrap canvas')).toBeVisible()
    await page.getByRole('tab', { name: 'Call graph' }).click()
    await expect(page.locator('.react-flow__node').first()).toBeVisible()

    // Imported data stays in the tab: only same-origin static files (code chunks, the icon) may load,
    // without a query string or body, and the URL carries nothing.
    const allowed = /^(assets\/[\w.-]+\.(js|css)|favicon\.svg)$/
    const prefix = `GET ${baseURL}`
    const foreign = requests.filter((r) => !r.startsWith(prefix) || !allowed.test(r.slice(prefix.length)))
    expect(foreign).toEqual([])
    expect(page.url()).not.toContain('#')
    expect(page.url()).not.toContain('comparison')
    await expect(page.locator('footer')).toContainText('nothing is uploaded')
  })

  test('a comparison alone, then attaching its recordings', async ({ page }) => {
    await page.goto('./#demo=orders')
    await importFiles(page, [ORDERS.cmp])
    await expect(lead(page).locator('.big').nth(1)).toHaveText('81')
    await page.getByRole('tab', { name: 'Timeline' }).click()
    await expect(page.getByText('The timeline needs the recordings.')).toBeVisible()
    await page.locator('input[aria-label="Attach trace files"]').setInputFiles([ORDERS.base, ORDERS.mod])
    await expect(page.locator('.tl-canvas-wrap canvas')).toBeVisible()
  })

  test('oversized selections are rejected before any file is read', async ({ page }) => {
    await page.addInitScript(() => {
      const w = window as unknown as { reads: number }
      w.reads = 0
      for (const name of ['text', 'arrayBuffer', 'stream'] as const) {
        const original = Blob.prototype[name] as () => unknown
        Object.defineProperty(Blob.prototype, name, {
          value(this: Blob) {
            w.reads++
            return original.call(this)
          },
        })
      }
      for (const name of ['readAsText', 'readAsArrayBuffer'] as const) {
        const original = FileReader.prototype[name]
        FileReader.prototype[name] = function (blob: Blob) {
          w.reads++
          original.call(this, blob)
        }
      }
    })
    const reads = () => page.evaluate(() => (window as unknown as { reads: number }).reads)
    const files = (sizes: number[]) =>
      page.evaluateHandle((mib) => {
        const block = new Blob([new Uint8Array(1024 * 1024)])
        const transfer = new DataTransfer()
        mib.forEach((n, i) => transfer.items.add(new File(Array(n).fill(block), `big-${i}.json`)))
        return transfer
      }, sizes)
    const choose = async (selector: string, sizes: number[]) =>
      page.locator(selector).evaluate((input: HTMLInputElement, transfer) => {
        input.files = transfer.files
        input.dispatchEvent(new Event('change', { bubbles: true }))
      }, await files(sizes))
    const bar = page.locator('.error-bar')
    const importInput = '[data-testid="import-input"]'

    await page.goto('./')
    await page
      .getByRole('button', { name: 'Drop or open DeltaFrame recordings' })
      .dispatchEvent('drop', { dataTransfer: await files([51]) })
    await expect(bar).toContainText('big-0.json is larger than 50 MiB')
    await choose(importInput, [45, 45, 45, 45, 45])
    await expect(bar).toContainText('larger than 200 MiB together')
    expect(await reads()).toBe(0)

    // A normal import still works, and is what the counter sees.
    await importFiles(page, [ORDERS.cmp])
    await expect(lead(page).locator('.big').nth(1)).toHaveText('81')
    await expect(bar).toHaveCount(0)
    expect(await reads()).toBe(1)

    const attach = 'input[aria-label="Attach trace files"]'
    await choose(attach, [1, 51])
    await expect(bar).toContainText('big-1.json is larger than 50 MiB')
    await choose(attach, [50, 50, 50, 50])
    await expect(bar).toContainText('larger than 200 MiB together')
    expect(await reads()).toBe(1)
    await expect(lead(page).locator('.big').nth(1)).toHaveText('81')
  })

  test('two traces without a comparison show the CLI command', async ({ page }) => {
    await page.goto('./#demo=orders')
    await importFiles(page, [ORDERS.base, ORDERS.mod])
    await expect(lead(page).getByRole('heading', { level: 2 })).toHaveText('Two recordings side by side')
    await expect(page.locator('pre.command').first()).toContainText(
      'deltaframe compare baseline.trace-v1.json modified.trace-v1.json',
    )
    await expect(page.getByRole('tab', { name: /Findings/ })).toHaveCount(0)
  })

  test('a single trace', async ({ page }) => {
    await page.goto('./#demo=orders')
    await importFiles(page, [shared('valid-small.json')])
    await expect(lead(page).getByRole('heading', { level: 2 })).toHaveText('One recording')
    await page.getByRole('tab', { name: 'Timeline' }).click()
    await expect(page.locator('.tl-canvas-wrap canvas')).toBeVisible()
  })

  test('invalid and mismatched files are rejected without losing the current view', async ({ page }) => {
    await page.goto('./#demo=orders')
    await expect(ordersHeadline(page)).toBeVisible()
    await importFiles(page, [shared('invalid-depth.json')])
    const bar = page.locator('.error-bar')
    await expect(bar).toContainText('Could not open that.')
    await expect(bar).toContainText('Still showing: Demo: orders')
    await expect(ordersHeadline(page)).toBeVisible()

    await importFiles(page, [ORDERS.cmp, artifact('pricing', 'baseline.trace-v1.json'), artifact('pricing', 'modified.trace-v1.json')])
    await expect(bar).toContainText(/run id|does not match|belong/i)
    await expect(ordersHeadline(page)).toBeVisible()
  })

  test('a repeated-run comparison shows run statistics', async ({ page }) => {
    const dir = path.join(repo, 'tests', 'fixtures', 'repeat-orders')
    await page.goto('./#demo=orders')
    await importFiles(page, ['comparison.json', 'baseline.json', 'modified.json'].map((f) => path.join(dir, f)))
    const fact = page.locator('.fact', { hasText: 'Repeated runs' })
    await expect(fact).toContainText('3 paired runs per side, alternating order (AB BA AB)')
    await expect(fact).toContainText('identical in every run')
    await showInspector(page)
    await expect(page.locator('.inspector')).toContainText('Timing over 3 paired runs')
    await expect(page.locator('.inspector')).toContainText(/slower in \d of 3 pairs/)
  })

  test('advisory call-volume findings are labelled and never shown as gating', async ({ page }) => {
    const dir = path.join(repo, 'tests', 'fixtures', 'validator-refactor')
    await page.goto('./#demo=orders')
    await importFiles(page, ['comparison.json', 'baseline.json', 'modified.json'].map((f) => path.join(dir, f)))
    // The lead is a gating finding; advisory findings never lead while one exists.
    await expect(lead(page).locator('.tag-advisory')).toHaveCount(0)
    await expect(page.locator('.fact', { hasText: 'Timing' })).toContainText('One instrumented run per side')
    await page.getByRole('tab', { name: /Findings/ }).click()
    const advisory = page.locator('li.finding', { has: page.locator('.tag-advisory') })
    await expect(advisory).toHaveCount(3)
    await expect(advisory.first()).toContainText('advisory · never gates')
    await expect(page.locator('li.finding', { hasText: 'Many calls to a new function' })).toHaveCount(2)
    await expect(page.locator('li.finding', { hasText: 'More calls overall' })).toHaveCount(1)
  })

  test('history keeps imports in memory and can remove them', async ({ page }) => {
    await page.goto('./#demo=orders')
    // An import made while the demo is still loading supersedes it, so wait for the demo first.
    await expect(ordersHeadline(page)).toBeVisible()
    await openMore(page)
    await expect(page.getByRole('button', { name: /History \(1\)/ })).toBeVisible()
    await importFiles(page, [ORDERS.cmp])
    await openMore(page)
    await page.getByRole('button', { name: /History \(2\)/ }).click()
    await page.getByRole('button', { name: 'Remove comparison.json' }).click()
    await openMore(page)
    await expect(page.getByRole('button', { name: /History \(1\)/ })).toBeVisible()
    await expect(page.getByLabel('Demo')).toHaveValue('orders')
  })
})

test.describe('screenshots', () => {
  for (const [w, h] of [
    [1440, 900],
    [1280, 720],
    [390, 844],
  ]) {
    test(`overview and timeline at ${w}x${h}`, async ({ page }, testInfo) => {
      await page.setViewportSize({ width: w, height: h })
      await page.goto('./#demo=orders')
      await expect(ordersHeadline(page)).toBeVisible()
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(w)
      await page.screenshot({ path: path.join(here, 'screens', testInfo.project.name, `overview-${w}x${h}.png`) })
      await page.getByRole('button', { name: 'Replay finding' }).click()
      await expect(page.locator('.tl-canvas-wrap canvas')).toBeVisible()
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(w)
      await page.screenshot({ path: path.join(here, 'screens', testInfo.project.name, `timeline-${w}x${h}.png`) })
    })
  }
})

test('the hosting policy blocks nothing the viewer needs, and the privacy page matches it', async ({ page }) => {
  const problems: string[] = []
  page.on('console', (m) => m.type() === 'error' && problems.push(m.text()))
  const response = await page.goto('./')
  expect(response?.headers()['content-security-policy']).toContain("default-src 'none'")
  await page.getByRole('button', { name: 'Try an example' }).click()
  await page.getByRole('button', { name: 'Replay finding' }).click()
  await page.getByRole('tab', { name: 'Call graph' }).click()
  await expect(page.locator('.react-flow__node').first()).toBeVisible()
  await page.getByRole('contentinfo').getByRole('link', { name: 'Privacy' }).click()
  await expect(page.getByRole('heading', { name: 'Who serves this page' })).toBeVisible()
  await expect(page.locator('body')).toHaveCSS('max-width', '768px') // its stylesheet loaded
  await page.getByRole('link', { name: 'Back to DeltaFrame' }).click()
  await expect(page.getByRole('button', { name: 'Try an example' })).toBeVisible()
  expect(problems).toEqual([])
})

test('saved history is optional and leaves signed-out examples available', async ({ page }) => {
  const requests: string[] = []
  page.on('request', (request) => requests.push(request.url()))
  await page.goto('./')
  await page.getByRole('button', { name: 'Saved history' }).click()
  const account = page.getByRole('dialog', { name: 'Saved history' })
  await expect(account.getByRole('status')).toContainText('Google sign-in is unavailable here')
  await expect(account.getByRole('button', { name: 'Continue with Google' })).toBeDisabled()
  await account.getByRole('button', { name: 'Close saved history' }).click()
  await page.getByRole('button', { name: 'Try an example' }).click()
  await expect(ordersHeadline(page)).toBeVisible()
  expect(requests.every((url) => new URL(url).hostname === '127.0.0.1')).toBe(true)
})

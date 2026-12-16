// Copy the real, generated comparison artifacts into public/demo so the viewer can load them.
// Source of truth: examples/artifacts (regenerate with scripts/generate_demo_artifacts.py).
import { cpSync, existsSync, mkdirSync, readdirSync, rmSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const src = join(here, '..', '..', 'examples', 'artifacts')
const dest = join(here, '..', 'public', 'demo')
rmSync(dest, { recursive: true, force: true })
mkdirSync(dest, { recursive: true })
const scenarios = existsSync(src) ? readdirSync(src) : []
for (const scenario of scenarios) {
  const file = join(src, scenario, 'comparison.json')
  if (!existsSync(file)) continue
  mkdirSync(join(dest, scenario), { recursive: true })
  cpSync(file, join(dest, scenario, 'comparison.json'))
}
console.log(`synced ${scenarios.length} demo comparison(s) into public/demo`)

// Copy the public demo into public/demo for the viewer build.
//
// Only an explicit allowlist of scenarios and files is copied, and only after each file's
// size and SHA-256 match examples/artifacts/manifest.json and the comparison's run ids match
// its two traces. Nothing else under examples/ (or anywhere else) can reach the public build.
// Source of truth: examples/artifacts, produced by scripts/generate_demo_artifacts.py.
import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const SCENARIOS = ['orders', 'pricing', 'inventory']
const FILES = ['baseline.trace-v1.json', 'modified.trace-v1.json', 'comparison.json']
const here = dirname(fileURLToPath(import.meta.url))
const src = join(here, '..', '..', 'examples', 'artifacts')
const dest = join(here, '..', 'public', 'demo')

function fail(detail) {
  console.error(
    `sync-demo: the demo assets are missing or do not match their manifest.\n  ${detail}\n` +
      'Regenerate them from the repository root with\n' +
      '  python scripts/generate_demo_artifacts.py --replace\n' +
      'then run the web build again.',
  )
  process.exit(1)
}

function readJson(path, what) {
  if (!existsSync(path)) fail(`${what} not found: ${path}`)
  try {
    return JSON.parse(readFileSync(path, 'utf-8'))
  } catch (e) {
    fail(`${what} is not valid JSON: ${e.message}`)
  }
}

const manifest = readJson(join(src, 'manifest.json'), 'manifest')
if (manifest.format !== 'deltaframe.demo-manifest' || manifest.version !== 1) {
  fail('manifest.json has an unexpected format or version')
}
const byId = new Map((manifest.scenarios ?? []).map((s) => [s.id, s]))
const out = []
const payload = new Map()
for (const id of SCENARIOS) {
  const entry = byId.get(id)
  if (!entry) fail(`scenario "${id}" is not listed in manifest.json`)
  const docs = {}
  for (const name of FILES) {
    const path = join(src, id, name)
    if (!existsSync(path)) fail(`${id}/${name} is missing`)
    const bytes = readFileSync(path)
    const meta = entry.files?.[name]
    if (!meta) fail(`${id}/${name} is not listed in manifest.json`)
    const sha = createHash('sha256').update(bytes).digest('hex')
    if (bytes.length !== meta.bytes || sha !== meta.sha256) {
      fail(`${id}/${name} does not match the manifest (size or SHA-256 differs)`)
    }
    docs[name] = JSON.parse(bytes.toString('utf-8'))
    payload.set(`${id}/${name}`, bytes)
  }
  const cmp = docs['comparison.json']
  const base = docs['baseline.trace-v1.json']
  const mod = docs['modified.trace-v1.json']
  if (cmp.format !== 'deltaframe.comparison') fail(`${id}/comparison.json is not a comparison`)
  for (const t of [base, mod]) if (t.format !== 'deltaframe.trace') fail(`${id}: a trace file is not a trace`)
  if (cmp.baseline.run_id !== base.run.id || cmp.modified.run_id !== mod.run.id) {
    fail(`${id}: comparison run ids do not match its traces`)
  }
  if (entry.run_ids?.baseline !== base.run.id || entry.run_ids?.modified !== mod.run.id) {
    fail(`${id}: manifest run ids do not match the traces`)
  }
  out.push({
    id,
    title: String(entry.title),
    same_example_output: entry.same_example_output === true,
    output_check: String(entry.output_check ?? ''),
    curated: {
      focal_function: String(entry.curated?.focal_function ?? ''),
      context: String(entry.curated?.context ?? ''),
      ...Object.fromEntries(
        ['caller_unit', 'calls_noun', 'output_noun']
          .filter((k) => typeof entry.curated?.[k] === 'string')
          .map((k) => [k, entry.curated[k]]),
      ),
    },
    run_ids: { baseline: base.run.id, modified: mod.run.id },
    files: FILES,
  })
}

// Everything validated: replace public/demo in one go.
rmSync(dest, { recursive: true, force: true })
for (const [rel, bytes] of payload) {
  const target = join(dest, rel)
  mkdirSync(dirname(target), { recursive: true })
  writeFileSync(target, bytes)
}
const publicManifest = {
  format: 'deltaframe.demo-manifest.public',
  version: 1,
  generated_at: manifest.generated_at,
  environment: manifest.environment,
  scenarios: out,
}
writeFileSync(join(dest, 'manifest.json'), JSON.stringify(publicManifest, null, 1) + '\n')
console.log(`sync-demo: copied ${SCENARIOS.length} allowlisted demo scenarios into public/demo`)

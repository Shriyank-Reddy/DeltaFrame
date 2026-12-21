// The public demo: an allowlisted set of real recordings, loaded through the same code path
// as a local import. Shareable links may carry demo state only; imported files never reach
// the URL.
import { buildSession, type LoadedFile, type Session } from './model/link'
import { isObj } from './model/validate'

export const DEMO_IDS = ['orders', 'pricing', 'inventory'] as const
export type DemoId = (typeof DEMO_IDS)[number]
export const TABS = ['overview', 'timeline', 'graph', 'findings'] as const
export type Tab = (typeof TABS)[number]

export interface DemoInfo {
  id: DemoId
  title: string
  sameExampleOutput: boolean
  outputCheck: string
  focalFunction: string
  context: string
  /** Curated: what one call of the growing caller stands for ("order"), if known. */
  callerUnit: string | null
  /** Curated: plain words for the focal function's calls ("database queries"). */
  callsNoun: string | null
  /** Curated: what the program's output is ("report"). */
  outputNoun: string | null
}

export interface DemoManifest {
  generatedAt: string
  environment: { python?: string; system?: string; machine?: string }
  scenarios: DemoInfo[]
}

const FILES = ['comparison.json', 'baseline.trace-v1.json', 'modified.trace-v1.json']
const base = () => import.meta.env.BASE_URL

async function fetchText(path: string, signal?: AbortSignal): Promise<string> {
  const res = await fetch(`${base()}${path}`, { signal, cache: 'no-cache' })
  if (!res.ok) throw new Error(`Demo file ${path} could not be loaded (HTTP ${res.status}).`)
  return res.text()
}

/** A short lowercase phrase from the manifest, or null: it is shown as text, never as markup. */
const plainWords = (v: unknown): string | null => (typeof v === 'string' && /^[a-z][a-z -]{0,30}$/.test(v) ? v : null)

export async function loadManifest(signal?: AbortSignal): Promise<DemoManifest> {
  const data: unknown = JSON.parse(await fetchText('demo/manifest.json', signal))
  if (!isObj(data) || data.format !== 'deltaframe.demo-manifest.public' || !Array.isArray(data.scenarios)) {
    throw new Error('The demo manifest is missing or invalid.')
  }
  const scenarios: DemoInfo[] = []
  for (const s of data.scenarios) {
    if (!isObj(s) || !(DEMO_IDS as readonly unknown[]).includes(s.id)) continue
    const curated = isObj(s.curated) ? s.curated : {}
    scenarios.push({
      id: s.id as DemoId,
      title: String(s.title ?? s.id),
      sameExampleOutput: s.same_example_output === true,
      outputCheck: String(s.output_check ?? ''),
      focalFunction: String(curated.focal_function ?? ''),
      context: String(curated.context ?? ''),
      callerUnit: plainWords(curated.caller_unit),
      callsNoun: plainWords(curated.calls_noun),
      outputNoun: plainWords(curated.output_noun),
    })
  }
  const env = isObj(data.environment) ? data.environment : {}
  return {
    generatedAt: String(data.generated_at ?? ''),
    environment: {
      python: typeof env.python === 'string' ? env.python : undefined,
      system: typeof env.system === 'string' ? env.system : undefined,
      machine: typeof env.machine === 'string' ? env.machine : undefined,
    },
    scenarios,
  }
}

export async function loadDemo(id: DemoId, signal?: AbortSignal): Promise<{ session: Session; files: LoadedFile[] }> {
  const files = await Promise.all(
    FILES.map(async (name) => ({ name: `${id}/${name}`, text: await fetchText(`demo/${id}/${name}`, signal) })),
  )
  return { session: buildSession(files), files }
}

export interface LinkState {
  demo: DemoId | null
  tab: Tab | null
  fn: string | null
}

export function readHash(hash: string): LinkState {
  const params = new URLSearchParams(hash.replace(/^#/, ''))
  const demo = params.get('demo')
  const tab = params.get('tab')
  const fn = params.get('fn')
  return {
    demo: (DEMO_IDS as readonly string[]).includes(demo ?? '') ? (demo as DemoId) : null,
    tab: (TABS as readonly string[]).includes(tab ?? '') ? (tab as Tab) : null,
    fn: fn && fn.length <= 300 ? fn : null,
  }
}

/** Hash for demo state. `fn` must be a function of the public demo (checked by the caller). */
export function writeHash(state: LinkState): string {
  if (!state.demo) return ''
  const params = new URLSearchParams({ demo: state.demo })
  if (state.tab && state.tab !== 'overview') params.set('tab', state.tab)
  if (state.fn) params.set('fn', state.fn)
  return `#${params.toString()}`
}

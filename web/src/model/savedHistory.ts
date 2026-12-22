import { DEMO_IDS, type DemoId } from '../demo'

export interface ComparisonSummary {
  example: DemoId | null
  beforeCalls: number
  afterCalls: number
}

export interface SavedComparison extends ComparisonSummary {
  id: string
  savedAt: string
}

const limit = 30
const key = (uid: string) => 'deltaframe.saved.v1:' + uid

function validCount(count: unknown): count is number {
  return typeof count === 'number' && Number.isSafeInteger(count) && count >= 0
}

function validEntry(row: unknown): row is SavedComparison {
  if (!row || typeof row !== 'object') return false
  const value = row as Partial<SavedComparison>
  return typeof value.id === 'string' && typeof value.savedAt === 'string' &&
    Number.isFinite(Date.parse(value.savedAt)) &&
    (value.example === null || DEMO_IDS.some((id) => id === value.example)) &&
    validCount(value.beforeCalls) && validCount(value.afterCalls)
}

export function readSaved(storage: Storage, uid: string): SavedComparison[] {
  const raw = storage.getItem(key(uid))
  if (!raw) return []
  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch {
    return []
  }
  return Array.isArray(parsed) ? parsed.filter(validEntry).slice(0, limit) : []
}

export function saveComparison(storage: Storage, uid: string, summary: ComparisonSummary): SavedComparison[] {
  const { example, beforeCalls, afterCalls } = summary
  const row = { example, beforeCalls, afterCalls, id: crypto.randomUUID(), savedAt: new Date().toISOString() }
  const result = [row, ...readSaved(storage, uid)].slice(0, limit)
  storage.setItem(key(uid), JSON.stringify(result))
  return result
}

export function removeComparison(storage: Storage, uid: string, id: string): SavedComparison[] {
  const result = readSaved(storage, uid).filter((row) => row.id !== id)
  storage.setItem(key(uid), JSON.stringify(result))
  return result
}

export function clearSaved(storage: Storage, uid: string): void {
  storage.removeItem(key(uid))
}

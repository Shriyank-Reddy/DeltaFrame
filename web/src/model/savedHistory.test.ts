import { expect, test } from 'vitest'
import { clearSaved, readSaved, removeComparison, saveComparison } from './savedHistory'

function memoryStorage(): Storage {
  const entries = new Map<string, string>()
  return {
    get length() { return entries.size },
    key: (index) => Array.from(entries.keys())[index] ?? null,
    clear: () => entries.clear(),
    getItem: (key) => entries.get(key) ?? null,
    setItem: (key, value) => { entries.set(key, value) },
    removeItem: (key) => { entries.delete(key) },
  }
}

test('saves only comparison metadata and keeps accounts separate', () => {
  const storage = memoryStorage()
  const input = { example: null, beforeCalls: 2, afterCalls: 81, source: 'private code' }
  const [saved] = saveComparison(storage, 'alice', input)
  expect(readSaved(storage, 'alice')).toEqual([saved])
  expect(storage.getItem(storage.key(0)!)).not.toContain(input.source)
  expect(readSaved(storage, 'bob')).toEqual([])
  expect(removeComparison(storage, 'alice', saved.id)).toEqual([])
})

test('limits history, tolerates malformed storage and clears only one account', () => {
  const storage = memoryStorage()
  for (let count = 0; count < 35; count++) {
    saveComparison(storage, 'alice', { example: 'orders', beforeCalls: count, afterCalls: 81 })
  }
  saveComparison(storage, 'bob', { example: null, beforeCalls: 1, afterCalls: 2 })
  expect(readSaved(storage, 'alice').map((row) => row.beforeCalls)).toEqual(
    Array.from({ length: 30 }, (_, index) => 34 - index),
  )
  storage.setItem(storage.key(0)!, '{')
  expect(readSaved(storage, 'alice')).toEqual([])
  clearSaved(storage, 'alice')
  expect(storage.length).toBe(1)
  expect(readSaved(storage, 'bob')).toHaveLength(1)
})

// Small, strict validation helpers for untrusted JSON. Nothing here trusts a value's type.

export const MAX_FILE_BYTES = 50 * 1024 * 1024 // per file, as before
export const MAX_SESSION_BYTES = 200 * 1024 * 1024 // all loaded files together
export const MAX_TEXT = 10_000
export const MAX_INT = Number.MAX_SAFE_INTEGER

export class ParseError extends Error {
  readonly problems: string[]
  constructor(message: string, problems: string[] = []) {
    super(message)
    this.problems = problems
  }
}

export type Json = null | boolean | number | string | Json[] | { [k: string]: Json }
export type Obj = Record<string, unknown>

export const isObj = (v: unknown): v is Obj => typeof v === 'object' && v !== null && !Array.isArray(v)
export const isInt = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v)
export const isCount = (v: unknown): v is number => isInt(v) && v >= 0
export const isFiniteNum = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v)
export const isText = (v: unknown, allowEmpty = false): v is string =>
  typeof v === 'string' && (allowEmpty || v.length > 0) && v.length <= MAX_TEXT && !v.includes('\u0000')
export const isOptText = (v: unknown): v is string | null | undefined => v == null || isText(v, true)
export const oneOf = <T extends string>(v: unknown, allowed: readonly T[]): v is T =>
  typeof v === 'string' && (allowed as readonly string[]).includes(v)

/** Collects problems and stops once there are enough to explain the failure. */
export class Problems {
  readonly items: string[] = []
  private readonly what: string
  constructor(what: string) {
    this.what = what
  }
  add(msg: string): void {
    this.items.push(msg)
    if (this.items.length >= 20) this.raise()
  }
  check(): void {
    if (this.items.length) this.raise()
  }
  raise(): never {
    const shown = this.items.slice(0, 8)
    const more = this.items.length - shown.length
    throw new ParseError(
      `Invalid ${this.what}: ${shown.join('; ')}${more > 0 ? `; and ${more} more` : ''}`,
      this.items,
    )
  }
}

/** JSON.parse with a size check and an error that explains the failure. */
export function parseJsonText(text: string, what: string): unknown {
  if (text.length > MAX_FILE_BYTES) {
    throw new ParseError(`The ${what} is larger than the ${MAX_FILE_BYTES / 1024 / 1024} MiB limit.`)
  }
  if (!text.trim()) throw new ParseError(`The ${what} is empty.`)
  const depth = jsonDepth(text)
  if (depth > MAX_JSON_DEPTH) {
    throw new ParseError(
      `The ${what} nests JSON ${depth} levels deep; at most ${MAX_JSON_DEPTH} levels are allowed (DeltaFrame files use 5).`,
    )
  }
  try {
    return JSON.parse(text)
  } catch (e) {
    throw new ParseError(`The ${what} is not valid JSON (${(e as Error).message.slice(0, 200)}).`)
  }
}

/** Same limit as the Python loader (deltaframe.limits.MAX_JSON_DEPTH). */
export const MAX_JSON_DEPTH = 64

/**
 * Deepest object/array nesting in JSON text, ignoring brackets inside strings (escapes
 * included). One linear pass, no recursion, checked before JSON.parse.
 */
export function jsonDepth(text: string): number {
  let depth = 0
  let max = 0
  let inString = false
  for (let i = 0; i < text.length; i++) {
    const c = text.charCodeAt(i)
    if (inString) {
      if (c === 92 /* \\ */) i++
      else if (c === 34 /* " */) inString = false
    } else if (c === 34) inString = true
    else if (c === 91 /* [ */ || c === 123 /* { */) {
      if (++depth > max) max = depth
    } else if (c === 93 /* ] */ || c === 125 /* } */) depth--
  }
  return max
}

/** Maximum nesting depth of a JSON value, stopping early once `limit` is exceeded. */
export function depthExceeds(value: unknown, limit: number): boolean {
  const stack: [unknown, number][] = [[value, 0]]
  while (stack.length) {
    const [v, d] = stack.pop()!
    if (d > limit) return true
    if (Array.isArray(v)) for (const x of v) stack.push([x, d + 1])
    else if (isObj(v)) for (const x of Object.values(v)) stack.push([x, d + 1])
  }
  return false
}

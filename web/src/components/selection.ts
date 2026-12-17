// Shared selection state for the views and the inspector.
export type Side = 'baseline' | 'modified'

export interface Selection {
  fn: string | null
  inv: { side: Side; index: number } | null
  /** Several segments merged into one pixel in the timeline. */
  group: { side: Side; indices: number[] } | null
}

export const EMPTY_SELECTION: Selection = { fn: null, inv: null, group: null }

export const SIDE_GLYPH: Record<Side, string> = { baseline: '◆', modified: '▲' }

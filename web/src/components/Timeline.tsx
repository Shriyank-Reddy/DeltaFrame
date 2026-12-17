import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { formatCount, formatNs, splitId } from '../model/format'
import { ENTRIES, STATUSES, type TraceIndex } from '../model/trace'
import {
  hitTest,
  occurrenceNumber,
  rowItems,
  rulerStep,
  segmentsStartedBy,
  stackAt,
  stepOccurrence,
} from '../model/timeline'
import { FnName, SideTag } from './common'
import { SIDE_GLYPH, type Selection, type Side } from './selection'

export interface Lane {
  side: Side
  trace: TraceIndex
  label: string
}

interface Props {
  lanes: Lane[]
  selection: Selection
  callerFn: string | null
  onSelect: (next: Partial<Selection>) => void
}

const SPEEDS = [
  { factor: 1e-4, label: '1 ms recorded = 10 s' },
  { factor: 1e-3, label: '1 ms recorded = 1 s' },
  { factor: 1e-2, label: '1 ms recorded = 100 ms' },
  { factor: 1e-1, label: '1 ms recorded = 10 ms' },
  { factor: 1, label: 'real time' },
]
const RULER_H = 24
const HEAD_H = 20
const LANE_GAP = 10
const MIN_SPAN = 1_000 // 1 µs

function defaultSpeed(extent: number): number {
  // Aim for a replay of roughly 5-20 seconds.
  const want = extent / 15e9
  let best = 0
  SPEEDS.forEach((s, i) => {
    if (s.factor <= Math.max(want, SPEEDS[0].factor)) best = i
  })
  return best
}

function focusRange(lanes: Lane[], fn: string | null, extent: number) {
  let lo = Infinity
  let hi = -Infinity
  if (fn) {
    for (const l of lanes) {
      const f = l.trace.fnById.get(fn)
      const list = f === undefined ? null : l.trace.byFn[f]
      if (!list || list.length === 0) continue
      const last = list[list.length - 1]
      lo = Math.min(lo, l.trace.start[list[0]])
      hi = Math.max(hi, l.trace.start[last] + l.trace.dur[last])
    }
  }
  if (!Number.isFinite(lo) || hi - lo > extent * 0.6) return { start: 0, end: extent, t: 0 }
  const pad = Math.max((hi - lo) * 0.08, MIN_SPAN)
  const start = Math.max(0, lo - pad)
  const end = Math.min(extent, Math.max(hi + pad, start + MIN_SPAN))
  return { start, end, t: start }
}

const reducedMotion = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches

export function Timeline({ lanes, selection, callerFn, onSelect }: Props) {
  const extent = Math.max(1, ...lanes.map((l) => Math.max(l.trace.endNs, 1)))
  // Open on the selected function's occurrences in every lane, with the playhead just before them.
  const [initial] = useState(() => focusRange(lanes, selection.fn, extent))
  const [view, setView] = useState({ start: initial.start, end: initial.end })
  const [t, setT] = useState(initial.t)
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(() => defaultSpeed(extent))
  const [activeSide, setActiveSide] = useState<Side>(lanes[lanes.length - 1]?.side ?? 'baseline')
  const [size, setSize] = useState({ w: 800, h: 300 })
  const [hover, setHover] = useState<string>('')
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const wrapRef = useRef<HTMLDivElement>(null)
  const tRef = useRef(initial.t) // playhead; written only by seek() and the playback loop
  const viewRef = useRef(view)
  useLayoutEffect(() => {
    viewRef.current = view
  }, [view])

  const activeLane = lanes.find((l) => l.side === activeSide) ?? lanes[0]
  const fnIdx = useCallback(
    (lane: Lane, id: string | null) => (id ? (lane.trace.fnById.get(id) ?? -2) : -2),
    [],
  )

  // Rows per lane and canvas height.
  const rowsPerLane = useMemo(() => lanes.map((l) => l.trace.maxDepth + 1), [lanes])
  const totalRows = rowsPerLane.reduce((a, b) => a + b, 0)
  const rowH = Math.max(3, Math.min(16, Math.floor(360 / Math.max(totalRows, 1))))
  const height = RULER_H + lanes.length * (HEAD_H + LANE_GAP) + totalRows * rowH + 6

  // Resize handling.
  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const ro = new ResizeObserver(([entry]) => {
      setSize({ w: Math.max(200, Math.floor(entry.contentRect.width)), h: height })
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [height])

  const laneTop = useCallback(
    (k: number) => {
      let y = RULER_H
      for (let j = 0; j < k; j++) y += HEAD_H + rowsPerLane[j] * rowH + LANE_GAP
      return y
    },
    [rowsPerLane, rowH],
  )

  const draw = useCallback(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const dpr = window.devicePixelRatio || 1
    const w = size.w
    const h = height
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr)
      canvas.height = Math.round(h * dpr)
    }
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    const css = getComputedStyle(canvas)
    const color = (name: string, fallback: string) => css.getPropertyValue(name).trim() || fallback
    const C = {
      bg: color('--tl-bg', '#15171c'),
      grid: color('--tl-grid', '#2a2e37'),
      text: color('--text', '#e6e8eb'),
      muted: color('--muted', '#9aa3ad'),
      baseline: color('--baseline', '#4fb6a8'),
      modified: color('--modified', '#a58cf0'),
      select: color('--select', '#f4f1de'),
      exception: color('--status-exception', '#ff6b6b'),
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, w, h)
    ctx.fillStyle = C.bg
    ctx.fillRect(0, 0, w, h)
    const v = viewRef.current
    const span = Math.max(v.end - v.start, MIN_SPAN)
    const x = (ns: number) => ((ns - v.start) / span) * w
    const nsPerPx = span / w
    const now = tRef.current

    // Ruler
    ctx.font = '11px ui-monospace, "Cascadia Code", Menlo, Consolas, monospace'
    ctx.textBaseline = 'middle'
    const step = rulerStep(span, w / 110)
    const first = Math.ceil(v.start / step) * step
    for (let s = first; s <= v.end; s += step) {
      const px = Math.round(x(s)) + 0.5
      ctx.strokeStyle = C.grid
      ctx.beginPath()
      ctx.moveTo(px, RULER_H - 6)
      ctx.lineTo(px, h)
      ctx.stroke()
      ctx.fillStyle = C.muted
      ctx.fillText(formatNs(s), px + 3, RULER_H / 2)
    }

    lanes.forEach((lane, k) => {
      const tr = lane.trace
      const top = laneTop(k)
      const laneColor = lane.side === 'baseline' ? C.baseline : C.modified
      const sel = fnIdx(lane, selection.fn)
      const caller = fnIdx(lane, callerFn)
      ctx.fillStyle = C.text
      ctx.fillText(`${SIDE_GLYPH[lane.side]} ${lane.label}`, 6, top + HEAD_H / 2)
      const rowsTop = top + HEAD_H
      const lanePx = rowsPerLane[k] * rowH
      // After the end of this recording.
      if (tr.endNs < v.end) {
        const ex = Math.max(0, x(tr.endNs))
        ctx.fillStyle = 'rgba(255,255,255,0.04)'
        ctx.fillRect(ex, rowsTop, w - ex, lanePx)
        ctx.fillStyle = C.muted
        const msg = `run ended at ${formatNs(tr.endNs)}`
        if (w - ex > ctx.measureText(msg).width + 12) ctx.fillText(msg, ex + 6, rowsTop + Math.min(lanePx / 2, 10))
      }
      if (tr.n === 0) {
        ctx.fillStyle = C.muted
        ctx.fillText('no segments were recorded', 8, rowsTop + 10)
        return
      }
      const stack = new Set(stackAt(tr, now))
      for (let d = 0; d <= tr.maxDepth; d++) {
        const y = rowsTop + d * rowH
        const items = rowItems(tr, d, v.start, v.end, nsPerPx, sel >= 0 ? (i) => tr.fn[i] === sel : undefined)
        for (const it of items) {
          const x0 = x(it.start)
          const x1 = Math.max(x(it.end), x0 + 1)
          const started = it.start <= now
          const isSel = it.fn === sel || it.highlighted
          const isCaller = !isSel && caller >= 0 && it.fn === caller
          const hBar = Math.max(1, rowH - 2)
          if (!started) {
            ctx.strokeStyle = isSel ? C.select : laneColor
            ctx.globalAlpha = isSel ? 0.7 : 0.35
            ctx.strokeRect(x0 + 0.5, y + 0.5, Math.max(x1 - x0 - 1, 0.5), hBar - 1)
            ctx.globalAlpha = 1
            continue
          }
          ctx.fillStyle = isSel ? C.select : laneColor
          ctx.globalAlpha = isSel ? 1 : isCaller ? 0.95 : it.count > 1 ? 0.75 : 0.55 + 0.25 * (d % 2)
          ctx.fillRect(x0, y, x1 - x0, hBar)
          ctx.globalAlpha = 1
          if (isCaller && x1 - x0 > 3) {
            // Caller: diagonal hatching (shape, not only color).
            ctx.save()
            ctx.beginPath()
            ctx.rect(x0, y, x1 - x0, hBar)
            ctx.clip()
            ctx.strokeStyle = C.select
            ctx.globalAlpha = 0.55
            for (let hx = x0 - hBar; hx < x1; hx += 5) {
              ctx.beginPath()
              ctx.moveTo(hx, y + hBar)
              ctx.lineTo(hx + hBar, y)
              ctx.stroke()
            }
            ctx.restore()
          }
          if (it.count === 1 && stack.has(it.first)) {
            ctx.strokeStyle = C.text
            ctx.lineWidth = 1.5
            ctx.strokeRect(x0 + 0.75, y + 0.75, Math.max(x1 - x0 - 1.5, 0.5), hBar - 1.5)
            ctx.lineWidth = 1
          }
          if (it.count === 1 && rowH >= 8) {
            const status = STATUSES[it.status]
            if (status === 'exception') {
              ctx.fillStyle = C.exception
              ctx.beginPath()
              ctx.moveTo(x1, y)
              ctx.lineTo(x1, y + hBar)
              ctx.lineTo(x1 - Math.min(6, x1 - x0), y + hBar / 2)
              ctx.fill()
            } else if (status === 'unclosed') {
              ctx.setLineDash([2, 2])
              ctx.strokeStyle = C.text
              ctx.beginPath()
              ctx.moveTo(x1 - 0.5, y)
              ctx.lineTo(x1 - 0.5, y + hBar)
              ctx.stroke()
              ctx.setLineDash([])
            }
          }
          const wpx = x1 - x0
          if (rowH >= 12 && wpx > 44) {
            ctx.fillStyle = isSel ? '#111' : '#0d0f13'
            const label = it.count > 1 ? `×${it.count}` : splitId(tr.functions[it.fn].id).name
            ctx.save()
            ctx.beginPath()
            ctx.rect(x0 + 2, y, wpx - 4, hBar)
            ctx.clip()
            ctx.fillText(label, Math.max(x0, 0) + 4, y + hBar / 2)
            ctx.restore()
          } else if (it.count > 1 && rowH >= 12 && wpx > 18) {
            ctx.fillStyle = '#0d0f13'
            ctx.fillText(`×${it.count}`, x0 + 2, y + (rowH - 2) / 2)
          }
        }
      }
      // Selected invocation outline.
      const inv = selection.inv
      if (inv && inv.side === lane.side && inv.index < tr.n) {
        const i = inv.index
        const x0 = x(tr.start[i])
        const x1 = Math.max(x(tr.start[i] + tr.dur[i]), x0 + 2)
        const y = rowsTop + tr.depth[i] * rowH
        ctx.strokeStyle = C.select
        ctx.lineWidth = 2
        ctx.strokeRect(x0 - 1, y - 1, x1 - x0 + 2, rowH)
        ctx.lineWidth = 1
      }
    })

    // Playhead
    if (now >= v.start && now <= v.end) {
      const px = Math.round(x(now)) + 0.5
      ctx.strokeStyle = C.select
      ctx.beginPath()
      ctx.moveTo(px, RULER_H - 4)
      ctx.lineTo(px, h)
      ctx.stroke()
      ctx.fillStyle = C.select
      ctx.beginPath()
      ctx.moveTo(px - 5, RULER_H - 10)
      ctx.lineTo(px + 5, RULER_H - 10)
      ctx.lineTo(px, RULER_H - 3)
      ctx.fill()
    }
  }, [lanes, selection, callerFn, size.w, height, laneTop, rowsPerLane, rowH, fnIdx])

  useEffect(() => {
    draw()
  }, [draw, view, t])

  // Playback loop: advances recorded time by wall time × speed factor.
  useEffect(() => {
    if (!playing) return
    let raf = 0
    let last = performance.now()
    let lastUi = last
    const factor = SPEEDS[speed].factor
    const follow = !reducedMotion() // with reduced motion the view never moves by itself
    const tick = (now: number) => {
      const dt = now - last
      last = now
      let next = tRef.current + dt * 1e6 * factor
      const done = next >= extent
      if (done) next = extent
      tRef.current = next
      // Keep the playhead in view when zoomed in.
      const v = viewRef.current
      if (follow && (next > v.end || next < v.start)) {
        const span = v.end - v.start
        const start = Math.min(Math.max(0, next - span * 0.1), Math.max(0, extent - span))
        viewRef.current = { start, end: start + span }
        setView(viewRef.current)
      }
      draw()
      if (done || now - lastUi > 120) {
        lastUi = now
        setT(next)
      }
      if (done) setPlaying(false)
      else raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    const onHide = () => {
      if (document.hidden) {
        setT(tRef.current)
        setPlaying(false)
      }
    }
    document.addEventListener('visibilitychange', onHide)
    return () => {
      cancelAnimationFrame(raf)
      document.removeEventListener('visibilitychange', onHide)
    }
  }, [playing, speed, extent, draw])

  const seek = useCallback(
    (ns: number) => {
      const v = Math.min(Math.max(0, ns), extent)
      tRef.current = v
      setT(v)
    },
    [extent],
  )

  const zoomAt = useCallback(
    (factor: number, centerNs?: number) => {
      const v = viewRef.current
      const c = centerNs ?? (v.start + v.end) / 2
      const span = Math.min(Math.max((v.end - v.start) * factor, MIN_SPAN), extent)
      let start = c - (c - v.start) * (span / (v.end - v.start))
      start = Math.min(Math.max(0, start), extent - span)
      setView({ start, end: start + span })
    },
    [extent],
  )

  const pan = useCallback(
    (fraction: number) => {
      const v = viewRef.current
      const span = v.end - v.start
      const start = Math.min(Math.max(0, v.start + span * fraction), Math.max(0, extent - span))
      setView({ start, end: start + span })
    },
    [extent],
  )

  const fit = useCallback(() => setView({ start: 0, end: extent }), [extent])

  const showRange = useCallback(
    (s: number, e: number) => {
      const pad = Math.max((e - s) * 1.5, MIN_SPAN)
      const start = Math.max(0, s - pad)
      setView({ start, end: Math.min(extent, Math.max(e + pad, start + MIN_SPAN)) })
    },
    [extent],
  )

  const selectInv = useCallback(
    (side: Side, i: number, opts: { seekTo?: boolean; reveal?: boolean } = {}) => {
      const lane = lanes.find((l) => l.side === side)
      if (!lane) return
      const tr = lane.trace
      onSelect({ inv: { side, index: i }, group: null, fn: tr.functions[tr.fn[i]].id })
      if (opts.seekTo) seek(tr.start[i])
      if (opts.reveal) {
        const v = viewRef.current
        const s = tr.start[i]
        const e = s + tr.dur[i]
        if (s < v.start || e > v.end) {
          const span = v.end - v.start
          const start = Math.min(Math.max(0, s - span * 0.3), Math.max(0, extent - span))
          setView({ start, end: start + span })
        }
      }
    },
    [lanes, onSelect, seek, extent],
  )

  const step = useCallback(
    (dir: 1 | -1) => {
      const lane = activeLane
      if (!lane) return
      const f = fnIdx(lane, selection.fn)
      const cur = selection.inv && selection.inv.side === lane.side ? lane.trace.start[selection.inv.index] : tRef.current
      if (f >= 0) {
        const next = stepOccurrence(lane.trace, f, cur, dir)
        if (next !== null) selectInv(lane.side, next, { seekTo: true, reveal: true })
        return
      }
      // No function selected: step through segment starts.
      const k = segmentsStartedBy(lane.trace, tRef.current)
      const target = dir === 1 ? k : Math.max(0, k - 2)
      if (target < lane.trace.n) selectInv(lane.side, target, { seekTo: true, reveal: true })
    },
    [activeLane, fnIdx, selection, selectInv],
  )

  // Native wheel listener (non-passive) for zoom and pan.
  useEffect(() => {
    const el = canvasRef.current
    if (!el) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      const rect = el.getBoundingClientRect()
      const v = viewRef.current
      if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
        pan(((e.shiftKey ? e.deltaY : e.deltaX) / rect.width) * 1.5)
      } else {
        const center = v.start + ((e.clientX - rect.left) / rect.width) * (v.end - v.start)
        zoomAt(Math.exp(e.deltaY * 0.0015), center)
      }
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [pan, zoomAt])

  const locate = (clientX: number, clientY: number) => {
    const el = canvasRef.current!
    const rect = el.getBoundingClientRect()
    const px = clientX - rect.left
    const py = clientY - rect.top
    const v = viewRef.current
    const ns = v.start + (px / rect.width) * (v.end - v.start)
    for (let k = 0; k < lanes.length; k++) {
      const rowsTop = laneTop(k) + HEAD_H
      const d = Math.floor((py - rowsTop) / rowH)
      if (py >= rowsTop && d >= 0 && d < rowsPerLane[k]) {
        const tol = ((v.end - v.start) / rect.width) * 2
        return { lane: lanes[k], hits: hitTest(lanes[k].trace, d, ns, tol, 500), ns }
      }
    }
    return { lane: null, hits: [] as number[], ns }
  }

  const drag = useRef<{ x: number; view: { start: number; end: number }; moved: boolean } | null>(null)
  const onPointerDown = (e: React.PointerEvent) => {
    drag.current = { x: e.clientX, view: viewRef.current, moved: false }
    ;(e.target as Element).setPointerCapture(e.pointerId)
  }
  const onPointerMove = (e: React.PointerEvent) => {
    const dr = drag.current
    if (dr) {
      const dx = e.clientX - dr.x
      if (Math.abs(dx) > 3) dr.moved = true
      if (dr.moved) {
        const rect = canvasRef.current!.getBoundingClientRect()
        const span = dr.view.end - dr.view.start
        const start = Math.min(Math.max(0, dr.view.start - (dx / rect.width) * span), Math.max(0, extent - span))
        setView({ start, end: start + span })
      }
      return
    }
    const { lane, hits } = locate(e.clientX, e.clientY)
    if (!lane || hits.length === 0) setHover('')
    else {
      const tr = lane.trace
      const name = tr.functions[tr.fn[hits[0]]].id
      setHover(
        hits.length === 1
          ? `${SIDE_GLYPH[lane.side]} ${name} · ${formatNs(tr.dur[hits[0]])}`
          : `${SIDE_GLYPH[lane.side]} ${formatCount(hits.length)} segments here (first: ${name})`,
      )
    }
  }
  const onPointerUp = (e: React.PointerEvent) => {
    const dr = drag.current
    drag.current = null
    if (dr?.moved) return
    const { lane, hits } = locate(e.clientX, e.clientY)
    if (!lane || hits.length === 0) {
      onSelect({ inv: null, group: null })
      return
    }
    setActiveSide(lane.side)
    if (hits.length === 1) selectInv(lane.side, hits[0])
    else {
      const tr = lane.trace
      const fns = new Set(hits.map((i) => tr.fn[i]))
      onSelect({
        inv: { side: lane.side, index: hits[0] },
        group: { side: lane.side, indices: hits },
        fn: fns.size === 1 ? tr.functions[tr.fn[hits[0]]].id : selection.fn,
      })
    }
  }

  const onKeyDown = (e: React.KeyboardEvent) => {
    const keys: Record<string, () => void> = {
      ArrowLeft: () => pan(-0.15),
      ArrowRight: () => pan(0.15),
      '+': () => zoomAt(0.6),
      '=': () => zoomAt(0.6),
      '-': () => zoomAt(1 / 0.6),
      '0': fit,
      Home: () => seek(0),
      End: () => seek(extent),
      ' ': () => setPlaying((p) => !p),
      n: () => step(1),
      p: () => step(-1),
    }
    const fn = keys[e.key]
    if (fn) {
      e.preventDefault()
      fn()
    }
  }

  const togglePlay = () => {
    if (!playing && tRef.current >= extent) seek(0)
    setPlaying((p) => !p)
  }

  const zoomToSelection = () => {
    if (selection.inv) {
      const lane = lanes.find((l) => l.side === selection.inv!.side)
      if (lane) {
        const i = selection.inv.index
        showRange(lane.trace.start[i], lane.trace.start[i] + lane.trace.dur[i])
        return
      }
    }
    const f = activeLane ? fnIdx(activeLane, selection.fn) : -2
    if (activeLane && f >= 0 && activeLane.trace.byFn[f].length) {
      const list = activeLane.trace.byFn[f]
      const a = list[0]
      const b = list[list.length - 1]
      showRange(activeLane.trace.start[a], activeLane.trace.start[b] + activeLane.trace.dur[b])
    }
  }

  const scrubMax = 1000
  const occurrence = useMemo(() => {
    if (!activeLane) return null
    const f = fnIdx(activeLane, selection.fn)
    if (f < 0) return null
    const total = activeLane.trace.byFn[f].length
    const inv = selection.inv && selection.inv.side === activeLane.side ? selection.inv.index : null
    const k = inv !== null && activeLane.trace.fn[inv] === f ? occurrenceNumber(activeLane.trace, inv) : null
    return { total, k }
  }, [activeLane, selection, fnIdx])

  const fnList = useMemo(() => {
    const ids = new Set<string>()
    for (const l of lanes) for (const f of l.trace.functions) ids.add(f.id)
    return [...ids].sort()
  }, [lanes])

  return (
    <div className="timeline">
      <div className="tl-notes">
        <span className="replay-label">
          Replay of recorded timings · <strong>{SPEEDS[speed].label}</strong> · lanes aligned at each run&apos;s own start
        </span>
        {lanes.map((l) =>
          l.trace.meta.truncated ? (
            <span key={l.side} className="tag tag-warn">
              {SIDE_GLYPH[l.side]} shows the first {formatCount(l.trace.n)} segments; {formatCount(l.trace.meta.droppedInvocations)} later
              ones were not stored (counts include them)
            </span>
          ) : null,
        )}
      </div>

      <div className="tl-controls" role="toolbar" aria-label="Replay controls">
        <button type="button" onClick={togglePlay} aria-pressed={playing} className="primary">
          {playing ? '❚❚ Pause' : '▶ Play'}
        </button>
        <button type="button" onClick={() => { seek(0); setPlaying(true) }}>
          ⟲ Restart
        </button>
        <button type="button" onClick={() => step(-1)} aria-label="Previous occurrence or segment">
          ◀ Prev
        </button>
        <button type="button" onClick={() => step(1)} aria-label="Next occurrence or segment">
          Next ▶
        </button>
        <label className="scrub">
          <span className="sr-only">Playhead position</span>
          <input
            type="range"
            min={0}
            max={scrubMax}
            value={Math.round((t / extent) * scrubMax)}
            aria-valuetext={`${formatNs(t)} of ${formatNs(extent)}`}
            onChange={(e) => {
              setPlaying(false)
              seek((Number(e.target.value) / scrubMax) * extent)
            }}
          />
        </label>
        <output className="num time">
          {formatNs(t)} / {formatNs(extent)}
        </output>
        <label>
          <span className="sr-only">Replay speed</span>
          <select value={speed} onChange={(e) => setSpeed(Number(e.target.value))}>
            {SPEEDS.map((s, i) => (
              <option key={s.label} value={i}>
                {s.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div className="tl-controls" role="toolbar" aria-label="Zoom and navigation">
        <button type="button" onClick={() => zoomAt(0.6)} aria-label="Zoom in">
          +
        </button>
        <button type="button" onClick={() => zoomAt(1 / 0.6)} aria-label="Zoom out">
          −
        </button>
        <button type="button" onClick={fit}>
          Fit
        </button>
        <button type="button" onClick={zoomToSelection} disabled={!selection.inv && !selection.fn}>
          Zoom to selection
        </button>
        <label className="search">
          <span className="sr-only">Find a function</span>
          <input
            list="tl-functions"
            placeholder="Find function…"
            defaultValue=""
            onChange={(e) => {
              const id = e.target.value
              if (fnList.includes(id)) onSelect({ fn: id, inv: null, group: null })
            }}
          />
          <datalist id="tl-functions">
            {fnList.slice(0, 2000).map((id) => (
              <option key={id} value={id} />
            ))}
          </datalist>
        </label>
        {lanes.length > 1 && (
          <fieldset className="lane-pick">
            <legend className="sr-only">Lane for next/previous</legend>
            {lanes.map((l) => (
              <label key={l.side}>
                <input type="radio" name="lane" checked={activeSide === l.side} onChange={() => setActiveSide(l.side)} />
                <SideTag side={l.side} />
              </label>
            ))}
          </fieldset>
        )}
        {occurrence && (
          <span className="num occ">
            {occurrence.k ? `occurrence ${occurrence.k} of ${formatCount(occurrence.total)}` : `${formatCount(occurrence.total)} occurrences`} in{' '}
            {activeSide}
          </span>
        )}
      </div>

      <div
        ref={wrapRef}
        className="tl-canvas-wrap"
        tabIndex={0}
        role="application"
        aria-label="Timeline. Arrow keys pan, plus and minus zoom, 0 fits, space plays or pauses, N and P step through occurrences. A text version follows below."
        onKeyDown={onKeyDown}
      >
        <canvas
          ref={canvasRef}
          style={{ width: `${size.w}px`, height: `${height}px` }}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerLeave={() => setHover('')}
        />
      </div>
      <p className="tl-hover num" aria-hidden="true">
        {hover || 'Hover a segment; click to inspect. Drag to pan, scroll to zoom.'}
      </p>
      <div className="tl-legend" aria-hidden="true">
        <span><i className="sw sw-select" /> selected function</span>
        <span><i className="sw sw-caller" /> its caller</span>
        <span><i className="sw sw-outline" /> not yet reached in replay</span>
        <span><i className="sw sw-exc" /> exited with exception</span>
        <span><i className="sw sw-stack" /> active at playhead</span>
      </div>

      <TextInspection lanes={lanes} t={t} playing={playing} selection={selection} onPick={(side, i) => selectInv(side, i, { seekTo: true, reveal: true })} />
    </div>
  )
}

function TextInspection({
  lanes,
  t,
  playing,
  selection,
  onPick,
}: {
  lanes: Lane[]
  t: number
  playing: boolean
  selection: Selection
  onPick: (side: Side, i: number) => void
}) {
  const [offset, setOffset] = useState<Record<string, number>>({})
  return (
    <section className="tl-text" aria-label="Timeline as text">
      <h3>
        At {formatNs(t)} <span className="muted">(recorded time)</span>
      </h3>
      <ul aria-live={playing ? 'off' : 'polite'}>
        {lanes.map((l) => {
          const tr = l.trace
          const stack = stackAt(tr, t)
          return (
            <li key={l.side}>
              <SideTag side={l.side}>{l.label}</SideTag>{' '}
              {tr.n === 0
                ? 'no segments recorded'
                : t > tr.endNs
                  ? `finished at ${formatNs(tr.endNs)}`
                  : stack.length === 0
                    ? 'between calls'
                    : stack.map((i, k) => (
                        <span key={i}>
                          {k > 0 && <span aria-hidden="true"> › </span>}
                          <button type="button" className="link" onClick={() => onPick(l.side, i)}>
                            {splitId(tr.functions[tr.fn[i]].id).name}
                          </button>
                        </span>
                      ))}
            </li>
          )
        })}
      </ul>
      {selection.fn &&
        lanes.map((l) => {
          const f = l.trace.fnById.get(selection.fn!)
          const list = f === undefined ? null : l.trace.byFn[f]
          const start = offset[l.side] ?? 0
          return (
            <div key={l.side} className="occ-list">
              <h4>
                <SideTag side={l.side} /> occurrences of <FnName id={selection.fn!} />
              </h4>
              {!list ? (
                <p className="muted">Not executed in this recording.</p>
              ) : list.length === 0 ? (
                <p className="muted">No recorded segments (only aggregate counts exist).</p>
              ) : (
                <>
                  <table className="mini">
                    <thead>
                      <tr>
                        <th scope="col">#</th>
                        <th scope="col">start</th>
                        <th scope="col">duration</th>
                        <th scope="col">entry → exit</th>
                        <th scope="col">caller</th>
                      </tr>
                    </thead>
                    <tbody>
                      {Array.from(list.subarray(start, start + 25)).map((i, k) => {
                        const tr = l.trace
                        const parent = tr.parent[i]
                        const active = selection.inv?.side === l.side && selection.inv.index === i
                        return (
                          <tr key={i} className={active ? 'row-hl' : ''}>
                            <td className="num">
                              <button type="button" className="link" onClick={() => onPick(l.side, i)} aria-label={`Select occurrence ${start + k + 1}`}>
                                {start + k + 1}
                              </button>
                            </td>
                            <td className="num">{formatNs(tr.start[i])}</td>
                            <td className="num">{formatNs(tr.dur[i])}</td>
                            <td>
                              {ENTRIES[tr.entry[i]]} → {STATUSES[tr.status[i]]}
                            </td>
                            <td>{parent >= 0 ? splitId(tr.functions[tr.fn[parent]].id).name : 'program entry'}</td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                  {list.length > 25 && (
                    <div className="pager">
                      <button type="button" disabled={start === 0} onClick={() => setOffset({ ...offset, [l.side]: Math.max(0, start - 25) })}>
                        Earlier
                      </button>
                      <span className="num">
                        {start + 1}–{Math.min(start + 25, list.length)} of {formatCount(list.length)}
                      </span>
                      <button
                        type="button"
                        disabled={start + 25 >= list.length}
                        onClick={() => setOffset({ ...offset, [l.side]: start + 25 })}
                      >
                        Later
                      </button>
                    </div>
                  )}
                </>
              )}
            </div>
          )
        })}
    </section>
  )
}

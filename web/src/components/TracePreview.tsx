import { useEffect, useRef } from 'react'

type Point = readonly [number, number]
type Signal = { points: readonly Point[]; color: string; phase: number }

const origin: Point = [0.08, 0.5]
const split: Point = [0.33, 0.5]
const travel = 3100

const signals: Signal[] = [
  { points: [origin, split], color: '#d1ffec', phase: 0 },
  { points: [split, [.51, .25], [.76, .25], [.91, .16]], color: '#9bf6ba', phase: .19 },
  ...[.41, .51, .61, .71, .81, .91].map((y, index): Signal => ({
    points: [split, [.57 + .025 * (index % 3), y], [.74 + .035 * (index % 3), y], [.91, y]],
    color: index % 2 ? '#70baff' : '#59eddb',
    phase: .22 + index * .065,
  })),
]

function drawSignal(ctx: CanvasRenderingContext2D, { points, color, phase }: Signal, width: number, height: number, time: number) {
  const positions = points.map(([x, y]) => [x * width, y * height] as const)
  const lengths = positions.slice(1).map(([x, y], index) => Math.hypot(x - positions[index][0], y - positions[index][1]))
  const length = lengths.reduce((sum, value) => sum + value, 0)

  ctx.beginPath()
  ctx.moveTo(...positions[0])
  for (const point of positions.slice(1)) ctx.lineTo(...point)
  ctx.lineWidth = 1.25
  ctx.strokeStyle = color + '53'
  ctx.stroke()

  const progress = (time - phase) / .48
  if (progress > 0 && progress < 1) {
    const head = progress * length
    const tail = Math.min(52, head)
    ctx.save()
    ctx.strokeStyle = color
    ctx.shadowColor = color
    ctx.shadowBlur = 12
    ctx.setLineDash([tail, length + 52])
    ctx.lineDashOffset = tail - head
    ctx.stroke()
    ctx.restore()
  }

  const end = positions[positions.length - 1]
  ctx.beginPath()
  ctx.arc(...end, 2.5, 0, Math.PI * 2)
  ctx.fillStyle = color
  ctx.fill()
}

export function TracePreview() {
  const graphic = useRef<HTMLCanvasElement>(null)
  const replay = useRef<(() => void) | null>(null)

  useEffect(() => {
    const canvas = graphic.current
    const ctx = canvas?.getContext('2d')
    if (!canvas || !ctx) return

    const reduced = matchMedia('(prefers-reduced-motion: reduce)')
    let frame = 0
    let animationStart: number | undefined

    function paint(time: number) {
      if (!canvas || !ctx) return
      const { clientWidth: width, clientHeight: height } = canvas
      const scale = Math.min(devicePixelRatio || 1, 2)
      if (canvas.width !== Math.round(width * scale) || canvas.height !== Math.round(height * scale)) {
        canvas.width = Math.round(width * scale)
        canvas.height = Math.round(height * scale)
      }
      ctx.setTransform(scale, 0, 0, scale, 0, 0)
      ctx.clearRect(0, 0, width, height)
      ctx.lineJoin = 'round'
      ctx.lineCap = 'round'
      for (const signal of signals) drawSignal(ctx, signal, width, height, time)
    }

    function animate(now: number) {
      animationStart ??= now
      const elapsed = now - animationStart
      if (elapsed < travel) {
        paint(elapsed / travel)
        frame = requestAnimationFrame(animate)
      } else {
        paint(2)
        frame = 0
      }
    }

    function play() {
      cancelAnimationFrame(frame)
      frame = 0
      animationStart = undefined
      paint(2)
      if (!reduced.matches) frame = requestAnimationFrame(animate)
    }

    const observer = new ResizeObserver(() => { if (!frame) paint(2) })
    observer.observe(canvas)
    reduced.addEventListener('change', play)
    replay.current = play
    play()
    return () => {
      cancelAnimationFrame(frame)
      reduced.removeEventListener('change', play)
      observer.disconnect()
    }
  }, [])

  return (
    <div className="trace-preview">
      <div className="trace-preview-heading">
        <span className="trace-preview-name"><span aria-hidden="true">⌁</span> Orders example</span>
        <button className="trace-replay" type="button" onClick={() => replay.current?.()} aria-label="Replay preview animation">↻</button>
      </div>
      <div className="trace-diagram">
        <canvas ref={graphic} aria-hidden="true" />
        <div className="trace-point trace-point-start" aria-hidden="true">run</div>
        <div className="trace-point trace-point-split" aria-hidden="true" />
      </div>
      <div className="trace-preview-results">
        <div><span><i /> Before</span><strong>2</strong></div>
        <div><span><i /> After</span><strong>81</strong></div>
        <p>Database queries<br /><span>Same report</span></p>
      </div>
    </div>
  )
}

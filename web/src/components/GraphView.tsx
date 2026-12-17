import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Background,
  Controls,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  type Edge,
  type Node,
} from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import type { Comparison } from '../model/comparison'
import { buildGraph, DEFAULT_GRAPH_OPTIONS, type View } from '../model/graph'
import { splitId } from '../model/format'

interface Props {
  cmp: Comparison
  selectedFn: string | null
  onSelectFn: (fn: string) => void
}

export function GraphView(props: Props) {
  return (
    <ReactFlowProvider>
      <GraphInner {...props} />
    </ReactFlowProvider>
  )
}

const COL_W = 340
const ROW_H = 74

function GraphInner({ cmp, selectedFn, onSelectFn }: Props) {
  const [view, setView] = useState<View>('comparison')
  const [hops, setHops] = useState(2)
  const [showAll, setShowAll] = useState(false)
  const wrap = useRef<HTMLDivElement>(null)
  const flow = useReactFlow()
  const total = cmp.functions.length
  const canShowAll = total <= 300

  const graph = useMemo(
    () =>
      buildGraph(cmp, {
        ...DEFAULT_GRAPH_OPTIONS,
        view,
        focus: selectedFn,
        hops,
        maxNodes: showAll && canShowAll ? 300 : DEFAULT_GRAPH_OPTIONS.maxNodes,
        fullUpTo: showAll && canShowAll ? 300 : DEFAULT_GRAPH_OPTIONS.fullUpTo,
      }),
    [cmp, view, selectedFn, hops, showAll, canShowAll],
  )

  const nodes: Node[] = useMemo(
    () =>
      graph.nodes.map((n) => {
        const b = n.data.baseline?.calls
        const m = n.data.modified?.calls
        const { path, name } = splitId(n.id)
        return {
          id: n.id,
          position: { x: n.column * COL_W, y: n.row * ROW_H },
          sourcePosition: Position.Right,
          targetPosition: Position.Left,
          className: `gnode tone-${n.tone}${n.id === selectedFn ? ' gnode-selected' : ''}${n.inconclusive ? ' gnode-inconclusive' : ''}`,
          ariaLabel: `${n.id}, ${n.tone}, calls ${b ?? 'none'} to ${m ?? 'none'}`,
          data: {
            label: (
              <div className="gnode-body">
                <div className="gnode-name" title={n.id}>
                  {name}
                </div>
                <div className="gnode-path">{path}</div>
                <div className="gnode-meta num">
                  {b ?? '–'} → {m ?? '–'} calls
                  {n.worst && <span className={`sev-dot sev-${n.worst}`}> {n.worst}</span>}
                  {n.recursive && <span className="tag"> ↻ recursive</span>}
                  {n.unreachable && <span className="tag"> not reached from entry</span>}
                </div>
              </div>
            ),
          },
        }
      }),
    [graph, selectedFn],
  )
  const edges: Edge[] = useMemo(
    () =>
      graph.edges.map((e) => ({
        id: e.id,
        source: e.source,
        target: e.target,
        label: view === 'comparison' ? `${e.baseline} → ${e.modified}` : String(view === 'baseline' ? e.baseline : e.modified),
        className: `gedge gedge-${e.status}`,
        type: 'smoothstep',
        animated: false,
        style: e.status === 'removed' ? { strokeDasharray: '4 4' } : undefined,
      })),
    [graph, view],
  )

  // Fit when the node set or the container size changes.
  useEffect(() => {
    const id = requestAnimationFrame(() => flow.fitView({ padding: 0.15, duration: 0 }))
    return () => cancelAnimationFrame(id)
  }, [graph, flow])
  useEffect(() => {
    const el = wrap.current
    if (!el) return
    const ro = new ResizeObserver(() => flow.fitView({ padding: 0.15, duration: 0 }))
    ro.observe(el)
    return () => ro.disconnect()
  }, [flow])

  return (
    <div className="graph">
      <div className="graph-controls" role="toolbar" aria-label="Call graph options">
        <label>
          View{' '}
          <select value={view} onChange={(e) => setView(e.target.value as View)}>
            <option value="comparison">both runs</option>
            <option value="baseline">baseline only</option>
            <option value="modified">modified only</option>
          </select>
        </label>
        <label>
          Neighborhood{' '}
          <select value={hops} onChange={(e) => setHops(Number(e.target.value))}>
            <option value={1}>1 call away</option>
            <option value={2}>2 calls away</option>
            <option value={3}>3 calls away</option>
          </select>
        </label>
        {canShowAll && total > DEFAULT_GRAPH_OPTIONS.fullUpTo && (
          <label>
            <input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} /> show all {total}
          </label>
        )}
        <span className="muted small" aria-live="polite">
          {graph.mode === 'full'
            ? `All ${graph.total.nodes} functions and ${graph.total.edges} call paths.`
            : `${graph.nodes.length} of ${graph.total.nodes} functions around ${selectedFn ? splitId(selectedFn).name : 'the entry'}; ${graph.hidden.nodes} functions and ${graph.hidden.edges} call paths hidden.`}
        </span>
      </div>
      <div className="graph-canvas" ref={wrap}>
        <ReactFlow
          nodes={nodes}
          edges={edges}
          onNodeClick={(_, n) => onSelectFn(n.id)}
          nodesDraggable={false}
          nodesConnectable={false}
          minZoom={0.15}
          fitView
        >
          <Background gap={24} />
          <Controls showInteractive={false} />
        </ReactFlow>
      </div>
      <p className="muted small">
        Edge labels show calls baseline → modified. Dashed edges exist only in the baseline. Columns follow the shortest
        call distance from the program entry.
      </p>
    </div>
  )
}

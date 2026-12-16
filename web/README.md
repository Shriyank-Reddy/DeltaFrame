# DeltaFrame web viewer (minimal vertical slice)

A static React + TypeScript viewer for comparison files produced by
`deltaframe compare ... --out comparison.json`.

- **Overview**: verdict, call/depth/function/edge deltas, run summaries, caveats, top findings.
- **Graph explorer**: React Flow call graph laid out by call distance from the entry point;
  baseline / modified / comparison views; search; click a function to see its recorded
  call counts, timings and findings. Red = function with a regression finding, green =
  improvement, blue = added, dashed grey = removed.
- **Findings**: every finding with its evidence and the rule that produced it.
- **Import**: load a local `comparison.json`. It is parsed and validated in the browser and
  never uploaded.

The bundled demos are the real artifacts in `../examples/artifacts`, copied into
`public/demo/` by `npm run sync-demo` (runs automatically before `dev` and `build`).

```bash
npm ci
npm run dev        # http://localhost:5173
npm test           # vitest (uses the real orders artifact)
npm run build      # static site in dist/
```

Not implemented yet: timeline/playback view, loading raw traces, Playwright tests.
The viewer only displays files; it never executes code.

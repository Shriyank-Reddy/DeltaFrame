# DeltaFrame web viewer

A static React + TypeScript site. It displays files produced by the `deltaframe` CLI and
never executes code.

- **Welcome**: opens an example, compares two `.py` files as text, or opens recordings.
- **Overview**: the main finding in one headline, call activity, key counts and evidence.
- **Timeline**: both recordings replayed on a shared time ruler.
- **Call graph**: callers and callees around the selected function, with counts from both runs.
- **Findings**: every finding with its evidence and the rule that produced it.

Files are read and validated in the browser tab and are never uploaded.

The bundled examples are the real artifacts in `../examples/artifacts`, copied into
`public/demo/` by `npm run sync-demo` (runs automatically before `dev` and `build`).

```bash
npm ci
npm run dev        # http://localhost:5173
npm test           # unit tests (Vitest)
npm run build      # static site in dist/, for hosting at the site root
npm run e2e        # builds for / and /DeltaFrame/, then runs Playwright against both
```

For `npm run e2e`, install a browser with `npx playwright install chromium`, or set
`PW_CHANNEL=msedge` or `chrome` to use an installed one.

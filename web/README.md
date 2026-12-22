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

## Before a public release

1. In the [Firebase project](https://console.firebase.google.com/project/deltaframe-demo/overview), verify that the project is on Spark and has no linked Cloud Billing account. Keep this project on Spark. Usage beyond a free quota can interrupt the affected service. This viewer needs Hosting and standard Firebase Authentication only.
2. In Authentication, enable Google under Sign-in method and set the project support email. Keep the authorized domains limited to domains used by the project. The app currently accepts `deltaframe-demo.web.app` and `deltaframe-demo.firebaseapp.com`. An alternate hosting domain requires a code and authorization change.
3. Confirm that `/__/firebase/init.json` serves the project's Firebase web configuration on the production hostname. Check the Firebase web API key's API restrictions against the requirements for Authentication and keep unrelated paid APIs off that key. The browser configuration must never contain a service account credential.
4. From `web/`, run `npm ci`, `npm run lint`, `npm test`, and `npm run e2e`. Run `npm run build` and deploy using `firebase deploy --only hosting --project deltaframe-demo` with the project's authorized Firebase CLI account. The Hosting configuration publishes `dist/`. Keep the signed-in OAuth test as a separate production check since the local build has no production auth configuration.
5. In a fresh browser profile on the production URL, test all three examples, Orders replay, Python file comparison and recording import while signed out. Then sign in with a test Google account, save an example, reload, reopen it from history, clear history and sign out. Check that importing files creates no network requests or persistent entries. Confirm the privacy link and Hosting response headers.
6. For a public source release, review the files that will ship, including documentation, identities in Git metadata and bundled example data. Export an allowlisted source snapshot with its license into a fresh repository. Omit private notes and original Git metadata, scan the exported snapshot for credentials and personal data, and test from a fresh clone. Link the public source and installation instructions from the viewer before announcing the release.

Saved history is optional and scoped to the current browser and Google identity. It stores up to 30 deliberately saved summaries with call totals, a date and an optional bundled example ID. It does not store imported files, does not sync across devices and costs no database writes. Signing out is independent of clearing this device's history. Browser storage is not an access control boundary on a shared browser profile.

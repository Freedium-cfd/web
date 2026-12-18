# Freedium E2E smoke tests

Self-contained Playwright specs against production. No changes to
`new-web/package.json` (dependency-free runner).

## Run

```bash
cd e2e
npm install            # installs playwright-core only
node run.mjs           # all specs against https://freedium-mirror.cfd
node run.mjs home      # single spec
BASE_URL=http://localhost:3000 node run.mjs   # against local dev server
CHROME_PATH=/usr/bin/google-chrome node run.mjs
```

## Specs

- `home.spec.mjs` — feed renders, tab filters activate and filter
  (Latest/Trending/This week/Long reads), `Following` stays removed,
  no raw `<iframe>` text leak.
- `article.spec.mjs` — known article with gist embeds renders prose, no
  error card, no `Embedded content` placeholder, gist blocks converted to
  native highlighted code blocks, remaining embeds hydrated.
- `infrastructure.spec.mjs` — cache headers (`max-age=3600` + SWR on
  pages, `immutable` on `/_app/immutable/` bundles), compression sane.

## Notes

- Uses the system chromium (`CHROME_PATH` to override).
- The first-visit support dialog is auto-dismissed via `localStorage`
  init script.
- Origin-down → `home`/`article` specs fail with connection errors;
  `infrastructure` asserts only when responses arrive.

# Cloudflare infrastructure for `woflo.dev/deadlock-skins/`

This directory holds the Cloudflare Workers configuration that serves release zips from R2 without changing
`https://woflo.dev/deadlock-skins/dmm-source.json`, `networkOrigins`, or any `/deadlock-skins/files/<zip>` URL.

## Layout

- `files/` — `deadlock-skins-files` Worker bound to R2 bucket `deadlock-skins` on route
  `woflo.dev/deadlock-skins/files/*`.
  - `src/index.mjs` — zero-dependency handler supporting `GET`, `HEAD`, RFC 9110 `Range` (`206` / `416`),
    explicit `If-Range` handling via `head()` (R2 ignores `Range` when `If-Range` is sent), `If-None-Match` (`304`),
    and immutable caching. Unknown paths return `404` before calling R2.
  - `src/allowed-files.json` — public filename allowlist generated from `skins/*/manifest.json` by
    `python tools/sync_r2.py --write-allowlist` and enforced by `tools/test_sync_r2.py`.
  - `test/worker.test.mjs` — `node --test cloudflare/files/test/worker.test.mjs`.
  - `wrangler.jsonc` — Worker name, route, and R2 binding.

## Keeping R2 and the allowlist in sync

1. Upload and verify any missing release zips in R2 **before** publishing a catalog update:
   ```sh
   python tools/sync_r2.py --upload --check-url https://woflo.dev/deadlock-skins/files
   ```
2. Regenerate the allowlist when a manifest changes:
   ```sh
   python tools/sync_r2.py --write-allowlist
   ```
3. Verify and deploy:
   ```sh
   node --test cloudflare/files/test/worker.test.mjs
   npx wrangler deploy --config cloudflare/files/wrangler.jsonc
   ```

## DNS & rollback notes

- Keep non-HTTP records on `woflo.dev` (`mc`, `mc2`, `mc3`, `hytale`, `mcp`, `*`, and both `_minecraft._tcp.*` `SRV`
  records) set to **DNS only (grey cloud)** permanently.
- Keep SSL/TLS mode set to **Full (strict)**.
- To roll back `/deadlock-skins/files/*` to GitHub Pages, remove the `woflo.dev/deadlock-skins/files/*` route from
  `deadlock-skins-files` in Cloudflare (or from `files/wrangler.jsonc` and redeploy).

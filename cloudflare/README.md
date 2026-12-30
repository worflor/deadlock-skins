# Cloudflare infrastructure for `woflo.dev/deadlock-skins/`

This directory holds the Cloudflare Workers configuration that serves release zips from R2 without changing
`https://woflo.dev/deadlock-skins/dmm-source.json`, `networkOrigins`, or any `/deadlock-skins/files/<zip>` URL.

## Layout

- `files/` — `deadlock-skins-files` Worker bound to R2 bucket `deadlock-skins` on route
  `woflo.dev/deadlock-skins/files/*` (`workers_dev: false` so downloads go exclusively through `woflo.dev`,
  with Workers Observability enabled).
  - `src/index.mjs` — zero-dependency handler supporting:
    - `http://` → `https://` `301` redirect (matches `.dev` HSTS-preloaded policy)
    - `GET` and `HEAD` only (`405` otherwise)
    - strict allowlist + traversal check (`404` before calling R2)
    - single R2 read on plain `Range` resumes (using verified manifest size, with live-size fallback)
    - RFC 9110 `Range` (`206` / `416`), explicit `If-Range` via `head()` (R2 ignores `Range` when `If-Range` is sent),
      and `If-None-Match` (`304`)
    - immutable `Cache-Control` and clean `503 Retry-After: 1` on unexpected R2 errors
  - `src/allowed-files.json` — public filename allowlist generated from `skins/*/manifest.json` by
    `python tools/sync_r2.py --write-allowlist` and enforced by `tools/test_sync_r2.py`.
  - `test/worker.test.mjs` — `node --test cloudflare/files/test/worker.test.mjs`.
  - `wrangler.jsonc` — Worker name, route, observability, and R2 binding.

## Why `caches.default` is intentionally omitted

Cloudflare Workers isolates have a 128 MB memory limit, `caches.default.put()` rejects `206 Partial Content`, and
`response.clone()` buffers large responses (the largest zips are ~79 MB). Streaming straight from R2 stays comfortably
within the 10M/month free Class B reads allowance (~333k downloads/day) at $0 egress with zero OOM risk.

## Keeping R2 and the allowlist in sync

`python tools/store.py record --write` refreshes `src/allowed-files.json` automatically, and `tools/test_sync_r2.py`
fails CI if it drifts from `skins/*/manifest.json`.

On `main`, `store.yml`'s `publish-r2` job runs **before** Pages publishes `catalog.json`:
- With `CLOUDFLARE_API_TOKEN` (secret) and `CLOUDFLARE_ACCOUNT_ID` (variable) set in GitHub Actions, CI uploads any
  missing release zips to R2 (from `.cache/assets` or GitHub Releases, SHA-256 verified), deploys
  `deadlock-skins-files`, and verifies live `HEAD` on every zip automatically.
- Without `CLOUDFLARE_API_TOKEN`, CI verifies live R2 already serves every manifest zip and stops before Pages
  deploys if any zip is missing.

To sync manually:
```sh
python tools/sync_r2.py --upload --check-url https://woflo.dev/deadlock-skins/files
npx --yes wrangler@4.177.0 deploy --config cloudflare/files/wrangler.jsonc
python tools/sync_r2.py --verify-live https://woflo.dev/deadlock-skins/files
```

## DNS & rollback notes

- Keep non-HTTP records on `woflo.dev` (`mc`, `mc2`, `mc3`, `hytale`, `mcp`, `*`, and both `_minecraft._tcp.*` `SRV`
  records) set to **DNS only (grey cloud)** permanently.
- Keep SSL/TLS mode set to **Full (strict)**.
- To roll back `/deadlock-skins/files/*` to GitHub Pages, remove the `woflo.dev/deadlock-skins/files/*` route from
  `deadlock-skins-files` in Cloudflare (or from `files/wrangler.jsonc` and redeploy).

import ALLOWED_FILES from "./allowed-files.json" with { type: "json" };

const PREFIX = "/deadlock-skins/files/";
const CACHE_CONTROL = "public, max-age=31536000, immutable";

function parseFileName(pathname) {
  if (!pathname.startsWith(PREFIX)) return null;
  const encoded = pathname.slice(PREFIX.length);
  if (!encoded || encoded.includes("/") || encoded.includes("\\")) return null;
  let name;
  try {
    name = decodeURIComponent(encoded);
  } catch {
    return null;
  }
  if (
    !name ||
    name === "." ||
    name === ".." ||
    name.includes("/") ||
    name.includes("\\") ||
    name.includes("\0") ||
    !name.endsWith(".zip")
  ) {
    return null;
  }
  return name;
}

function splitEtags(header) {
  const tags = [];
  let i = 0;
  while (i < header.length) {
    while (i < header.length && (header[i] === " " || header[i] === "\t" || header[i] === ",")) i++;
    if (i >= header.length) break;
    if (header[i] === "*") {
      tags.push("*");
      i++;
      while (i < header.length && header[i] !== ",") i++;
      continue;
    }
    const start = i;
    if (header.startsWith("W/", i)) i += 2;
    if (header[i] !== '"') return null;
    i++;
    while (i < header.length && header[i] !== '"') i++;
    if (i >= header.length) return null;
    i++;
    tags.push(header.slice(start, i));
    while (i < header.length && header[i] !== ",") i++;
  }
  return tags;
}

function weakEtagEquals(a, b) {
  const norm = (s) => (s.startsWith("W/") ? s.slice(2) : s);
  return norm(a) === norm(b);
}

function ifNoneMatchMatches(header, etag) {
  if (!header || !etag) return false;
  const tags = splitEtags(header);
  if (!tags) return false;
  return tags.some((t) => t === "*" || weakEtagEquals(t, etag));
}

function ifRangeMatches(header, meta) {
  const trimmed = header.trim();
  if (!trimmed) return false;
  if (trimmed.startsWith("W/")) return false;
  if (trimmed.startsWith('"') && trimmed.endsWith('"')) {
    return trimmed === meta.httpEtag;
  }
  const parsed = Date.parse(trimmed);
  if (Number.isNaN(parsed)) return false;
  return Math.floor(meta.uploaded.getTime() / 1000) === Math.floor(parsed / 1000);
}

/**
 * Parse a single RFC 9110 byte range.
 * Returns:
 *   { kind: "none" }                  - ignore Range header (invalid syntax or multi-range)
 *   { kind: "unsatisfiable" }         - return 416
 *   { kind: "range", offset, length }
 */
function parseByteRange(header, size) {
  if (!header) return { kind: "none" };
  const match = /^bytes=([^\r\n]+)$/i.exec(header.trim());
  if (!match) return { kind: "none" };
  const spec = match[1].trim();
  if (!spec || spec.includes(",")) return { kind: "none" };
  const parts = /^(\d*)-(\d*)$/.exec(spec);
  if (!parts) return { kind: "none" };
  const [, startStr, endStr] = parts;
  if (!startStr && !endStr) return { kind: "none" };
  if (size === 0) return { kind: "unsatisfiable" };

  if (!startStr) {
    const suffix = Number(endStr);
    if (!Number.isSafeInteger(suffix) || suffix <= 0) return { kind: "unsatisfiable" };
    const length = Math.min(suffix, size);
    return { kind: "range", offset: size - length, length };
  }

  const start = Number(startStr);
  if (!Number.isSafeInteger(start) || start >= size) return { kind: "unsatisfiable" };
  if (!endStr) {
    return { kind: "range", offset: start, length: size - start };
  }
  const end = Number(endStr);
  if (!Number.isSafeInteger(end) || end < start) return { kind: "unsatisfiable" };
  const clampedEnd = Math.min(end, size - 1);
  return { kind: "range", offset: start, length: clampedEnd - start + 1 };
}

function baseHeaders(name, meta) {
  const safeName = name.replace(/["\\\r\n]/g, "_");
  const headers = new Headers();
  headers.set("Content-Type", "application/zip");
  headers.set("Content-Disposition", `attachment; filename="${safeName}"`);
  headers.set("Accept-Ranges", "bytes");
  headers.set("Cache-Control", CACHE_CONTROL);
  headers.set("X-Content-Type-Options", "nosniff");
  headers.set("Access-Control-Allow-Origin", "*");
  if (meta.httpEtag) headers.set("ETag", meta.httpEtag);
  if (meta.uploaded) headers.set("Last-Modified", meta.uploaded.toUTCString());
  return headers;
}

function notFound(isHead) {
  return new Response(isHead ? null : "Not Found\n", {
    status: 404,
    headers: {
      "Content-Type": "text/plain; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
    },
  });
}

function methodNotAllowed() {
  return new Response("Method Not Allowed\n", {
    status: 405,
    headers: {
      Allow: "GET, HEAD",
      "Content-Type": "text/plain; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
    },
  });
}

function serviceUnavailable(isHead) {
  return new Response(isHead ? null : "Service Unavailable\n", {
    status: 503,
    headers: {
      "Content-Type": "text/plain; charset=utf-8",
      "Retry-After": "1",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
    },
  });
}

function notModified(name, meta) {
  const headers = baseHeaders(name, meta);
  headers.delete("Content-Type");
  headers.delete("Content-Disposition");
  headers.delete("X-Content-Type-Options");
  return new Response(null, { status: 304, headers });
}

function rangeNotSatisfiable(size) {
  return new Response(null, {
    status: 416,
    headers: {
      "Content-Range": `bytes */${size}`,
      "Content-Length": "0",
      "Accept-Ranges": "bytes",
      "Access-Control-Allow-Origin": "*",
      "X-Content-Type-Options": "nosniff",
    },
  });
}

function fullResponse(name, obj) {
  const headers = baseHeaders(name, obj);
  headers.set("Content-Length", String(obj.size));
  return new Response(obj.body, { status: 200, headers });
}

function partialResponse(name, obj, offset, length) {
  const headers = baseHeaders(name, obj);
  headers.set("Content-Range", `bytes ${offset}-${offset + length - 1}/${obj.size}`);
  headers.set("Content-Length", String(length));
  return new Response(obj.body, { status: 206, headers });
}

async function cancelBody(obj) {
  try {
    await obj?.body?.cancel?.();
  } catch {
    // Best-effort cleanup before retrying against the live size.
  }
}

export function createHandler(allowedFiles) {
  return {
    async fetch(request, env) {
      if (request.method !== "GET" && request.method !== "HEAD") {
        return methodNotAllowed();
      }
      const isHead = request.method === "HEAD";

      const url = new URL(request.url);
      if (url.protocol === "http:") {
        url.protocol = "https:";
        return new Response(null, {
          status: 301,
          headers: {
            Location: `https://${url.host}${url.pathname}`,
            "Cache-Control": CACHE_CONTROL,
            "X-Content-Type-Options": "nosniff",
          },
        });
      }

      const name = parseFileName(url.pathname);
      if (!name || !Object.hasOwn(allowedFiles, name)) {
        return notFound(isHead);
      }

      const entry = allowedFiles[name];
      const key = entry.key;
      const ifNoneMatch = request.headers.get("If-None-Match");

      try {
        if (isHead) {
          const meta = await env.FILES_BUCKET.head(key);
          if (!meta) return notFound(true);
          if (ifNoneMatchMatches(ifNoneMatch, meta.httpEtag)) return notModified(name, meta);
          const headers = baseHeaders(name, meta);
          headers.set("Content-Length", String(meta.size));
          return new Response(null, { status: 200, headers });
        }

        const rangeHeader = request.headers.get("Range");
        const ifRangeHeader = request.headers.get("If-Range");

        // Fast path for plain Range requests (used by DMM on resume): parse against the
        // manifest-verified size so normal resumes take 1 R2 read instead of head() + get().
        if (rangeHeader && !ifNoneMatch && !ifRangeHeader) {
          const fast = parseByteRange(rangeHeader, entry.size);
          if (fast.kind === "range") {
            const obj = await env.FILES_BUCKET.get(key, {
              range: { offset: fast.offset, length: fast.length },
            });
            if (!obj || !obj.body) return notFound(false);
            if (obj.size === entry.size) {
              return partialResponse(name, obj, fast.offset, fast.length);
            }
            // Defensive fallback if the bucket object size ever diverged from the manifest.
            await cancelBody(obj);
            const liveRange = parseByteRange(rangeHeader, obj.size);
            if (liveRange.kind === "unsatisfiable") {
              return rangeNotSatisfiable(obj.size);
            }
            if (liveRange.kind === "range") {
              const retry = await env.FILES_BUCKET.get(key, {
                range: { offset: liveRange.offset, length: liveRange.length },
              });
              if (!retry || !retry.body) return notFound(false);
              return partialResponse(name, retry, liveRange.offset, liveRange.length);
            }
            const full = await env.FILES_BUCKET.get(key);
            if (!full || !full.body) return notFound(false);
            return fullResponse(name, full);
          }
          if (fast.kind === "unsatisfiable") {
            const meta = await env.FILES_BUCKET.head(key);
            if (!meta) return notFound(false);
            const liveRange = parseByteRange(rangeHeader, meta.size);
            if (liveRange.kind === "unsatisfiable") {
              return rangeNotSatisfiable(meta.size);
            }
            if (liveRange.kind === "range") {
              const obj = await env.FILES_BUCKET.get(key, {
                range: { offset: liveRange.offset, length: liveRange.length },
              });
              if (!obj || !obj.body) return notFound(false);
              return partialResponse(name, obj, liveRange.offset, liveRange.length);
            }
          }
        }

        // Conditional GET (If-None-Match / If-Range): inspect live metadata first so
        // If-Range (which R2's native range option ignores) and If-None-Match follow RFC 9110.
        if (ifNoneMatch || (rangeHeader && ifRangeHeader)) {
          const meta = await env.FILES_BUCKET.head(key);
          if (!meta) return notFound(false);

          if (ifNoneMatchMatches(ifNoneMatch, meta.httpEtag)) {
            return notModified(name, meta);
          }

          const allowRange = !ifRangeHeader || ifRangeMatches(ifRangeHeader, meta);
          if (allowRange && rangeHeader) {
            const parsed = parseByteRange(rangeHeader, meta.size);
            if (parsed.kind === "unsatisfiable") {
              return rangeNotSatisfiable(meta.size);
            }
            if (parsed.kind === "range") {
              const obj = await env.FILES_BUCKET.get(key, {
                range: { offset: parsed.offset, length: parsed.length },
              });
              if (!obj || !obj.body) return notFound(false);
              return partialResponse(name, obj, parsed.offset, parsed.length);
            }
          }
        }

        const obj = await env.FILES_BUCKET.get(key);
        if (!obj || !obj.body) return notFound(false);
        return fullResponse(name, obj);
      } catch (err) {
        console.error("r2_error", { key, method: request.method, message: String(err?.message ?? err) });
        return serviceUnavailable(isHead);
      }
    },
  };
}

export default createHandler(ALLOWED_FILES);

import assert from "node:assert/strict";
import test from "node:test";
import { createHandler } from "../src/index.mjs";

const SAMPLE = new TextEncoder().encode("0123456789abcdef");
const UPLOADED = new Date("2026-12-30T12:00:00.000Z");
const ETAG = '"etag-sample-123"';
const ALLOWED = {
  "SampleMod_1.0.0.zip": { key: "files/SampleMod_1.0.0.zip", size: SAMPLE.byteLength, sha256: "deadbeef" },
  "Space Mod_1.0.0.zip": { key: "files/Space Mod_1.0.0.zip", size: SAMPLE.byteLength, sha256: "deadbeef" },
};

function makeBucket(objects, onCall) {
  const calls = [];
  return {
    calls,
    async head(key) {
      calls.push({ op: "head", key });
      if (onCall) onCall("head", key);
      const rec = objects[key];
      if (!rec) return null;
      return { size: rec.bytes.byteLength, httpEtag: rec.etag, uploaded: rec.uploaded };
    },
    async get(key, options) {
      calls.push({ op: "get", key, options });
      if (onCall) onCall("get", key, options);
      const rec = objects[key];
      if (!rec) return null;
      let slice = rec.bytes;
      if (options?.range) {
        const { offset, length } = options.range;
        slice = rec.bytes.slice(offset, offset + length);
      }
      return {
        size: rec.bytes.byteLength,
        httpEtag: rec.etag,
        uploaded: rec.uploaded,
        body: new ReadableStream({
          start(controller) {
            controller.enqueue(slice);
            controller.close();
          },
        }),
      };
    },
  };
}

function makeEnv(objects = { "files/SampleMod_1.0.0.zip": { bytes: SAMPLE, etag: ETAG, uploaded: UPLOADED } }, onCall) {
  const bucket = makeBucket(objects, onCall);
  return { env: { FILES_BUCKET: bucket }, bucket };
}

const handler = createHandler(ALLOWED);

async function call(path, init = {}, envObj = makeEnv(), scheme = "https") {
  const res = await handler.fetch(new Request(`${scheme}://woflo.dev${path}`, init), envObj.env);
  return { res, bucket: envObj.bucket };
}

test("redirects http requests to https without calling R2", async () => {
  const { res, bucket } = await call("/deadlock-skins/files/SampleMod_1.0.0.zip?ignored=1", {}, makeEnv(), "http");
  assert.equal(res.status, 301);
  assert.equal(res.headers.get("Location"), "https://woflo.dev/deadlock-skins/files/SampleMod_1.0.0.zip");
  assert.equal(bucket.calls.length, 0);
});

test("rejects non-GET/HEAD methods without calling R2", async () => {
  const { res, bucket } = await call("/deadlock-skins/files/SampleMod_1.0.0.zip", { method: "POST" });
  assert.equal(res.status, 405);
  assert.equal(res.headers.get("Allow"), "GET, HEAD");
  assert.equal(bucket.calls.length, 0);
});

test("rejects unknown, traversal, encoded slash, and non-zip paths without calling R2", async () => {
  for (const path of [
    "/",
    "/deadlock-skins/files/",
    "/deadlock-skins/files/Unknown_1.0.0.zip",
    "/deadlock-skins/files/../SampleMod_1.0.0.zip",
    "/deadlock-skins/files/%2e%2e%2fSampleMod_1.0.0.zip",
    "/deadlock-skins/files/sub/SampleMod_1.0.0.zip",
    "/deadlock-skins/files/SampleMod_1.0.0.txt",
    "/deadlock-skins/files/%E0%A4%A.zip",
    "/other/SampleMod_1.0.0.zip",
  ]) {
    const { res, bucket } = await call(path);
    assert.equal(res.status, 404, path);
    assert.equal(bucket.calls.length, 0, `${path} should not hit R2`);
  }
  const head404 = await call("/deadlock-skins/files/Unknown_1.0.0.zip", { method: "HEAD" });
  assert.equal(head404.res.status, 404);
  assert.equal((await head404.res.arrayBuffer()).byteLength, 0);
});

test("supports URL-encoded allowlisted filenames", async () => {
  const envObj = makeEnv({ "files/Space Mod_1.0.0.zip": { bytes: SAMPLE, etag: ETAG, uploaded: UPLOADED } });
  const { res } = await call("/deadlock-skins/files/Space%20Mod_1.0.0.zip", {}, envObj);
  assert.equal(res.status, 200);
  assert.equal(await res.text(), "0123456789abcdef");
});

test("returns 404 when allowlisted key is missing from R2", async () => {
  const { res } = await call("/deadlock-skins/files/SampleMod_1.0.0.zip", {}, makeEnv({}));
  assert.equal(res.status, 404);
});

test("serves full GET with single R2 get and immutable headers", async () => {
  const { res, bucket } = await call("/deadlock-skins/files/SampleMod_1.0.0.zip");
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("Content-Type"), "application/zip");
  assert.equal(res.headers.get("Content-Length"), String(SAMPLE.byteLength));
  assert.equal(res.headers.get("Accept-Ranges"), "bytes");
  assert.equal(res.headers.get("ETag"), ETAG);
  assert.equal(res.headers.get("Cache-Control"), "public, max-age=31536000, immutable");
  assert.equal(res.headers.get("Content-Disposition"), 'attachment; filename="SampleMod_1.0.0.zip"');
  assert.equal(await res.text(), "0123456789abcdef");
  assert.deepEqual(bucket.calls.map((c) => c.op), ["get"]);
});

test("serves HEAD without body and supports If-None-Match 304", async () => {
  const r1 = await call("/deadlock-skins/files/SampleMod_1.0.0.zip", { method: "HEAD" });
  assert.equal(r1.res.status, 200);
  assert.equal(r1.res.headers.get("Content-Length"), String(SAMPLE.byteLength));
  assert.equal((await r1.res.arrayBuffer()).byteLength, 0);
  assert.deepEqual(r1.bucket.calls.map((c) => c.op), ["head"]);

  for (const inm of [ETAG, `W/${ETAG}`, `"other", ${ETAG}`, "*"]) {
    const r2 = await call("/deadlock-skins/files/SampleMod_1.0.0.zip", {
      headers: { "If-None-Match": inm },
    });
    assert.equal(r2.res.status, 304, inm);
    assert.equal(r2.res.headers.get("ETag"), ETAG);
  }
});

test("handles RFC 9110 Range cases with a single R2 read on satisfiable plain ranges", async () => {
  const r1 = await call("/deadlock-skins/files/SampleMod_1.0.0.zip", { headers: { Range: "bytes=2-5" } });
  assert.equal(r1.res.status, 206);
  assert.equal(r1.res.headers.get("Content-Range"), "bytes 2-5/16");
  assert.equal(r1.res.headers.get("Content-Length"), "4");
  assert.equal(await r1.res.text(), "2345");
  assert.deepEqual(r1.bucket.calls.map((c) => c.op), ["get"]);

  const r2 = await call("/deadlock-skins/files/SampleMod_1.0.0.zip", { headers: { Range: "bytes=10-" } });
  assert.equal(r2.res.status, 206);
  assert.equal(r2.res.headers.get("Content-Range"), "bytes 10-15/16");
  assert.equal(await r2.res.text(), "abcdef");
  assert.deepEqual(r2.bucket.calls.map((c) => c.op), ["get"]);

  const r3 = await call("/deadlock-skins/files/SampleMod_1.0.0.zip", { headers: { Range: "bytes=-4" } });
  assert.equal(r3.res.status, 206);
  assert.equal(r3.res.headers.get("Content-Range"), "bytes 12-15/16");
  assert.equal(await r3.res.text(), "cdef");
  assert.deepEqual(r3.bucket.calls.map((c) => c.op), ["get"]);

  const r4 = await call("/deadlock-skins/files/SampleMod_1.0.0.zip", { headers: { Range: "bytes=12-999" } });
  assert.equal(r4.res.status, 206);
  assert.equal(r4.res.headers.get("Content-Range"), "bytes 12-15/16");
  assert.equal(await r4.res.text(), "cdef");

  const r5 = await call("/deadlock-skins/files/SampleMod_1.0.0.zip", { headers: { Range: "bytes=-999" } });
  assert.equal(r5.res.status, 206);
  assert.equal(r5.res.headers.get("Content-Range"), "bytes 0-15/16");

  for (const bad of ["bytes=16-", "bytes=10-5", "bytes=-0"]) {
    const r = await call("/deadlock-skins/files/SampleMod_1.0.0.zip", { headers: { Range: bad } });
    assert.equal(r.res.status, 416, bad);
    assert.equal(r.res.headers.get("Content-Range"), "bytes */16");
  }

  for (const ignored of ["bytes=0-1, 4-5", "items=0-5", "bytes=-"]) {
    const r = await call("/deadlock-skins/files/SampleMod_1.0.0.zip", { headers: { Range: ignored } });
    assert.equal(r.res.status, 200, ignored);
    assert.equal(await r.res.text(), "0123456789abcdef");
  }
});

test("falls back cleanly to live R2 size when manifest size differs", async () => {
  const shorter = new TextEncoder().encode("0123456789");
  const envObj = makeEnv({ "files/SampleMod_1.0.0.zip": { bytes: shorter, etag: ETAG, uploaded: UPLOADED } });
  const ok = await call("/deadlock-skins/files/SampleMod_1.0.0.zip", { headers: { Range: "bytes=6-15" } }, envObj);
  assert.equal(ok.res.status, 206);
  assert.equal(ok.res.headers.get("Content-Range"), "bytes 6-9/10");
  assert.equal(await ok.res.text(), "6789");

  const envObj2 = makeEnv({ "files/SampleMod_1.0.0.zip": { bytes: shorter, etag: ETAG, uploaded: UPLOADED } });
  const oob = await call("/deadlock-skins/files/SampleMod_1.0.0.zip", { headers: { Range: "bytes=12-15" } }, envObj2);
  assert.equal(oob.res.status, 416);
  assert.equal(oob.res.headers.get("Content-Range"), "bytes */10");
});

test("handles If-Range explicitly for strong ETag, weak ETag, mismatch, and HTTP-date", async () => {
  const matchStrong = await call("/deadlock-skins/files/SampleMod_1.0.0.zip", {
    headers: { Range: "bytes=4-7", "If-Range": ETAG },
  });
  assert.equal(matchStrong.res.status, 206);
  assert.equal(await matchStrong.res.text(), "4567");

  const matchDate = await call("/deadlock-skins/files/SampleMod_1.0.0.zip", {
    headers: { Range: "bytes=4-7", "If-Range": UPLOADED.toUTCString() },
  });
  assert.equal(matchDate.res.status, 206);
  assert.equal(await matchDate.res.text(), "4567");

  for (const miss of [`W/${ETAG}`, '"old-pages-etag"', "Wed, 01 Jan 2025 00:00:00 GMT"]) {
    const r = await call("/deadlock-skins/files/SampleMod_1.0.0.zip", {
      headers: { Range: "bytes=4-7", "If-Range": miss },
    });
    assert.equal(r.res.status, 200, miss);
    assert.equal(r.res.headers.get("Content-Length"), "16");
    assert.equal(await r.res.text(), "0123456789abcdef");
  }
});

test("returns clean 503 with Retry-After when R2 throws", async () => {
  const origError = console.error;
  console.error = () => {};
  try {
    const envObj = makeEnv({}, () => {
      throw new Error("boom-secret-detail");
    });
    const { res } = await call("/deadlock-skins/files/SampleMod_1.0.0.zip", {}, envObj);
    assert.equal(res.status, 503);
    assert.equal(res.headers.get("Retry-After"), "1");
    assert.doesNotMatch(await res.text(), /boom-secret-detail/);
  } finally {
    console.error = origError;
  }
});

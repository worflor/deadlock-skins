// A film that can be shown at any moment, at any pace. A <video> keeps its own time and has to stop and seek for anyone
// else's, so the frames are decoded here instead: those of the moment and the ones it is heading for are always at hand.
// Slowly, one frame melts into the next; at speed, the half seconds melt into each other like a long exposure.
// All the films share one decoder and one stock of canvases, both ready before they are wanted, so that a film coming in
// takes nothing from the one that is playing.
const FPS = 24, KEEP = 38;                // frames held at once: this half second, the next, the one just gone, and a few ahead
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const canvas = (w, h) => Object.assign(document.createElement('canvas'), { width: w, height: h });

/** What an mp4 with one film in it says of its frames: where each is in the file, in the order they are decoded. */
export function demux(buf) {
  const d = new DataView(buf), u32 = p => d.getUint32(p);
  const box = (path, from = 0, to = buf.byteLength) => {
    const [name, ...rest] = path;
    for (let p = from; p + 8 <= to;) {
      const n = u32(p) || to - p, kind = String.fromCharCode(d.getUint8(p + 4), d.getUint8(p + 5), d.getUint8(p + 6), d.getUint8(p + 7));
      if (kind === name) return rest.length ? box(rest, p + 8, p + n) : [p + 8, p + n];
      p += Math.max(n, 8);
    }
    return null;
  };
  const table = (name) => box([name], ...box(['moov', 'trak', 'mdia', 'minf', 'stbl']));
  const [stsd] = table('stsd'), entry = stsd + 8, [conf, confEnd] = box(['avcC'], entry + 86, entry + u32(entry));
  const width = d.getUint16(entry + 32), height = d.getUint16(entry + 34), description = new Uint8Array(buf, conf, confEnd - conf);
  const codec = 'avc1.' + [1, 2, 3].map(i => description[i].toString(16).padStart(2, '0')).join('');
  const [sz] = table('stsz'), count = u32(sz + 8), size = i => u32(sz + 4) || u32(sz + 12 + 4 * i);
  const [co] = table('stco'), [sc] = table('stsc'), [ss] = table('stss'), ct = table('ctts'), frames = [];
  for (let chunk = 0, run = 0, i = 0; chunk < u32(co + 4); chunk++) {
    while (run + 1 < u32(sc + 4) && u32(sc + 8 + 12 * (run + 1)) <= chunk + 1) run++;
    for (let k = 0, p = u32(co + 8 + 4 * chunk); k < u32(sc + 12 + 12 * run) && i < count; k++, i++) { frames.push({ at: p, size: size(i), order: i, key: false }); p += size(i); }
  }
  if (ct) for (let n = 0, i = 0; n < u32(ct[0] + 4); n++) for (let k = u32(ct[0] + 8 + 8 * n), by = d.getInt32(ct[0] + 12 + 8 * n); k--; i++) frames[i].by = by;
  for (let n = 0; n < u32(ss + 4); n++) frames[u32(ss + 8 + 4 * n) - 1].key = true;
  // when each is shown, counted in frames: every sample lasts as long as the next, so the offsets put them in order
  const [ts] = table('stts'), each = u32(ts + 12);
  frames.map(f => [f.order * each + (f.by || 0), f]).sort((a, b) => a[0] - b[0]).forEach(([, f], i) => { f.shown = i; });
  const groups = [];
  for (const f of frames) { if (f.key) groups.push([]); groups.at(-1).push(f); }
  return { buf, width, height, codec, description, count, groups };
}

/** How to decode it, or null where the browser can't: then the film is shown by a <video>. */
export async function decodable(film) {
  if (!('VideoDecoder' in globalThis)) return null;
  const config = { codec: film.codec, codedWidth: film.width, codedHeight: film.height, description: film.description };
  try { return (await VideoDecoder.isConfigSupported(config)).supported ? config : null; } catch { return null; }
}

const stock = new Map();                  // canvases nobody is using, by size
const shelf = (w, h) => stock.get(w + 'x' + h) || stock.set(w + 'x' + h, []).get(w + 'x' + h);
const blank = (w, h) => { const c = canvas(w, h); c.getContext('2d', { alpha: false }).fillRect(0, 0, 1, 1); return c; };

/** Lay in canvases for the next film, one at a time, while the page has nothing better to do. */
export function prepare(width, film) {
  const w = Math.min(width, film.width), h = Math.round(w * film.height / film.width), idle = globalThis.requestIdleCallback || (f => setTimeout(f, 60));
  const more = () => { if (shelf(w, h).length < KEEP) { shelf(w, h).push(blank(w, h)); idle(more); } };
  idle(more);
}

// The one decoder. It takes half a second of film at a time: what is wanted most, and of two films wanting as much, the one
// that was there first, because it is the one being looked at.
const bench = { dec: null, set: null, busy: false, films: [], again: 1, pace: 160, ids: 0 };
const ID = 1e7;                           // a frame is stamped with its film and its number
function next() {
  if (bench.busy) return;
  let job = null;
  for (const f of bench.films) { const j = f.job(); if (j && (!job || j.rank < job.rank)) job = j; }
  if (!job) return;
  const { film, config, key, id } = job.of;
  try {
    if (!bench.dec) {
      bench.set = null;
      bench.dec = new VideoDecoder({
        output: f => { bench.films.find(x => x.id === Math.floor(f.timestamp / ID))?.take(f.timestamp % ID, f); f.close(); },
        error: () => { bench.dec = null; bench.busy = false; retry(); },      // a phone takes decoders back
      });
    }
    if (bench.set !== key) { bench.dec.configure(config); bench.set = key; }
    bench.busy = true;
    const t0 = performance.now(), mine = bench.dec;
    for (const f of job.list) mine.decode(new EncodedVideoChunk({ type: f.key ? 'key' : 'delta', timestamp: id * ID + f.shown, data: new Uint8Array(film.buf, f.at, f.size) }));
    mine.flush().then(() => {
      bench.busy = false; bench.again = 1;
      if (job.list.length > 1) bench.pace += (job.list.length / Math.max(0.004, (performance.now() - t0) / 1000) - bench.pace) * 0.2;
      next();
    }, () => {});
  } catch { bench.dec = null; bench.busy = false; retry(); }
}
function retry() { if (bench.again-- > 0) next(); else for (const f of [...bench.films]) f.fail(); }

/** The film's picture on a canvas of its own. show(t, v) puts the moment t (seconds) there, told how fast it is going, and
 * says whether that changed it. */
export function frames(film, config, { width = 1280, failed = () => {} } = {}) {
  const w = Math.min(width, film.width), h = Math.round(w * film.height / film.width), out = canvas(w, h), ctx = out.getContext('2d', { alpha: false });
  const { groups, count } = film, N = groups.length, starts = groups.map(g => g[0].shown), long = count / N;
  const have = new Map(), spare = shelf(w, h), wrap = n => ((n % count) + count) % count, turn = g => ((g % N) + N) % N;
  let lapse = false, grain = 0, drew = '', wants = [], gone = false;
  const group = n => { let g = Math.min(N - 1, Math.floor(n / long)); while (starts[g] > n) g--; while (g + 1 < N && starts[g + 1] <= n) g++; return g; };
  const whole = g => groups[g].every(f => have.has(f.shown));
  const me = {
    id: ++bench.ids, film, config, key: `${config.codec} ${config.description}`,
    job() {
      const rank = wants.findIndex(([g, all]) => all ? !whole(g) : !have.has(starts[g]));
      return rank < 0 ? null : (tidy(), { of: me, rank, list: wants[rank][1] ? groups[wants[rank][0]] : groups[wants[rank][0]].slice(0, 1) });
    },
    take(n, f) {
      if (have.has(n)) return;
      const c = spare.pop() || canvas(w, h);
      c.getContext('2d', { alpha: false }).drawImage(f, 0, 0, w, h); have.set(n, c);
    },
    fail() { close(); failed(); },
  };
  bench.films.push(me);
  function close() {
    if (gone) return;
    gone = true; bench.films.splice(bench.films.indexOf(me), 1);
    for (const c of have.values()) if (spare.length < KEEP) spare.push(c);
    have.clear();
  }
  function tidy() {                       // let go of what is furthest down the list
    const rank = n => { const g = group(n), i = wants.findIndex(([x, all]) => x === g && (all || n === starts[g])); return i < 0 ? 99 : i; };
    if (have.size <= KEEP - 12) return;
    for (const n of [...have.keys()].sort((a, b) => rank(b) - rank(a))) { if (have.size <= KEEP - 12 || rank(n) < 99) break; spare.push(have.get(n)); have.delete(n); }
  }
  /** What the moment needs, first things first: its own half second, then the ones it is going to. */
  function want(x, v) {
    const g = group(wrap(Math.floor(x))), quick = clamp(bench.pace / FPS / 2.2, 1.2, 4.2);
    lapse = v > quick * (lapse ? 0.75 : 1);
    const keys = [0, 1, 2, 3, 4].map(i => [turn(g + i), false]), all = [0, 1].map(i => [turn(g + i), true]);
    wants = lapse ? keys : [keys[0], all[0], all[1], keys[2], keys[3]];
    next();
  }
  function show(t, v, dt = 0) {
    if (gone) return false;
    const x = ((t * FPS) % count + count) % count, n = Math.floor(x), f = x - n, a = have.get(n), b = have.get(wrap(n + 1));
    want(x, v);
    const fine = a && b, g = group(n), g2 = turn(g + 1), ka = have.get(starts[g]), kb = have.get(starts[g2]);
    const long1 = (g2 ? starts[g2] : count) - starts[g], kf = (x - starts[g]) / long1;
    if (!drew && !(fine || ka)) return false;
    grain = !drew ? +!!fine : clamp(grain + (fine && !lapse ? 1 : -1) * dt / 0.16);       // between the two, a melt as well
    if (grain > 0 && !fine) grain = 0;
    // As fast as it was filmed, each frame is shown as it is; slower, it melts into the next.
    const crisp = 1 / (1 - 0.92 * clamp((v - 0.45) / 0.45)), m = clamp((f - 0.5) * crisp + 0.5);
    const now = grain === 1 ? `${n} ${m.toFixed(2)}` : `${g} ${kf.toFixed(3)} ${n} ${m.toFixed(2)} ${grain.toFixed(2)} ${!!ka}${!!kb}`;
    if (now === drew) return false;
    const put = (c, o) => { if (o > 0.004) { ctx.globalAlpha = o; ctx.drawImage(c, 0, 0); } };
    if (grain < 1) { if (ka) { put(ka, 1); if (kb) put(kb, kf); } else if (kb) put(kb, 1); else if (!fine) return false; }
    if (fine && grain > 0) {
      if (grain === 1 || !(ka || kb)) { put(m < 0.996 ? a : b, 1); if (m < 0.996) put(b, m); }
      else { put(a, grain * (1 - m) / (1 - grain * m)); put(b, grain * m); }
    }
    drew = now;
    return true;
  }
  return {
    el: out, show, close,
    /** Is what it shows now as good as it gets, with the next half second there too? */
    get ready() { return !!drew && (lapse || (grain === 1 && wants.slice(0, 3).every(([g, all]) => !all || whole(g)))); },
    get state() { return { have: have.size, lapse, grain, pace: bench.pace, drew }; },
  };
}
/** The same film in a <video>, for a browser that has no other way: it plays on, and is put back in step when it strays. A
 * video that is loading or seeking has nothing to show, so its picture is kept on a canvas: the last good one stays up. */
export function player(src, fallback, width = 1280) {
  const v = document.createElement('video'), out = canvas(width, Math.round(width * 9 / 16)), ctx = out.getContext('2d', { alpha: false });
  v.muted = v.defaultMuted = v.playsInline = v.loop = true; v.preload = 'auto'; v.disablePictureInPicture = true; v.setAttribute('playsinline', '');
  v.addEventListener('error', () => { v.src = fallback; }, { once: true });      // some players won't take a film from memory
  v.src = src;
  let refused = false, drew = -1, off = 9, gone = false;
  for (const touch of ['pointerup', 'keydown']) addEventListener(touch, () => { refused = false; });      // a phone saving power says no until it is touched
  return {
    el: out, video: v, get ready() { return drew >= 0 && Math.abs(off) < 0.12; }, get state() { return { video: true, drew: drew >= 0, at: v.currentTime, rate: v.playbackRate, paused: v.paused }; },
    show(t, pace) {
      const long = v.duration; if (gone || !long) return false;
      const good = v.readyState > 1 && !v.seeking && v.currentTime !== drew;
      if (good) { ctx.drawImage(v, 0, 0, out.width, out.height); drew = v.currentTime; }
      t = ((t % long) + long) % long;
      off = t - v.currentTime; if (Math.abs(off) > long / 2) off -= Math.sign(off) * long;
      if (pace > 0.08 && Math.abs(off) < 0.5 && !refused) {
        v.playbackRate = clamp(Math.round((pace + off * 2) * 50) / 50, 0.08, 4);
        if (v.paused) v.play().catch(e => { refused ||= e.name === 'NotAllowedError'; });
      } else {
        if (!v.paused) v.pause();
        if (!v.seeking && Math.abs(off) > 0.03) v.currentTime = Math.min(t, long - 0.05);
      }
      return good;
    },
    close() { gone = true; v.pause(); v.removeAttribute('src'); v.load(); },
  };
}

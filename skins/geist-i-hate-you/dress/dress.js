// The garden, the letter and the pick. The four films are the same take frame for frame with different flowers, so a pick
// changes the flowers where they stand, at whatever moment the garden is in. The garden has one clock (clock.js): the
// letter pulls on it as it is scrolled, and the films only show the moment it says (reel.js).
import { clock } from './clock.js';
import { demux, decodable, frames, player, prepare } from './reel.js';

const root = document.documentElement, $ = (s, o = document) => o.querySelector(s), $$ = (s, o = document) => [...o.querySelectorAll(s)];
const calm = matchMedia('(prefers-reduced-motion: reduce)'), small = matchMedia('(max-width: 48rem) and (max-aspect-ratio: 1)');
const scene = $('.scene'), stage = $('.stage'), film = $('.film'), still = $('.still'), lines = $$('.letter p');
const last = lines.length - 1, radios = $$('.pick input'), names = radios.map(r => r.value);
const garden = film.garden = clock(lines.map(p => +p.dataset.at));
const layers = film.layers = [], frame = { w: 0, h: 0, top: 0 };      // the films up now, the newest on top: usually one
const screen = $('.screen'), glass = document.createElement('canvas');
let gentle = calm.matches;               // kept, not asked each frame: asking uses up the browser's word that it changed
let shown = true, late = 0, stale = true, pick = names[0], going = false, before = 0, boxes = [], pitch = 1;
const mix = (a, b, x) => a + (b - a) * x, clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x)), ease = x => (x = clamp(x), x * x * (3 - 2 * x));

const get = (id, more) => fetch(`media/${id}.mp4`).then(r => { if (!r.ok) throw r; return r.arrayBuffer(); })
  .catch(e => { if (!more) throw e; return new Promise(go => setTimeout(go, 1500)).then(() => get(id, more - 1)); });
const films = {}, load = id => films[id] ||= get(id, 3)      // whole, so any moment is at hand
  .then(async buf => { const it = demux(buf); return { it, how: await decodable(it) }; }).catch(e => { delete films[id]; throw e; });

// Bring a pick's film in over what is up, opening out from the bouquet. A pick made while another is still opening opens
// over that one, so however quickly they come nothing snaps; what a film covers is put away once it is fully open.
// Nothing moves before the film can: the title and the colours turn on the opening's first frame.
function layer(id, asked) {
  const me = { id, asked, film: null, open: false, turn: 0, wait: 0 };      // turn: how far it has opened, 0 to 1
  layers.push(me);
  const put = f => { me.film?.close(); me.film = f; };
  const width = small.matches ? 960 : 1280;
  const plain = () => { if (layers.includes(me)) { put(player(`media/${id}.mp4`, '', width)); hide(me); soon(me); } };
  load(id).then(({ it, how }) => {
    if (!layers.includes(me)) return;
    if (how) { put(frames(it, how, { width, failed: plain })); prepare(width, it); }
    else { put(player(URL.createObjectURL(new Blob([it.buf], { type: 'video/mp4' })), `media/${id}.mp4`, width)); hide(me); }
    soon(me);
  }, plain);
}
const hide = me => film.prepend(me.film.video);                // a <video> only plays on the page, so it plays behind the picture
function drop(me) { layers.splice(layers.indexOf(me), 1); me.film?.close(); me.film?.video?.remove(); }
function bloom(me) {
  me.open = true; dress(me.id);
  layers.slice(0, layers.indexOf(me) - 1).forEach(x => x.film?.close());     // the ones two down stand still: few phones decode three at once
}
function opened(me) {
  me.turn = 1; still.src = `media/${me.id}.jpg`;
  layers.slice(0, layers.indexOf(me)).forEach(drop);
}
// What is on the page is one canvas. The films are painted into it one over the other, each as far as it has opened, so a
// swap is a picture that changes and never a second thing the browser has to put up, cover and uncover in time.
const OPENING = 1.5, SOFT = 0.16;
function paint() {
  const up = layers.filter(x => x.open && x.film); if (!up.length) return;
  const { width: w, height: h } = up[0].film.el;
  for (const c of [screen, glass]) if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
  const on = screen.getContext('2d'), g = glass.getContext('2d');
  if (up[0].turn < 1) on.clearRect(0, 0, w, h);             // the very first opens over its own still
  for (const x of up) {
    if (x.turn >= 1) { on.drawImage(x.film.el, 0, 0, w, h); continue; }
    const far = Math.hypot(0.58 * w, 0.55 * h), r = 1.25 * (1 - (1 - x.turn) ** 3);
    if (r <= 0) continue;
    const hole = g.createRadialGradient(0.58 * w, 0.45 * h, 0, 0.58 * w, 0.45 * h, r * far);
    const heart = `rgba(0, 0, 0, ${clamp(r / SOFT).toFixed(3)})`;
    hole.addColorStop(0, heart); hole.addColorStop(clamp(1 - SOFT / r), heart); hole.addColorStop(1, 'rgba(0, 0, 0, 0)');
    g.globalCompositeOperation = 'copy'; g.drawImage(x.film.el, 0, 0, w, h);
    g.globalCompositeOperation = 'destination-in'; g.fillStyle = hole; g.fillRect(0, 0, w, h);
    on.drawImage(glass, 0, 0);
  }
}
// Someone reaching for a pick has its film made ready behind the one that is up, on the same moment, unseen.
function reach(id) {
  if (gentle || !shown || id === layers.at(-1)?.id || layers.filter(x => x.asked).length !== 1 || !layers[0].open) return;
  layers.slice(1).forEach(drop);
  layer(id, false); run();
}
function forget(id) { layers.filter(x => !x.asked && x.id === id).forEach(drop); }
// Picked from further down the page, it is simply there when they come back up.
function soon(me) {
  if (!layers.includes(me) || me.open || !me.film || !me.asked) return;
  if (shown) return run();
  me.film.show(garden.t, 0, 0.06);
  if (me.film.ready) { bloom(me); opened(me); paint(); } else setTimeout(soon, 60, me);
}

// Where the reader is in the letter, and how the letter lies on the page.
function measure() {
  boxes = lines.map(p => { const r = p.getBoundingClientRect(); return { top: r.top + scrollY, end: r.bottom + scrollY, mid: r.top + scrollY + r.height / 2 }; });
  pitch = (boxes[last].mid - boxes[0].mid) / last;
  frame.w = root.clientWidth; frame.h = stage.clientHeight; frame.top = scene.getBoundingClientRect().top + scrollY;
}
// The line at the eye is lit, the ones either side nearly as much, and the light falls off from there: wherever on the
// screen someone likes to read, the line before and the line after are theirs too.
const TIERS = [[0.3, 1], [0.75, 0.88], [1.75, 0.68], [2.75, 0.5]];
function light(d) {
  if (d <= TIERS[0][0]) return 1;
  for (let i = 1; i < TIERS.length; i++) if (d <= TIERS[i][0]) return mix(TIERS[i - 1][1], TIERS[i][1], (d - TIERS[i - 1][0]) / (TIERS[i][0] - TIERS[i - 1][0]));
  return TIERS.at(-1)[1];
}
// The line at the eye, and how much the letter has the garden: not at all at the very top of the page, wholly before its first line.
function reading() {
  const from = small.matches ? frame.h + (innerHeight - frame.h) * 0.33 : innerHeight * 0.42, eye = scrollY + from;
  const on = clamp(eye, boxes[0].top, boxes[last].end);      // before the letter its first line waits lit; after it, its last stays
  boxes.forEach((b, n) => {
    const lit = light(Math.max(0, b.top - on, on - b.end) / pitch).toFixed(2);
    if (b.lit !== lit) lines[n].style.setProperty('--lit', b.lit = lit);
  });
  const hold = clamp(scrollY / clamp((boxes[0].mid - from) * 0.75, innerHeight * 0.12, innerHeight * 0.5));      // from the first bit of a scroll
  let i = 0;
  while (i < last && boxes[i + 1].mid <= eye) i++;
  if (i < last) i += clamp((eye - boxes[i].mid) / (boxes[i + 1].mid - boxes[i].mid));
  return { line: i, hold: hold * (2 - hold), y: scrollY };
}
function place() {
  if (small.matches) { film.style.transform = ''; stage.style.setProperty('--aside', 0); stage.style.setProperty('--under', clamp(scrollY / 40)); return; }
  const { w, h, top } = frame, p = ease((scrollY - top - h * 0.12) / (h * 0.75));
  const w0 = Math.max(w, h * 16 / 9), w1 = w * 0.68, s = mix(w0, w1, p) / w;
  const x0 = (w - w0) * 0.6, y0 = (h - w0 * 9 / 16) * 0.3, y1 = (h - w1 * 9 / 16) / 2;
  film.style.transform = `translate(${x0 * (1 - p)}px, ${mix(y0, y1, p)}px) scale(${s})`;
  stage.style.setProperty('--aside', Math.max(0.002, p));   // never quite nothing: a browser readies an effect when it first shows, and that is a hitch
}

function run() {
  if (going || gentle) return;
  going = true; before = 0; stale = true;
  const tick = t => {
    if (!shown || gentle) { going = false; layers.forEach(x => x.film?.show(garden.t, 0)); return; }
    requestAnimationFrame(tick);
    const dt = before ? clamp((t - before) / 1000, 0.001, 0.25) : 0.016; before = t;      // a slow phone drops frames, it doesn't slow the garden down
    place();
    garden.step(dt, reading());
    let fresh = stale; stale = false;
    for (const x of [...layers]) {
      if (x.film?.show(garden.t, garden.v, dt) && x.open) fresh = true;
      if (x.asked && !x.open && x.film) { x.wait += dt; if (x.film.ready || x.wait > 2 && x.film.state.drew) bloom(x); }      // a device that can't keep up opens on what it has
      else if (x.open && x.turn < 1) { fresh = true; x.turn = Math.min(1, x.turn + dt / OPENING); if (x.turn === 1) opened(x); }
    }
    if (fresh) paint();
  };
  requestAnimationFrame(tick);
}

const row = $('.four'), cards = $$('.four li');
/** The page takes the pick's words and colours. */
function dress(id) {
  if (id !== pick) return;
  clearTimeout(late); root.dataset.pick = id;
  $$('.say [data-of], .pics [data-of]').forEach(x => {
    const on = x.dataset.of === id;
    x.classList.toggle('on', on); if (on) x.removeAttribute('aria-hidden'); else x.setAttribute('aria-hidden', 'true');
  });
}
function choose(id, asked) {
  pick = id;
  cards.forEach(x => { const on = x.dataset.of === id; x.classList.toggle('on', on); $('button', x).setAttribute('aria-pressed', on); });
  const mine = $('.four .on');
  if (row.scrollWidth > row.clientWidth) row.scrollTo({ left: mine.offsetLeft - cards[0].offsetLeft, behavior: asked && !gentle ? 'smooth' : 'auto' });
  const r = radios.find(x => x.value === id); r.checked = true;
  $('.actions .primary').href = r.dataset.install; $('.actions [download]').href = r.dataset.zip; $('.actions .dim').textContent = r.dataset.size;
  if (gentle || !layers.some(x => x.open)) still.src = `media/${id}.jpg`;       // no film yet, or ever: the picture still follows the pick
  clearTimeout(late);
  if (gentle || !asked || !shown) dress(id); else late = setTimeout(dress, 450, id);      // on a slow line the words don't wait for the flowers
  if (!gentle) {
    layers.filter(x => !x.open && x.id !== id).forEach(drop);                  // one still on its way is not wanted any more
    const top = layers.at(-1);
    if (top?.id !== id) layer(id, true); else if (top.open) dress(id); else { top.asked = true; soon(top); }
    run();
  }
  if (asked) try { history.replaceState(null, '', '#' + id); } catch {}
}

const named = () => names.find(n => '#' + n === location.hash);
radios.forEach(r => r.addEventListener('change', () => choose(r.value, true)));
cards.forEach(x => $('button', x).addEventListener('click', () => x.dataset.of !== pick && choose(x.dataset.of, true)));
addEventListener('hashchange', () => { if (named() && named() !== pick) choose(named()); });
// On a phone the row of portraits is swiped: the one in view is lit, whether or not a finger is on it.
const view = new IntersectionObserver(all => all.forEach(e => e.target.classList.toggle('near', e.intersectionRatio > 0.7)), { root: row, threshold: [0.5, 0.7, 0.9] });
cards.forEach(x => view.observe(x));
const fetchAll = () => { if (!gentle && !navigator.connection?.saveData) names.forEach(n => load(n).catch(() => {})); };
for (const x of [$('.pick'), row]) for (const near of ['pointerenter', 'focusin']) x.addEventListener(near, fetchAll, { once: true });
for (const r of radios) {
  const spot = r.closest('label');
  for (const near of ['pointerenter', 'pointerdown']) spot.addEventListener(near, () => reach(r.value));
  for (const gone of ['pointerleave', 'pointercancel']) spot.addEventListener(gone, () => setTimeout(() => spot.matches(':hover') || forget(r.value), 400));
}
$('.pick').hidden = false;

const settle = () => { measure(); place(); reading(); };
const quiet = () => { gentle = calm.matches; root.classList.toggle('still-life', gentle); if (gentle) still.src = `media/${pick}.jpg`; else if (layers.length) run(); else choose(pick); };
calm.addEventListener('change', quiet);
addEventListener('resize', settle); addEventListener('load', settle); addEventListener('pageshow', () => { settle(); run(); });
document.fonts?.ready.then(settle);
new ResizeObserver(settle).observe($('.letter'));
document.addEventListener('visibilitychange', () => { before = 0; stale = true; });
addEventListener('scroll', () => { if (gentle) place(); }, { passive: true });
root.classList.toggle('still-life', gentle);
settle();
new IntersectionObserver(all => {        // out of sight the garden rests, and is where the reader is when they return
  const was = shown; shown = all.at(-1).isIntersecting;
  if (shown) { if (!was) garden.arrive(reading()); run(); }
}, { rootMargin: '20% 0px' }).observe(stage);
choose(named() || names[0]);
// A browser stops for a moment the first time it draws something new, and that would be the first pick. So once the page
// and its lettering are in, one title is faded out and another in beforehand, by too little to see.
const rehearse = () => {
  $('.title .on').animate({ opacity: [1, 0.985, 1] }, 500);
  $('.title :not(.on)').animate({ opacity: [0.012, 0.004], visibility: ['visible', 'visible'] }, 500);
};
addEventListener('load', () => document.fonts.ready.then(() => setTimeout(rehearse, 300)));

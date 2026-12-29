// The garden's clock. Time in it only ever goes forward. What the reader changes is how fast: at the top of the page the
// year goes by in its own time, a scroll eases it into the letter's slower one, reading on hurries it along to the line
// being read, and scrolling back up lets it go on as it was. The pace never jumps, and the moment never does. At the last
// line it comes to rest. Nothing here knows about the page, so it can be run through a thousand strange ways of scrolling
// without one.
export const YEAR = 19.5;                 // the film's length: it ends on the frame it starts from, so its time is a circle
const CALM = 0.7;                         // how fast the garden goes by itself beside the letter
const WAIT = 0.34;                        // and when it is a little ahead of the line being read
const TOP = 9;                            // how fast it goes at the most, in a leap across the letter
const FINE = 1 / 60;                      // a slow frame is lived through in steps no longer than this
const mix = (a, b, x) => a + (b - a) * x, clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const near = (dt, tau) => 1 - Math.exp(-dt / tau), round = x => ((x % YEAR) + YEAR) % YEAR;
const ease = (a, b, x) => (x = clamp((x - a) / (b - a)), x * x * (3 - 2 * x));

export function clock(at) {
  const last = at.length - 1, END = at[last];
  const when = i => { i = clamp(i, 0, last); const a = Math.floor(i); return a === last ? at[last] : mix(at[a], at[a + 1], i - a); };
  // drift: the pace it has by itself. extra: what reading on adds. owe: how much of the year that still has to bring.
  const c = { t: 0, v: 1, drift: 1, extra: 0, owe: 0, push: 0, line: 0, home: false };
  const ahead = i => round(c.t - when(i));           // how long ago, in garden time, the line's moment was

  // Is it ahead of the line, by a stretch a reader makes up, with the end of the year still to come? Else it is behind, and
  // the way to the line is on round the year.
  const leads = (i, h) => h < mix(6, 9, ease(6, 9, i)) && END - when(i) - h > -0.02;

  // The reader went on from one line to another: the garden goes on with them, and if it is behind it makes that up as
  // well, evenly over the lines to come. If it is ahead it goes on by less, so that the two come to the end together.
  function follow(to) {
    const from = c.line, by = to - from; c.line = to;
    if (by <= 0) {                        // back up: there is no hurry any more, beyond the line they are at now
      const h = ahead(to);
      if (by) c.owe = leads(to, h) ? 0 : Math.min(c.owe, YEAR - h);
      return;
    }
    const h = round(ahead(from) + c.owe), d = when(to) - when(from), rest = END - when(from);
    if (leads(from, h)) c.owe += d * Math.min(1 - ease(0, 3, h), (rest - h) / Math.max(rest, 0.01));
    else c.owe += d + Math.max(0, YEAR - h) * Math.min(1, by / Math.min(10, last - from));
  }

  // line: where the reader is in the letter, from 0. hold: how much the letter has the garden, 0 at the top of the page to 1.
  // y: the scroll in pixels.
  c.step = (dt, { line, hold, y }) => {
    const speed = c.y === undefined ? 0 : Math.abs(y - c.y) / dt; c.y = y;
    if (hold < 0.6 || line === 0) { c.line = line; c.owe = 0; } else follow(line);
    const n = Math.ceil(dt / FINE - 0.01);
    for (let k = 0; k < n; k++) live(dt / n, line, hold, clamp(speed / 900));
    return c;
  };
  function live(dt, line, hold, speed) {
    c.push += (speed - c.push) * near(dt, speed > c.push ? 0.15 : 0.7);
    if (line < last) c.home = false;
    const h = ahead(line), left = END - when(line) - h, rest = round(END - c.t);
    // By itself: calm, slower while it is a little ahead, a touch quicker under a moving hand.
    let calm = mix(CALM, WAIT, ease(0.5, 2.5, h) * (1 - ease(6, 9, h)) * ease(0, 1.5, line));
    calm = mix(calm, Math.max(calm, 0.85), c.push);
    // It doesn't come to the end of the year ahead of the reader, unless they have gone well back up from there.
    if (line > 1 && leads(line, h)) calm = Math.min(calm, Math.max(0, left) / ((last - line) * 2.2 + 0.4) + CALM * ease(4, 7, h));
    c.drift += (mix(1, calm, hold) - c.drift) * near(dt, 0.5);
    c.extra += (Math.min(TOP, c.owe / 0.3) - c.extra) * near(dt, 0.12);
    c.owe = Math.max(0, c.owe - c.extra * dt);
    let v = Math.max(0, c.drift + c.extra);
    if (line > last - 2.5 && rest < 3) {  // whoever is first at the end, it doesn't push against it
      const to = land(v, rest, dt);
      if (to < v) { v = to; c.extra = Math.min(c.extra, v); c.owe = Math.min(c.owe, rest); }
    }
    if (line === last) {                  // the last line: on to the end of the year, and there it stays
      if (c.home || rest < 0.004 || rest > YEAR - 0.02) { c.home = true; v = c.drift = c.extra = c.owe = 0; }
      else { v = c.v + (Math.min(TOP, rest / 0.4) - c.v) * near(dt, 0.12); v = land(v, rest, dt); c.owe = 0; c.extra = v; c.drift = 0; }
    }
    c.v = v; c.t += v * dt;
  }
  // The end is reached softly. Going too fast to stop there, it goes round once more.
  function land(v, rest, dt) {
    if (c.v * c.v / 80 > rest + 0.005) return v;
    return clamp(Math.max(Math.min(v, rest / 0.3), c.v - 40 * dt), 0, rest / dt);
  }
  // Nobody was looking, and they come back from below: it is at rest at the end.
  c.arrive = ({ line }) => {
    if (line < last || c.home) return;
    c.t += round(END - c.t); c.v = c.drift = c.extra = c.owe = 0; c.line = line; c.home = true;
  };
  return c;
}

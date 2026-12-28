/* <light-portrait src="portrait.webp">: one photo of woflo, lit by a thread of light.
   White light comes in from the left, passes through him, parts into its colours and gathers again on the way out.
   The thread follows a mouse, a finger or a pen and rings like a string: a quick move or a tap plucks it, and holding
   still lets it settle. With reduced motion on, only the light moves, and only when asked: no entrance, no ringing,
   and he and the wall stay put.

   portrait.webp is an ordinary picture, and the <img> inside the element shows it until this is ready, or for good
   where WebGL2 is missing. After the picture it carries a chunk of its own, LIVE, that every other reader skips: the
   cut-out photo, its depth, surface and region maps, and the bare wall behind. The commissions panel loads this
   script the first time it opens. */
(() => {
"use strict";
// The artwork is 1165 x 1740 units. The canvas is larger than the frame, so his hair, his hoodie and the thread can leave it.
const W = 1165, H = 1740, SPILL = { l: 0.16, t: 0.2, w: 1.32, h: 1.38 };

const VERTEX = `#version 300 es
in vec2 a; out vec2 uv;
void main() { uv = vec2(a.x * .5 + .5, .5 - a.y * .5); gl_Position = vec4(a, 0, 1); }`;

const FRAGMENT = `#version 300 es
precision highp float;
in vec2 uv; out vec4 o;
uniform sampler2D tPhoto, tShape, tParts, tWall;   // colour + cut-out | normal.xy, depth, shading | hoodie, hair, skin, eyes | wall
uniform vec4 crop, box; uniform vec2 ptr, mouse, S; uniform float t, hov, lift, aspect, rad, burst, intro;
const vec2 PX = vec2(1. / ${W}., 1. / ${H}.), ASP = vec2(${W}. / ${H}., 1.), FACE = vec2(.545, .402);
const int N = 14;

vec3 lin(vec3 c) { return pow(c, vec3(2.2)); }
float lum(vec3 c) { return dot(c, vec3(.2126, .7152, .0722)); }
float hash(vec2 p) { p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
float noise(vec2 p) { vec2 i = floor(p), f = fract(p); f = f * f * (3. - 2. * f);
  return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + 1.), f.x), f.y); }
// One wavelength, -1 violet to +1 red. Together they add back up to white, so an undisturbed picture is exact.
vec3 wave(float l) { vec3 a = max(vec3(0), 1. - abs(l - vec3(.64, .02, -.60)) / vec3(.62, .60, .60));
  a.r += .16 * max(0., 1. - abs(l + .96) / .22); return a; }
// The cut-out, softened: how close a point is to his outline.
float cover(vec2 p, float l) { vec2 e = PX * exp2(l) * .7;
  return .25 * (textureLod(tPhoto, p + e, l).a + textureLod(tPhoto, p - e, l).a
    + textureLod(tPhoto, p + vec2(e.x, -e.y), l).a + textureLod(tPhoto, p + vec2(-e.x, e.y), l).a); }
vec3 wall(vec2 p, float r) { float l = log2(max(r * .6, 1.)); vec3 a = vec3(0);
  for (int i = 0; i < 8; i++) { float f = float(i) + .5, k = sqrt(f / 8.), h = f * 2.39996;
    a += textureLod(tWall, p + vec2(cos(h), sin(h)) * k * r * PX, l).rgb; }
  return lin(a / 8.); }

void main() {
  vec2 fr = (uv - box.xy) / box.zw, p = crop.xy + fr * crop.zw;
  // The frame, with the element's own corner radius. The wall stays in it; his head may leave through
  // the top, and his hoodie comes out over the bottom edge and ends in a curve.
  vec2 half_ = vec2(aspect, 1.) * .5, fp = (fr - .5) * vec2(aspect, 1.), qd = abs(fp) - half_ + rad;
  float sdf = length(max(qd, 0.)) + min(max(qd.x, qd.y), 0.) - rad, frame = 1. - smoothstep(-fwidth(sdf), 0., sdf);
  float open = smoothstep(.5, .42, fr.y) * smoothstep(.02, 0., max(-fr.x, fr.x - 1.)), shown = max(frame, open);
  if (fr.y > .985) shown = 1. - smoothstep(.95, 1., length((fr - vec2(.58, .985)) / vec2(.43, .17)));
  float jit = hash(gl_FragCoord.xy + fract(t) * 31.);

  // Under the pointer he rises a little at the same size, and the wall moves in behind him.
  vec2 up = vec2(0, .052 * lift * crop.w), mv = mouse * PX; float dolly = 1. + .20 * lift;
  vec2 q0 = p + up; for (int i = 0; i < 3; i++) q0 = p + up - mv * 5. * (texture(tShape, q0).b - .5) * 2.;
  vec4 shape = texture(tShape, q0), part = texture(tParts, q0); float body = texture(tPhoto, q0).a * shown;
  float face = max(smoothstep(.10, .85, part.b) * (1. - part.r), smoothstep(.1, .5, part.a)), eye = smoothstep(.05, .5, part.a);
  float hold = 1. - .90 * face * body;             // his face never splits
  vec3 n; n.xy = mix(shape.rg, .5 * (textureLod(tShape, q0, 3.2).rg + textureLod(tShape, q0, 4.2).rg), face) * 2. - 1.;
  n.z = sqrt(max(0., 1. - dot(n.xy, n.xy)));
  // The room's own lamp is where it was in the photo, and leans toward the pointer.
  vec3 l0 = normalize(vec3(-.76, 1.1, .95)); vec2 lp = (ptr - FACE) * ASP * 3.4;
  vec3 l1 = normalize(mix(l0, vec3(lp.x, -lp.y + .25, .85), hov));
  float relit = clamp((max(0., dot(n, l1) * .6 + .4) + .25) / (max(0., dot(n, l0) * .6 + .4) + .25), .45, 1.7);
  vec2 D = S * PX + (p - FACE) * burst * .045;     // how far the spring holds the colours apart

  // ---- the thread: where it runs, how far its colours are apart, and how far this point is from it
  vec2 v = (p - FACE) * ASP, pu = (ptr - FACE) * ASP; float stir = length(S);
  float tilt = mix(-.17, clamp(-.30 + pu.x * .6, -.55, -.08), hov), y0 = mix(.218, pu.y - tilt * pu.x, hov), dx = v.x - pu.x;
  float sway = (noise(vec2(v.x * 5. - t * .20, t * .10)) - .5) * .030 + (noise(vec2(v.x * 12. - t * .33, 7. + t * .13)) - .5) * .008;
  sway += (exp(-dx * dx / .020) * S.y * 1.9 + sin(dx * 30.) * exp(-dx * dx / .045) * S.x * 1.1) * PX.y;
  float path = y0 + tilt * v.x + sway, enter = smoothstep(-.13, .20, v.x), join = 1. - smoothstep(.205, .318, v.x);
  float spread = enter * join * (.036 + .022 * hov + min(stir, 16.) * .0019 + min(abs(burst), 1.5) * .020);
  vec3 nn = mix(vec3(0, 0, 1), n, body); float onHim = v.y + (shape.b - .5) * .36 * body * .42 - nn.y * .014 * body - path, offHim = v.y - path;
  float reach = .040 + .022 * hov + min(stir, 18.) * .0062 + min(abs(burst), 1.6) * .075;

  // ---- him, one wavelength at a time
  // Skin takes light softly and never sparkles: any broad bright area that is neither hair nor hoodie.
  float skin = max(face, (1. - part.r) * (1. - part.g) * smoothstep(.030, .085, lum(lin(textureLod(tPhoto, q0, 4.6).rgb))));
  bool nobody = body < .002 && cover(q0, 5.) + cover(q0, 6.5) < .002;
  vec3 col = vec3(0), glint = vec3(0), sum = vec3(0);
  for (int i = 0; i < N; i++) { if (nobody) break;
    float l = ((float(i) + jit) / float(N)) * 2. - 1.; vec3 w = wave(l); sum += w;
    vec2 off = D * l * hold * .55, q = p - off + up - mv * 5. * (shape.b - .5) * 2.;
    vec4 c = texture(tPhoto, q); c.a *= shown; col += w * lin(c.rgb) * c.a;
    // Only what the camera saw glinting: detail brighter than its surroundings, near where this colour passes.
    vec2 g = q - off; vec4 c0 = texture(tPhoto, g); float b0 = lum(lin(c0.rgb)), hi = b0 - lum(lin(textureLod(tPhoto, g, 3.1).rgb));
    float spark = (smoothstep(.006, .16, hi) * (.10 + 1.5 * b0) + .10 * (1. - smoothstep(.35, .9, cover(g, 1.2)))) * (1. - skin) * c0.a * shown;
    float z = (onHim + l * spread) / reach; glint += w * spark * exp(-z * z); }
  sum = max(sum, vec3(1e-4)); col /= sum; glint /= sum;

  // ---- the light it gives off: a sharp band and a wide glow on him, a glow on the wall
  vec3 band = vec3(0), glow = vec3(0), wash = vec3(0), all = vec3(0); float width = mix(.0125, .0095, enter);
  for (int i = 0; i < 16; i++) { float l = (float(i) + jit) / 8. - 1.; vec3 w = wave(l); all += w;
    float a1 = (onHim + l * spread) / width, a2 = (onHim + l * spread) / .085, a3 = (offHim + l * spread) / .045;
    band += w * exp(-a1 * a1); glow += w * exp(-a2 * a2); wash += w * exp(-a3 * a3); }
  band = band / all * (1. + spread / width * .62); glow /= all; wash /= all;
  // the thread itself, nine fine strands that lie on top of each other wherever the light is white
  vec3 thread = vec3(0), whole = vec3(0); float apart = clamp(spread / .030, 0., 1.), fine = max(.00115, fwidth(p.y) * .95);
  for (int i = 0; i < 9; i++) { float k = float(i), l = k / 4. - 1.; vec3 w = mix(wave(l), vec3(.42), .20 * apart); whole += w;
    float dim = mix(1., .28 + 1.15 * smoothstep(.25, .8, noise(vec2(k * 5.7, v.x * 6. - t * .28))), apart);
    float a = (offHim + l * spread + (noise(vec2(v.x * 7. + t * .1, k * 3.3)) - .5) * .0075 * apart) / fine;
    thread += w * dim * (exp(-a * a) + .13 * exp(-a * a * .03)); }
  thread = thread / whole * mix(.95, 2.3, apart);
  // The first time he is seen, the thread draws itself in.
  float head = mix(-.62, .62, intro), drawn = smoothstep(0., .10, head - v.x), tip = exp(-pow((v.x - head) / .030, 2.)) * step(intro, .999);
  band *= drawn; glow *= drawn; glint *= drawn;
  wash = wash * drawn + tip * exp(-offHim * offHim / .0016) * .5; thread = thread * drawn + tip * exp(-offHim * offHim / 1.4e-5) * .9;

  // ---- put together
  float power = .80 + .35 * hov, facing = clamp(dot(nn, normalize(vec3(-.25, .35, .9))) * .9 + .2, .1, 1.1);
  float lamp = .30 + 1.05 * max(0., dot(nn, normalize(vec3(0, onHim, .050))));      // folds that face the thread light up
  float rim = 1. - smoothstep(.45, .98, cover(q0, 4.4)), graze = pow(1. - n.z, 1.4), shade = clamp(shape.a * 1.6, .25, 1.2);
  vec3 skinTone = lin(texture(tPhoto, q0).rgb);
  vec3 him = mix(col, vec3(lum(col)), .06) * mix(.62, .76, drawn) * mix(1., shade, mix(.48, .30, face)) * mix(1., relit, .6);
  him *= 1. + .24 * face;                          // his face is the brightest calm thing in the picture
  him *= 1. - .55 * smoothstep(.90, 1.17, fr.y);   // darker toward the hem
  him += (skinTone * 1.30 + .008) * band * facing * mix(1., .52, face) * (1. - .60 * eye) * power;
  him += (.035 + skinTone * 2.1) * glow * (graze * .45 + rim * .75) * lamp * power + skinTone * glow * lamp * .34 * (1. - .5 * eye) * (1. - .45 * face);
  him += glint * mix(2.6, 4.2, apart) * (.62 + .38 * hov + min(stir, 14.) * .030);
  vec3 room = vec3(.0029) + wall(FACE + (p - FACE) / dolly + mv * 14. / dolly, 1.5 + lift * 3.) * (wash * .42 * power + .012 * exp(-dot(v, v) * 5.)) + thread * power;
  float ends = smoothstep(.005, .075, uv.x) * smoothstep(.005, .062, 1. - uv.x) * smoothstep(0., .04, 1. - uv.y);
  vec3 page = max(thread * power - .02, 0.) * ends * ends * .8;                      // the thread runs a little way onto the page
  col = mix(mix(page, room, frame), him, body);
  float A = max(frame, body); if (A < 1.) A = max(A, clamp(max(col.r, max(col.g, col.b)) * 1.25, 0., 1.));
  col = mix(col, 1. - .32 * exp(-(col - .68) / .32), step(.68, col));
  col = pow(clamp(col / max(A, 1e-3), 0., 1.), vec3(1. / 2.2)) + (hash(gl_FragCoord.xy + fract(t) * 61.) - .5) * .022;
  o = vec4(clamp(col, 0., 1.) * A, A);
}`;

class LightPortrait extends HTMLElement {
  constructor() {
    super();
    const pct = x => x * 100 + "%";
    this.attachShadow({ mode: "open" }).innerHTML = `<style>
      /* A finger can still scroll the page and pinch to zoom from here. Sideways, it moves the light. */
      :host { display: block; position: relative; aspect-ratio: 1; touch-action: pan-y pinch-zoom;
        user-select: none; -webkit-user-select: none; -webkit-tap-highlight-color: transparent; }
      canvas { position: absolute; pointer-events: none; opacity: 0; transition: opacity .35s;
        left: -${pct(SPILL.l)}; top: -${pct(SPILL.t)}; width: ${pct(SPILL.w)}; height: ${pct(SPILL.h)}; }
      slot { border-radius: inherit; }
      ::slotted(img) { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; border-radius: inherit; transition: opacity .35s; }
      :host([live]) canvas { opacity: 1; } :host([live]) ::slotted(img) { opacity: 0; pointer-events: none; }
    </style><slot></slot><canvas aria-hidden="true"></canvas>`;
    this.canvas = this.shadowRoot.querySelector("canvas");
  }

  async connectedCallback() {
    if (this.gl) { this.watch(); return; }
    const gl = this.canvas.getContext("webgl2", { alpha: true, premultipliedAlpha: true, antialias: false });
    if (!gl) return;
    this.gl = gl;
    this.calm = matchMedia("(prefers-reduced-motion: reduce)");
    // If the graphics driver gives up, the plain picture comes back.
    this.canvas.addEventListener("webglcontextlost", () => {
      this.ready = false; cancelAnimationFrame(this.raf); this.raf = 0; this.removeAttribute("live");
    });
    try { this.program(); await this.load(); } catch (e) { console.warn("light-portrait:", e.message); return; }
    this.now = { px: 0.545, py: 0.402, mx: 0, my: 0, hov: 0, t: 0, sx: 0, sy: 0, vx: 0, vy: 0, burst: 0, bv: 0 };
    this.aim = { px: 0.545, py: 0.402, mx: 0, my: 0, hov: 0 };
    this.nudge = 3.6; this.until = 0; this.quality = 1; this.slow = 0; this.pace = 0.016; this.shown = 0; this.intro = this.calm.matches ? 1 : 0;
    this.ready = true;
    this.listen();
    this.watch();
  }

  disconnectedCallback() {
    this.seen?.disconnect(); this.sized?.disconnect(); cancelAnimationFrame(this.raf); this.raf = 0;
  }

  watch() {
    this.seen = new IntersectionObserver(([e]) => { this.visible = e.isIntersecting; this.wake(); });
    this.sized = new ResizeObserver(() => this.wake());
    this.seen.observe(this); this.sized.observe(this);
  }

  program() {
    const gl = this.gl, p = gl.createProgram();
    for (const [type, code] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]]) {
      const s = gl.createShader(type); gl.shaderSource(s, code); gl.compileShader(s); gl.attachShader(p, s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS) && !gl.isContextLost()) throw new Error(gl.getShaderInfoLog(s));
    }
    gl.bindAttribLocation(p, 0, "a"); gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p) || "the shader did not link");
    gl.useProgram(p);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    this.u = {};
    for (let i = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i--;) {
      const name = gl.getActiveUniform(p, i).name; this.u[name] = gl.getUniformLocation(p, name);
    }
  }

  // LIVE holds a JSON index ({name: [offset, length]}) and the pictures it names, one after another.
  async load() {
    const r = await fetch(this.getAttribute("src"));
    if (!r.ok) throw new Error("HTTP " + r.status);
    const buf = await r.arrayBuffer(), v = new DataView(buf);
    const text = (o, n) => new TextDecoder().decode(new Uint8Array(buf, o, n));
    let at = 12;
    while (at + 8 <= buf.byteLength && text(at, 4) !== "LIVE") { const n = v.getUint32(at + 4, true); at += 8 + n + (n & 1); }
    if (at + 8 > buf.byteLength) throw new Error("the picture has lost its LIVE chunk: was it re-encoded?");
    const head = v.getUint32(at + 8, true), index = JSON.parse(text(at + 12, head)), base = at + 12 + head;
    const picture = name => createImageBitmap(new Blob([new Uint8Array(buf, base + index[name][0], index[name][1])], { type: "image/webp" }),
      { premultiplyAlpha: "none", colorSpaceConversion: "none" });
    const [photo, maps, wall] = await Promise.all(["photo", "maps", "wall"].map(picture));
    // maps is a grey sheet of eight, two across: normal x, normal y / depth, shading / hoodie, hair / skin, eyes.
    const w = maps.width / 2, h = maps.height / 4;
    const sheet = Object.assign(document.createElement("canvas"), { width: maps.width, height: maps.height });
    const g = sheet.getContext("2d", { willReadFrequently: true }); g.drawImage(maps, 0, 0);
    const px = g.getImageData(0, 0, maps.width, maps.height).data;
    const four = first => {
      const out = new Uint8Array(w * h * 4);
      for (let k = 0; k < 4; k++) {
        const x0 = ((first + k) % 2) * w, y0 = ((first + k) >> 1) * h;
        for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) out[(y * w + x) * 4 + k] = px[((y0 + y) * maps.width + x0 + x) * 4];
      }
      return out;
    };
    this.texture(0, "tPhoto", photo); this.texture(1, "tShape", four(0), w, h);
    this.texture(2, "tParts", four(4), w, h); this.texture(3, "tWall", wall);
  }

  texture(unit, name, src, w, h) {
    const gl = this.gl, T = gl.TEXTURE_2D;
    gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(T, gl.createTexture());
    gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE);
    if (w) gl.texImage2D(T, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, src);
    else gl.texImage2D(T, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, src);
    gl.generateMipmap(T);
    gl.texParameteri(T, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(T, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texParameteri(T, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR); gl.texParameteri(T, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.uniform1i(this.u[name], unit);
  }

  // The part of the artwork the frame shows: his whole head with a little room above it.
  crop() {
    const ratio = this.clientWidth / Math.max(1, this.clientHeight), m = 30;
    const h = Math.min(H - 120 - m, (W - 2 * m) / ratio), w = h * ratio;
    const x = Math.min(Math.max(0.545 * W - w / 2, m), W - m - w), y = Math.min(Math.max(88, 0.402 * H - h * 0.56), H - m - h);
    return [x / W, y / H, w / W, h / H];
  }

  // One pointer at a time leads the light: the newest, and never a second finger.
  listen() {
    const on = (type, act) => this.addEventListener(type, act), mine = e => e.pointerId === this.lead;
    const pluck = () => { if (!this.calm.matches) this.now.bv += 9; this.wake(); };
    on("pointerenter", e => this.follow(e));
    on("pointermove", e => this.follow(e));
    on("pointerdown", e => {
      if (!mine(e)) return;
      this.from = [e.clientX, e.clientY];
      if (e.pointerType !== "touch") pluck();      // a finger may be starting to scroll, so it plucks on a tap instead
    });
    on("pointerup", e => {
      if (!mine(e)) return;
      this.lifted = e.timeStamp;
      if (e.pointerType === "touch" && this.from && Math.hypot(e.clientX - this.from[0], e.clientY - this.from[1]) < 10) pluck();
    });
    // The browser took the finger to scroll or zoom. Touch events go on through a scroll, so the light stays under the
    // finger while the page moves. It doesn't ring then, and it lets go if the finger goes quiet, until it moves again, or if a second one lands.
    on("pointercancel", e => {
      if (!mine(e)) return;
      if (e.pointerType !== "touch" || this.calm.matches) return this.release();
      this.lead = null; this.scrolling = true; this.hold(1100);
    });
    const quiet = { passive: true };
    this.addEventListener("touchmove", e => {
      if (!this.scrolling) return;
      if (e.touches.length > 1) { this.scrolling = false; return this.release(); }
      this.last = null; this.place(e.touches[0]); this.hold(1100);
    }, quiet);
    for (const type of ["touchend", "touchcancel"]) this.addEventListener(type, () => {
      if (this.scrolling) { this.scrolling = false; this.hold(250); }
    }, quiet);
    on("pointerleave", e => {
      if (!mine(e)) return;
      // A finger or pen leaves the moment it lifts. The light waits there a little, or a tap would show nothing.
      // Slipping off the edge gets a few frames to come back, so skimming it doesn't drop the light.
      const tapped = e.pointerType !== "mouse" && e.timeStamp - this.lifted < 60;
      this.lead = null; this.hold(tapped ? 1100 : 150);
    });
    this.calm.addEventListener("change", () => this.wake());
  }

  follow(e) {
    if (!e.isPrimary) return;
    if (e.pointerId !== this.lead) { this.lead = e.pointerId; this.last = this.from = null; this.lifted = -1e9; this.scrolling = false; }
    this.place(e);
  }

  // Where the light goes, from a pointer or a touch.
  place(e) {
    // A finger keeps its hold when it slides off the edge, so the light stops there.
    const r = this.getBoundingClientRect(), unit = v => Math.min(1, Math.max(0, v)), c = this.crop();
    const x = unit((e.clientX - r.left) / r.width), y = unit((e.clientY - r.top) / r.height);
    Object.assign(this.aim, { hov: 1, mx: x * 2 - 1, my: y * 2 - 1, px: c[0] + x * c[2], py: c[1] + y * c[3] });
    if (this.now.hov < 0.05) { this.now.px = this.aim.px; this.now.py = this.aim.py; }
    if (this.last && !this.calm.matches) { this.now.vx += (x - this.last[0]) * 620; this.now.vy += (y - this.last[1]) * 420; }
    this.last = [x, y]; this.nudge = 6.5; this.until = 0; this.wake();
  }

  // Keep the light where it is for a moment. By the clock, not by frames, or a slow phone would hold on for longer.
  hold(ms) { this.until = performance.now() + ms; this.wake(); }

  release() {
    this.lead = this.last = null; this.until = 0;
    Object.assign(this.aim, { hov: 0, mx: 0, my: 0 }); this.wake();
  }

  wake() {
    if (this.raf || !this.ready || !this.visible) return;
    this.time = 0; this.raf = requestAnimationFrame(n => this.frame(n));
  }

  frame(time) {
    this.raf = 0;
    const { gl, u, now, aim } = this, calm = this.calm.matches;
    const gap = this.time ? (time - this.time) / 1000 : 0.016, dt = Math.min(0.05, gap); this.time = time;
    // A slow device gets fewer pixels, not fewer frames. If that doesn't make it faster, it's the screen or a battery
    // saver that holds the pace, and the pixels come back for good.
    this.pace += (gap - this.pace) * 0.1;
    this.slow = Math.max(0, this.slow + (gap > 0.024 ? 1 : -0.5));
    if (this.slow > 40 && !this.settled) {
      if (this.quality > 0.6) { this.before ??= this.pace; this.quality *= 0.75; }
      else { this.settled = true; if (this.pace > this.before * 0.85) this.quality = 1; }
      this.slow = 0;
    }

    now.t += dt;
    if (this.until && performance.now() >= this.until) this.release();
    // Asked for less motion, now or halfway through: whatever was moving stops where it rests.
    if (calm) { Object.assign(now, { mx: 0, my: 0, sx: 0, sy: 0, vx: 0, vy: 0, burst: 0, bv: 0 }); this.intro = 1; }
    const ease = (k, to, rate) => { now[k] += (to - now[k]) * (1 - Math.exp(-dt * rate)); };
    ease("hov", aim.hov, calm ? 20 : 4.2); ease("px", aim.px, 10); ease("py", aim.py, 10);
    if (!calm) { ease("mx", aim.mx, 5); ease("my", aim.my, 5); }
    // The string: loose enough to swing past the middle, so the colours cross before they settle.
    for (let i = 0, d = dt / 4; i < 4; i++) {
      now.vx += (-150 * now.sx - 7.5 * now.vx) * d; now.vy += (-150 * now.sy - 7.5 * now.vy) * d;
      now.sx += now.vx * d; now.sy += now.vy * d;
      now.bv += (-120 * now.burst - 6 * now.bv) * d; now.burst += now.bv * d;
    }
    const far = Math.hypot(now.sx, now.sy); if (far > 26) { now.sx *= 26 / far; now.sy *= 26 / far; }
    if (this.intro < 1) {
      this.shown += dt / 1.9; const e = Math.min(1, Math.max(0, this.shown - 0.12) / 0.88);
      this.intro = e < 0.5 ? 2 * e * e : 1 - Math.pow(2 - 2 * e, 2) / 2;
    }
    // Left alone, it stirs on the same beat as the heart above.
    this.nudge -= dt; if (this.nudge < 0 && !calm && !aim.hov) { this.nudge = 6.5; now.vx += 46; }

    const cw = this.clientWidth, ch = this.clientHeight, q = Math.min(devicePixelRatio || 1, 2) * this.quality;
    const w = Math.max(1, Math.round(cw * SPILL.w * q)), h = Math.max(1, Math.round(ch * SPILL.h * q));
    if (this.canvas.width !== w || this.canvas.height !== h) { this.canvas.width = w; this.canvas.height = h; }
    const radius = parseFloat(getComputedStyle(this).borderTopLeftRadius) / ch || 0;
    gl.viewport(0, 0, w, h);
    gl.uniform4fv(u.crop, this.crop()); gl.uniform4f(u.box, SPILL.l / SPILL.w, SPILL.t / SPILL.h, 1 / SPILL.w, 1 / SPILL.h);
    gl.uniform2f(u.ptr, now.px, now.py); gl.uniform2f(u.mouse, now.mx, now.my); gl.uniform2f(u.S, now.sx, now.sy);
    gl.uniform1f(u.t, calm ? 3 : now.t % 900); gl.uniform1f(u.hov, now.hov); gl.uniform1f(u.lift, calm ? 0 : now.hov); gl.uniform1f(u.aspect, cw / ch); gl.uniform1f(u.rad, radius);
    gl.uniform1f(u.burst, now.burst); gl.uniform1f(u.intro, this.intro);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    this.toggleAttribute("live", true);
    const still = calm && !this.until && Math.abs(aim.hov - now.hov) < 0.002 && Math.abs(aim.px - now.px) + Math.abs(aim.py - now.py) < 0.001;
    if (this.visible && !still) this.raf = requestAnimationFrame(n => this.frame(n));
  }
}
customElements.define("light-portrait", LightPortrait);
})();

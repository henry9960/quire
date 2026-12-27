// A cover, lifted off its page to look at. It floats above the page, leans after the pointer, bends when it is pulled, springs back, and can be copied as a picture.
import { h, icon } from './ui.js';

const VERTEX = `#version 300 es
in vec2 p; uniform vec2 size, view, at, along, pivot, lean; uniform float bend; out vec2 uv; out vec3 n, where;
void main() {
  vec2 q = p * size; float s = dot(q - pivot, along), a = s * bend, went = abs(bend) < 1e-6 ? s : sin(a) / bend, up = abs(bend) < 1e-6 ? 0. : (1. - cos(a)) / bend;
  vec3 v = vec3(q + along * (went - s), up); n = vec3(-sin(a) * along, cos(a));
  mat3 y = mat3(cos(lean.y), 0, -sin(lean.y), 0, 1, 0, sin(lean.y), 0, cos(lean.y)), x = mat3(1, 0, 0, 0, cos(lean.x), sin(lean.x), 0, -sin(lean.x), cos(lean.x));
  v = x * y * v; n = x * y * n; uv = p + .5; where = v;
  float w = (1500. - v.z) / 1500.;
  gl_Position = vec4((at.x + v.x / w) * 2. / view.x * w, -(at.y + v.y / w) * 2. / view.y * w, -v.z / 3000. * w, w);
}`;
const FRAGMENT = `#version 300 es
precision highp float; in vec2 uv; in vec3 n, where; uniform sampler2D art; uniform vec2 size; uniform float round_, open; out vec4 color;
void main() {
  vec2 d = abs(uv - .5) * size - size * .5 + round_; float edge = length(max(d, 0.)) + min(max(d.x, d.y), 0.) - round_, a = 1. - smoothstep(-.8, .4, edge);
  vec3 m = normalize(gl_FrontFacing ? n : -n), l = normalize(vec3(-.35, -.55, 1.)), eye = normalize(vec3(0, 0, 1500) - where);
  vec3 c = gl_FrontFacing ? texture(art, uv).rgb : vec3(.9, .88, .84);
  float lit = .42 + .58 * max(dot(m, l), 0.) / l.z, shine = pow(max(dot(reflect(-l, m), eye), 0.), 26.) * .34;
  c = c * mix(1., lit, open) + shine * open; color = vec4(c, 1) * a;
}`;
const still = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
// Asked for as the page asks for everything else, because Quire answers nothing under /api/ that a book could have asked.
export const fetchPicture = async src => { const r = await fetch(src, { headers: { 'X-Quire': '1' } }); if (!r.ok) throw new Error(); return r.blob(); };
async function load(src) {
  const url = URL.createObjectURL(await fetchPicture(src));
  try { return await new Promise((yes, no) => { const i = new Image(); i.onload = () => yes(i); i.onerror = no; i.src = url; }); } finally { URL.revokeObjectURL(url); }
}

// A sheet of small squares with the picture on it, or null where the computer can't draw one.
function sheet(canvas, picture) {
  const gl = canvas.getContext('webgl2', { alpha: true, antialias: true, premultipliedAlpha: true });
  if (!gl) return null;
  const program = gl.createProgram();
  for (const [kind, text] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]]) { const s = gl.createShader(kind); gl.shaderSource(s, text); gl.compileShader(s); gl.attachShader(program, s); }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null;
  gl.useProgram(program);
  const W = 40, H = 56, points = [], corners = [];
  for (let y = 0; y <= H; y++) for (let x = 0; x <= W; x++) points.push(x / W - .5, y / H - .5);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) { const i = y * (W + 1) + x; corners.push(i, i + W + 1, i + 1, i + 1, i + W + 1, i + W + 2); }
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(points), gl.STATIC_DRAW);
  gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(corners), gl.STATIC_DRAW);
  const p = gl.getAttribLocation(program, 'p'); gl.enableVertexAttribArray(p); gl.vertexAttribPointer(p, 2, gl.FLOAT, false, 0, 0);
  gl.bindTexture(gl.TEXTURE_2D, gl.createTexture()); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, picture); gl.generateMipmap(gl.TEXTURE_2D);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
  for (const side of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, side, gl.CLAMP_TO_EDGE);
  gl.enable(gl.DEPTH_TEST); gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA); gl.frontFace(gl.CCW);
  const at = name => gl.getUniformLocation(program, name);
  const spots = Object.fromEntries(['size', 'view', 'at', 'along', 'pivot', 'lean', 'bend', 'round_', 'open'].map(k => [k, at(k)]));
  return {
    draw(now) {
      const dpr = Math.min(devicePixelRatio || 1, 2), w = Math.round(innerWidth * dpr), hi = Math.round(innerHeight * dpr);
      if (canvas.width !== w || canvas.height !== hi) { canvas.width = w; canvas.height = hi; }
      gl.viewport(0, 0, w, hi); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.uniform2f(spots.view, innerWidth, innerHeight);
      for (const k of ['size', 'at', 'along', 'pivot', 'lean']) gl.uniform2f(spots[k], ...now[k]);
      for (const k of ['bend', 'round_', 'open']) gl.uniform1f(spots[k], now[k]);
      gl.drawElements(gl.TRIANGLES, corners.length, gl.UNSIGNED_SHORT, 0);
    },
    end: () => gl.getExtension('WEBGL_lose_context')?.loseContext(),
  };
}

// el is the cover on the page, and src the same picture from Quire itself, which may then be drawn and copied.
export function closeup(el, src, title) {
  if (!el?.naturalWidth || document.querySelector('dialog.closeup')) return;
  const flat = h('img', { class: 'flat', src: el.currentSrc || el.src, alt: `The cover of ${title}`, draggable: 'false' }), canvas = h('canvas', { 'aria-hidden': 'true' }), dim = h('div', { class: 'dim' }), shade = h('div', { class: 'shade' });
  const word = h('span', { 'aria-live': 'polite' }, 'Copy cover'), copy = h('button', { onclick: take }, icon('copy'), word);
  const box = h('dialog', { class: 'closeup', 'aria-label': `The cover of ${title}`, oncancel: e => { e.preventDefault(); shut(); } }, dim, shade, flat, canvas, h('div', { class: 'foot' }, copy, h('button', { onclick: shut }, 'Close')));
  const picture = load(src);
  let made = null, frame = 0, float = 0, last = 0, closing = false, held = null, ratio = el.naturalWidth / el.naturalHeight;
  // Everything that moves is a weight on a spring: where it is, how fast it goes, and where it wants to be.
  const spring = (stiff, damp) => ({ x: 0, v: 0, to: 0, stiff, damp });
  const go = { open: spring(190, 24), bend: spring(210, 11), rx: spring(120, 15), ry: spring(120, 15), x: spring(150, 17), y: spring(150, 17) };
  let along = [1, 0], pivot = [0, 0];

  const measure = () => {
    const r = el.isConnected ? el.getBoundingClientRect() : { left: innerWidth / 2 - 40, top: innerHeight / 2, width: 80, height: 80 / ratio };
    const tall = Math.min(innerHeight * .68, 700, innerWidth * .8 / ratio);
    return { from: { w: r.width, h: r.height, x: r.left + r.width / 2 - innerWidth / 2, y: r.top + r.height / 2 - innerHeight / 2 }, to: { w: tall * ratio, h: tall, x: 0, y: -22 } };
  };
  function draw() {
    const { from, to } = measure(), o = go.open.x, mix = k => from[k] + (to[k] - from[k]) * o, size = [mix('w'), mix('h')], calm = still() || held ? 0 : o, sway = Math.sin(performance.now() / 900), at = [mix('x') + go.x.x, mix('y') + go.y.x + (float += (sway * 7 * calm - float) * .08)];
    dim.style.opacity = Math.min(Math.max(o, 0), 1); box.style.setProperty('--open', Math.min(Math.max(o, 0), 1));
    const place = `translate(${at[0] + innerWidth / 2 - size[0] / 2}px, ${at[1] + innerHeight / 2 - size[1] / 2}px)`;
    Object.assign(shade.style, { width: `${size[0]}px`, height: `${size[1]}px`, transform: `${place} translateY(${26 * o - float * 1.6}px) scale(${.95 - Math.min(Math.abs(go.bend.x), 1.6) * .08})` });
    if (made) return made.draw({ size, at, along, pivot: pivot.map((v, i) => v * size[i]), lean: [go.rx.x + float * .004, go.ry.x + Math.sin(performance.now() / 1300) * .035 * calm + Math.sin(Math.min(Math.max(o, 0), 1) * Math.PI) * -.3], bend: go.bend.x / size[1] * 2, round_: 7, open: Math.min(Math.max(o, 0), 1) });
    Object.assign(flat.style, { width: `${size[0]}px`, height: `${size[1]}px`, transform: place });
  }
  function step(t) {
    let left = Math.min((t - last) / 1000 || .016, .12); last = t;
    for (; left > 0; left -= .004) for (const s of Object.values(go)) { const dt = Math.min(left, .004); s.v += ((s.to - s.x) * s.stiff - s.v * s.damp) * dt; s.x += s.v * dt; }
    if (closing && go.open.x < .015) return gone();
    const rest = still() && Object.values(go).every(s => Math.abs(s.v) < .002 && Math.abs(s.to - s.x) < .0008);
    if (rest) for (const s of Object.values(go)) { s.x = s.to; s.v = 0; }
    draw();
    frame = rest ? 0 : requestAnimationFrame(step);
  }
  function wake() {
    if (still()) { for (const s of Object.values(go)) { s.x = s.to; s.v = 0; } if (closing) return gone(); return draw(); }
    if (!frame) { last = performance.now(); frame = requestAnimationFrame(step); }
  }
  function gone() { cancelAnimationFrame(frame); removeEventListener('resize', draw); el.style.visibility = ''; made?.end(); box.close(); box.remove(); }
  function shut() { if (closing) return; closing = true; held = null; box.classList.add('leaving'); for (const s of Object.values(go)) s.to = 0; go.open.damp = 30; wake(); }

  const middle = e => { const { to } = measure(); return [(e.clientX - innerWidth / 2 - to.x) / to.w, (e.clientY - innerHeight / 2 - to.y) / to.h, to]; };
  const inside = ([x, y]) => Math.abs(x) < .5 && Math.abs(y) < .5;
  box.addEventListener('pointerdown', e => {
    if (e.button || closing || e.target.closest('button')) return;
    const at = middle(e);
    if (!inside(at)) return shut();
    e.preventDefault(); box.setPointerCapture(e.pointerId); held = { x: e.clientX, y: e.clientY, at }; pivot = [at[0] * -.4, at[1] * -.4]; box.classList.add('held');
  });
  box.addEventListener('pointermove', e => {
    if (closing || still()) return;
    const at = middle(e), over = inside(at);
    box.classList.toggle('over', over);
    if (held) {  // pulled towards its middle the edges rise, and pulled away from it they fall back
      const x = e.clientX - held.x, y = e.clientY - held.y, far = Math.hypot(x, y), to = at[2];
      if (far > 2) { along = [x / far, y / far]; go.bend.to = Math.min(far / (to.h * .55), 1) * 1.25 * (x * held.at[0] + y * held.at[1] > 0 ? -1 : 1); }
      go.x.to = x * .16; go.y.to = y * .16; go.ry.to = x / to.w * .3; go.rx.to = -y / to.h * .3;
    } else { go.ry.to = over ? at[0] * .42 : 0; go.rx.to = over ? -at[1] * .34 : 0; }
    wake();
  });
  const release = () => { if (!held) return; held = null; box.classList.remove('held'); for (const k of ['bend', 'x', 'y', 'rx', 'ry']) go[k].to = 0; wake(); };
  box.addEventListener('pointerup', release); box.addEventListener('pointercancel', release);
  box.addEventListener('keydown', e => { e.stopPropagation(); if (e.key.toLowerCase() === 'c' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); take(); } });

  let again;
  async function take() {
    const png = picture.then(i => new Promise((yes, no) => { const c = h('canvas', { width: i.naturalWidth, height: i.naturalHeight }); c.getContext('2d').drawImage(i, 0, 0); c.toBlob(b => b ? yes(b) : no(new Error()), 'image/png'); }));
    try { await navigator.clipboard.write([new ClipboardItem({ 'image/png': png })]); word.textContent = 'Copied'; } catch { word.textContent = 'Couldn\u2019t copy it'; }
    clearTimeout(again); again = setTimeout(() => { word.textContent = 'Copy cover'; }, 1800);
  }

  document.body.append(box); box.showModal(); copy.focus({ focusVisible: false });
  addEventListener('resize', draw);
  draw(); el.style.visibility = 'hidden';
  go.open.to = 1; wake();
  picture.then(i => { if (closing) return; ratio = i.naturalWidth / i.naturalHeight; made = sheet(canvas, i); if (made) { flat.style.opacity = 0; wake(); draw(); } }, () => { copy.hidden = true; });
}

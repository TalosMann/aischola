// Poincaré ball (Phase C-1, redesigned after the HyperScholar reference):
// wireframe sphere, glowing canvas labels, geodesic center→topic lines, neon-on-
// navy palette. Renders /student/structure; click a topic (node or right-hand
// list) to start a lesson on it. Three.js is loaded as an ES module from a CDN
// (needs network at page load; vendor locally + change the URL for offline).
import * as THREE from 'https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.js';

const PALETTE = [0x05d8f0, 0x9d5cf5, 0x10d4a4, 0xf9c94e, 0xfb7185, 0x4ab0cc, 0x7a44d0, 0x0aaa82];
const HEX     = ['#05d8f0', '#9d5cf5', '#10d4a4', '#f9c94e', '#fb7185', '#4ab0cc', '#7a44d0', '#0aaa82'];

// Mastery ladder → colour (cool → warm, gold crown for scholar). Keyed to
// assessment.diagnostic.MASTERY_LEVELS.
const MASTERY = {
  not_learnt:   { hex: '#36506a', label: 'Not learnt' },
  beginner:     { hex: '#7a44d0', label: 'Beginner' },
  intermediate: { hex: '#05d8f0', label: 'Intermediate' },
  master:       { hex: '#10d4a4', label: 'Master' },
  scholar:      { hex: '#f9c94e', label: 'Scholar' },
};
const hexInt = h => parseInt(h.replace('#', ''), 16);

function fibSphere(n) {
  const p = [], phi = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < n; i++) {
    const y = n === 1 ? 0.15 : 1 - (i / (n - 1)) * 2;
    const r = Math.sqrt(Math.max(0, 1 - y * y)), t = phi * i;
    p.push(new THREE.Vector3(Math.cos(t) * r, y, Math.sin(t) * r));
  }
  return p;
}
function slerp(a, b, t) {
  const an = a.clone().normalize(), bn = b.clone().normalize();
  const d = Math.max(-1, Math.min(1, an.dot(bn))), th = Math.acos(d);
  if (Math.abs(th) < 1e-3) return an;
  const s = Math.sin(th);
  return an.multiplyScalar(Math.sin((1 - t) * th) / s)
           .add(bn.multiplyScalar(Math.sin(t * th) / s));
}

function startLesson(title, topicId) {
  // Clicking a node/topic SELECTS it (fills the search box + remembers its id);
  // the student then presses ▶ Learn or Practice. It does not auto-launch.
  if (typeof window.selectTopic === 'function') {
    window.selectTopic(title, topicId);
    return;
  }
  const topic = document.getElementById('topic');
  if (topic) { topic.value = title; if (topicId) topic.dataset.topicId = topicId; }
}

export async function renderPoincare(container) {
  // Tear down a previous render (stops its animation loop + window listeners)
  // so re-rendering — e.g. to recolour after a diagnostic — doesn't leak.
  if (container.__poincareCleanup) container.__poincareCleanup();

  const listEl = document.getElementById('topic-list');
  let data, mastery = {};
  try { data = await (await fetch('/student/structure')).json(); }
  catch (e) { container.textContent = 'Could not load the topic map.'; return; }
  try { mastery = (await (await fetch('/student/mastery')).json()).mastery || {}; }
  catch (e) { mastery = {}; }

  const raw = (data && data.nodes) || [];
  const byId = {}; raw.forEach(n => byId[n.id] = n);
  const topics = raw.filter(n => n.kind === 'topic');
  if (!topics.length) {
    container.innerHTML = '<div style="color:#36506a;padding:26px;font-family:monospace;' +
      'font-size:13px">No topic map yet — a teacher uploads a corpus, then clicks ' +
      '<b>Build topic map</b> on the dashboard.</div>';
    if (listEl) listEl.innerHTML = '<li class="muted" style="color:#36506a">No topics yet.</li>';
    return;
  }

  const fundamentals = topics.filter(t => byId[t.parent] && byId[t.parent].kind === 'corpus');
  const subs = {};
  topics.forEach(t => {
    if (byId[t.parent] && byId[t.parent].kind === 'topic')
      (subs[t.parent] = subs[t.parent] || []).push(t);
  });

  // ── render-node model with positions + colors ──────────────────────────────
  const corpusName = (raw.find(n => n.kind === 'corpus') || {}).title || 'Corpus';
  const center = { label: corpusName, summary: 'Your classroom material.',
                   color: 0x05d8f0, hex: '#05d8f0', isCenter: true, level: 0,
                   pos: new THREE.Vector3(0, 0, 1), topic: null };
  const rn = [center];
  const fpts = fibSphere(Math.max(fundamentals.length, 1));
  // A fundamental's colour = its mastery level if the student has been assessed
  // on it; otherwise the neutral concept palette.
  const masteryOf = t => mastery[t.id];
  fundamentals.forEach((t, i) => {
    const mk = masteryOf(t);
    const hex = mk ? (MASTERY[mk.level] || MASTERY.not_learnt).hex : HEX[i % HEX.length];
    const color = hexInt(hex);
    const p = fpts[i].clone().normalize();
    const mnote = mk ? `Mastery: ${(MASTERY[mk.level] || {}).label || mk.level}` : '';
    rn.push({ label: t.title, summary: [t.summary, mnote].filter(Boolean).join(' · '),
              color, hex, isCenter: false, level: 1, pos: p, parent: center.pos,
              topic: t.title, topicId: t.id });
    (subs[t.id] || []).forEach((s, j) => {
      const tan = new THREE.Vector3(-p.y, p.x, 0.0001).normalize();
      const sp = p.clone().add(tan.multiplyScalar(0.28 + 0.06 * j))
                  .add(new THREE.Vector3(0, 0.1 * (j % 2 ? 1 : -1), 0)).normalize();
      rn.push({ label: s.title, summary: s.summary || '', color, hex, isCenter: false,
                level: 2, pos: sp, parent: p, topic: s.title, topicId: s.id });
    });
  });

  // ── right-hand list: top-10 fundamentals (with mastery, when assessed) ──────
  if (listEl) {
    listEl.innerHTML = '';
    fundamentals.slice(0, 10).forEach((t, i) => {
      const mk = mastery[t.id];
      const hex = mk ? (MASTERY[mk.level] || MASTERY.not_learnt).hex : HEX[i % HEX.length];
      const li = document.createElement('li');
      li.className = 'topic-item';
      li.style.borderLeftColor = hex;
      const level = mk ? `<span class="lvl" style="color:${hex}">` +
                         `${(MASTERY[mk.level] || {}).label || mk.level}</span>` : '';
      li.innerHTML = `<span class="dot" style="background:${hex}"></span>` +
                     `<span class="t">${t.title}</span>${level}`;
      li.title = t.summary || '';
      li.onclick = () => startLesson(t.title, t.id);
      listEl.appendChild(li);
    });
    if (!fundamentals.length) listEl.innerHTML = '<li class="muted" style="color:#36506a">No topics.</li>';
  }

  // Mastery legend — only meaningful once a diagnostic has run.
  const legendEl = document.getElementById('mastery-legend');
  if (legendEl) {
    const assessed = Object.keys(mastery).length > 0;
    legendEl.innerHTML = assessed
      ? '<div class="lg-title">Mastery</div>' +
        Object.values(MASTERY).map(m =>
          `<span class="lg-item"><span class="dot" style="background:${m.hex}"></span>${m.label}</span>`).join('')
      : '';
  }

  // ── three.js scene ─────────────────────────────────────────────────────────
  let W = container.clientWidth || 640, H = container.clientHeight || 460;
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(55, W / H, 0.1, 100);
  camera.position.z = 3.15;
  const ZMIN = 1.5, ZMAX = 7;
  const zoom = d => { camera.position.z = Math.max(ZMIN, Math.min(ZMAX, camera.position.z + d)); };
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setSize(W, H); renderer.setClearColor(0, 0);
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  container.innerHTML = '';
  container.style.position = 'relative';
  container.appendChild(renderer.domElement);

  const lc = document.createElement('canvas');
  lc.width = W; lc.height = H;
  Object.assign(lc.style, { position: 'absolute', top: 0, left: 0, pointerEvents: 'none' });
  container.appendChild(lc);
  const lx = lc.getContext('2d');

  const g = new THREE.Group(); scene.add(g);
  g.add(new THREE.Mesh(new THREE.SphereGeometry(1, 64, 64),
    new THREE.MeshPhongMaterial({ color: 0x020e1f, transparent: true, opacity: 0.92, shininess: 20 })));
  g.add(new THREE.Mesh(new THREE.SphereGeometry(1.08, 32, 32),
    new THREE.MeshBasicMaterial({ color: 0x051a38, transparent: true, opacity: 0.2, side: THREE.BackSide })));
  const grid = () => new THREE.LineBasicMaterial({ color: 0x0b2d58, transparent: true, opacity: 0.42 });
  [-60, -30, 0, 30, 60].forEach(lat => {
    const pts = [], phi = (90 - lat) * Math.PI / 180;
    for (let i = 0; i <= 72; i++) { const t = i / 72 * 2 * Math.PI;
      pts.push(new THREE.Vector3(Math.sin(phi) * Math.cos(t), Math.cos(phi), Math.sin(phi) * Math.sin(t))); }
    g.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), grid()));
  });
  for (let lon = 0; lon < 360; lon += 30) {
    const pts = [], t = lon * Math.PI / 180;
    for (let i = 0; i <= 64; i++) { const p = i / 64 * Math.PI;
      pts.push(new THREE.Vector3(Math.sin(p) * Math.cos(t), Math.cos(p), Math.sin(p) * Math.sin(t))); }
    g.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), grid()));
  }

  const meshes = [];
  rn.forEach(nd => {
    const p = nd.pos.clone().multiplyScalar(1.02);
    const m = new THREE.Mesh(new THREE.SphereGeometry(nd.isCenter ? 0.075 : nd.level === 1 ? 0.042 : 0.03, 16, 16),
      new THREE.MeshBasicMaterial({ color: nd.color }));
    m.position.copy(p); m.userData = nd; g.add(m); meshes.push(m);
    if (nd.isCenter) {
      const h = new THREE.Mesh(new THREE.SphereGeometry(0.15, 16, 16),
        new THREE.MeshBasicMaterial({ color: nd.color, transparent: true, opacity: 0.15 }));
      h.position.copy(p); g.add(h);
    }
    if (nd.parent) {
      const ap = [];
      for (let i = 0; i <= 28; i++) ap.push(slerp(nd.parent, nd.pos, i / 28).multiplyScalar(1.02));
      const dist = nd.pos.distanceTo(nd.parent);
      const op = Math.max(0.04, (nd.level === 1 ? 0.34 : 0.22) - dist * 0.09);
      g.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(ap),
        new THREE.LineBasicMaterial({ color: nd.color, transparent: true, opacity: op })));
    }
  });

  scene.add(new THREE.AmbientLight(0x1a3a6a, 1.4));
  const dl = new THREE.DirectionalLight(0x4488cc, 0.8); dl.position.set(3, 4, 3); scene.add(dl);
  const pl = new THREE.PointLight(0x05d8f0, 0.5, 10); pl.position.set(0, 2, 3); scene.add(pl);

  // ── interaction ────────────────────────────────────────────────────────────
  const rc = new THREE.Raycaster(), mv = new THREE.Vector2(), CAM = new THREE.Vector3(0, 0, 1);
  let drag = false, moved = false, prev = { x: 0, y: 0 }, auto = true, hover = null, clickTO = null;
  const tip = document.createElement('div'); tip.className = 'map-tip';
  tip.style.display = 'none'; container.appendChild(tip);
  const el = renderer.domElement; el.style.cursor = 'grab';

  // zoom: scroll wheel + on-screen +/− buttons (topics get crowded as they grow)
  el.addEventListener('wheel', e => { e.preventDefault(); zoom(e.deltaY * 0.0016); },
                      { passive: false });
  const zc = document.createElement('div'); zc.className = 'map-zoom';
  const zin = document.createElement('button'); zin.textContent = '+'; zin.title = 'Zoom in';
  const zout = document.createElement('button'); zout.textContent = '−'; zout.title = 'Zoom out';
  zin.onclick = () => zoom(-0.6); zout.onclick = () => zoom(0.6);
  zc.append(zin, zout); container.appendChild(zc);

  const setHover = (nd, x, y) => {
    hover = nd;
    if (!nd) { tip.style.display = 'none'; return; }
    tip.style.display = 'block';
    tip.style.borderColor = nd.hex + '55';
    tip.innerHTML = `<div class="tt" style="color:${nd.hex}">${nd.label}</div>` +
      `<div class="ts">${nd.summary || ''}</div>` +
      (nd.topic ? '<div class="tc">CLICK TO SELECT →</div>' : '');
    tip.style.left = Math.min(x + 16, W - 250) + 'px';
    tip.style.top = (y - 90 < 8 ? y + 16 : y - 90) + 'px';
  };

  el.addEventListener('mousedown', e => { drag = true; moved = false;
    prev = { x: e.clientX, y: e.clientY }; el.style.cursor = 'grabbing'; });
  const onUp = () => { drag = false; el.style.cursor = 'grab'; };
  window.addEventListener('mouseup', onUp);
  el.addEventListener('mousemove', e => {
    const r = el.getBoundingClientRect();
    if (drag) {
      const dx = e.clientX - prev.x, dy = e.clientY - prev.y;
      if (Math.abs(dx) + Math.abs(dy) > 3) moved = true;
      g.rotation.y += dx * 0.006; g.rotation.x += dy * 0.006;
      prev = { x: e.clientX, y: e.clientY };
    }
    mv.x = ((e.clientX - r.left) / W) * 2 - 1; mv.y = -((e.clientY - r.top) / H) * 2 + 1;
    rc.setFromCamera(mv, camera);
    const hit = rc.intersectObjects(meshes)[0];
    if (hit) {
      const wp = new THREE.Vector3(); hit.object.getWorldPosition(wp);
      if (wp.clone().normalize().dot(CAM) > 0.05) {
        setHover(hit.object.userData, e.clientX - r.left, e.clientY - r.top);
        el.style.cursor = hit.object.userData.topic ? 'pointer' : 'grab'; return;
      }
    }
    setHover(null); el.style.cursor = drag ? 'grabbing' : 'grab';
  });
  el.addEventListener('mouseleave', () => setHover(null));
  const selectAt = (cx, cy) => {
    const r = el.getBoundingClientRect();
    mv.x = ((cx - r.left) / W) * 2 - 1; mv.y = -((cy - r.top) / H) * 2 + 1;
    rc.setFromCamera(mv, camera);
    const hit = rc.intersectObjects(meshes)[0];
    if (hit) {
      const wp = new THREE.Vector3(); hit.object.getWorldPosition(wp);
      const nd = hit.object.userData;
      if (wp.clone().normalize().dot(CAM) > 0.05 && nd.topic) startLesson(nd.topic, nd.topicId);
    }
  };
  // Single-click selects a topic; delayed so a double-click can cancel it.
  // Double-click toggles the spin (pause to line up a topic, again to resume).
  el.addEventListener('click', e => {
    if (moved) return;
    const cx = e.clientX, cy = e.clientY;
    clearTimeout(clickTO);
    clickTO = setTimeout(() => selectAt(cx, cy), 220);
  });
  el.addEventListener('dblclick', e => { e.preventDefault(); clearTimeout(clickTO); auto = !auto; });

  let af, disposed = false;
  const loop = () => {
    if (disposed) return;
    af = requestAnimationFrame(loop);
    if (auto && !drag) g.rotation.y += 0.004;
    renderer.render(scene, camera);
    lx.clearRect(0, 0, W, H);
    meshes.forEach(m => {
      const nd = m.userData;
      if (nd.level > 1 && nd !== hover) return;    // only center+fundamentals labelled by default
      const wp = new THREE.Vector3(); m.getWorldPosition(wp);
      const f = wp.clone().normalize().dot(CAM); if (f < 0) return;
      const p = wp.clone().project(camera), sx = (p.x + 1) / 2 * W, sy = (1 - p.y) / 2 * H;
      lx.save();
      lx.globalAlpha = Math.min(1, f * 1.6);
      lx.font = (nd.isCenter ? 'bold 13px ' : nd.level === 1 ? '11px ' : '10px ') + 'monospace';
      lx.fillStyle = nd.hex; lx.textAlign = 'center';
      lx.shadowColor = nd.hex; lx.shadowBlur = nd.isCenter ? 12 : 6;
      const label = nd.label.length > 24 ? nd.label.slice(0, 22) + '…' : nd.label;
      lx.fillText(label, sx, sy - (nd.isCenter ? 18 : 12));
      lx.restore();
    });
  };
  loop();

  const onResize = () => {
    const w = container.clientWidth || W, h = container.clientHeight || H;
    W = w; H = h;
    camera.aspect = w / h; camera.updateProjectionMatrix();
    renderer.setSize(w, h); lc.width = w; lc.height = h;
  };
  window.addEventListener('resize', onResize);

  container.__poincareCleanup = () => {
    disposed = true;
    cancelAnimationFrame(af);
    clearTimeout(clickTO);
    window.removeEventListener('mouseup', onUp);
    window.removeEventListener('resize', onResize);
    renderer.dispose();
    container.innerHTML = '';
    container.__poincareCleanup = null;
  };
}

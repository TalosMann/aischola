// Phase C-2 — the "general overview" placement diagnostic.
// POSTs /student/diagnostic to build a per-topic MCQ set, runs it as a quick
// sequential quiz (auto-graded in the browser), submits the per-topic tallies
// to /student/mastery, then calls onDone() so the Poincaré ball recolours.
const LEVELS = {
  not_learnt:   { hex: '#7d93ad', label: 'Not learnt' },
  beginner:     { hex: '#9d5cf5', label: 'Beginner' },
  intermediate: { hex: '#05d8f0', label: 'Intermediate' },
  master:       { hex: '#10d4a4', label: 'Master' },
  scholar:      { hex: '#f9c94e', label: 'Scholar' },
};

export async function runDiagnostic(container, onDone) {
  container.style.display = 'block';
  container.className = 'diag';
  container.innerHTML = '<p class="diag-note">Building your placement test — this ' +
    'runs the corpus through a few questions per topic and can take a moment…</p>';
  container.scrollIntoView({ behavior: 'smooth', block: 'start' });

  let blocks;
  try {
    const r = await fetch('/student/diagnostic', { method: 'POST' });
    if (!r.ok) {
      const d = await r.json().catch(() => ({}));
      container.innerHTML = `<p class="diag-warn">Couldn't start the diagnostic: ` +
        `${d.detail || ('HTTP ' + r.status)}</p>`;
      return;
    }
    blocks = (await r.json()).blocks || [];
  } catch (e) {
    container.innerHTML = '<p class="diag-warn">Network error starting the diagnostic.</p>';
    return;
  }
  if (!blocks.length) {
    container.innerHTML = '<p class="diag-warn">No questions could be generated.</p>';
    return;
  }

  // Flatten into a question queue; keep per-topic tallies keyed by node id.
  const tally = {};
  const queue = [];
  blocks.forEach(b => {
    tally[b.topic_id] = { topic_id: b.topic_id, title: b.title, correct: 0, total: 0 };
    (b.questions || []).forEach(q => queue.push({ ...q, topic_id: b.topic_id, title: b.title }));
  });

  let i = 0;
  const render = () => {
    if (i >= queue.length) return finish();
    const q = queue[i];
    tally[q.topic_id].total++;
    const opts = [...q.options].sort(() => Math.random() - 0.5);
    container.innerHTML =
      `<div class="diag-head"><span class="diag-topic">${q.title}</span>` +
      `<span class="diag-prog">Question ${i + 1} / ${queue.length}</span></div>` +
      `<div class="diag-bar"><div style="width:${(i / queue.length) * 100}%"></div></div>` +
      `<p class="diag-q">${q.prompt}</p><div class="diag-opts"></div>`;
    const wrap = container.querySelector('.diag-opts');
    let done = false;
    opts.forEach(opt => {
      const b = document.createElement('button');
      b.className = 'diag-opt'; b.textContent = opt;
      b.onclick = () => {
        if (done) return; done = true;
        const correct = opt === q.answer;
        if (correct) { b.classList.add('correct'); tally[q.topic_id].correct++; }
        else {
          b.classList.add('wrong');
          [...wrap.children].forEach(x => {
            if (x.textContent === q.answer) x.classList.add('correct');
          });
        }
        setTimeout(() => { i++; render(); }, correct ? 650 : 1150);
      };
      wrap.appendChild(b);
    });
  };

  const finish = async () => {
    const results = Object.values(tally).map(t => ({
      topic_id: t.topic_id, title: t.title, correct: t.correct, total: t.total }));
    container.innerHTML = '<p class="diag-note">Scoring…</p>';
    let mastery = {};
    try {
      const r = await fetch('/student/mastery', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ results }) });
      mastery = (await r.json()).mastery || {};
    } catch (e) { /* keep local tallies for the summary even if the save failed */ }

    const rows = results.map(t => {
      const lvl = (mastery[t.topic_id] || {}).level || 'not_learnt';
      const m = LEVELS[lvl] || LEVELS.not_learnt;
      return `<tr><td>${t.title}</td><td>${t.correct}/${t.total}</td>` +
             `<td><span class="lvl" style="color:${m.hex}">${m.label}</span></td></tr>`;
    }).join('');
    container.innerHTML =
      '<h2 class="diag-done">Placement complete</h2>' +
      '<p class="diag-note">Your topic mastery has been saved to your profile — ' +
      'the map is now colour-coded, and lessons will adapt to your level.</p>' +
      `<table class="diag-summary"><tr><th>Topic</th><th>Score</th><th>Mastery</th></tr>` +
      `${rows}</table>`;
    if (typeof onDone === 'function') onDone();
    container.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };

  render();
}

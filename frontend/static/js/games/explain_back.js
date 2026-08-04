// Explain-back / Teach-the-AI: the student explains the concept in their own
// words; the server grades it against a grounded reference and asks one probing
// follow-up, which is also graded. Consumes GamePayload.data = {topic, concept}.
// Cognitive level: production.
window.Games = window.Games || {};
window.Games.explain_back = function (container, data) {
  const U = window.Games.util;
  const topic = data.topic || data.concept;
  if (!topic) { U.empty(container, 'No concept to teach back.'); return; }
  container.innerHTML = '';
  let s1 = false;                                   // stage-1 correct?

  const panel = document.createElement('div'); panel.className = 'eb';
  panel.innerHTML =
    '<div class="eb-lead">Teach it back</div>' +
    '<p class="eb-concept">Explain <b>' + topic + '</b> in your own words — as if ' +
    'teaching a classmate.</p>';
  const ta = document.createElement('textarea'); ta.className = 'eb-input'; ta.rows = 4;
  const btn = document.createElement('button'); btn.textContent = 'Submit explanation';
  const out = document.createElement('div'); out.className = 'eb-out';
  panel.append(ta, btn, out);
  container.appendChild(panel);

  const verdict = g => g.correct ? 'correct' : (g.awarded >= 0.5 ? 'partial' : 'incorrect');

  async function grade(payload) {
    const r = await fetch('/student/explain/grade', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload) });
    if (!r.ok) {
      const d = await r.json().catch(() => ({}));
      out.innerHTML = '<p class="eb-warn">' + (d.detail || ('HTTP ' + r.status)) + '</p>';
      return null;
    }
    return r.json();
  }

  btn.onclick = async () => {
    btn.disabled = true; ta.disabled = true; out.textContent = 'Checking…';
    const g1 = await grade({ topic, text: ta.value });
    if (!g1) { btn.disabled = false; ta.disabled = false; return; }
    s1 = !!g1.correct;
    out.innerHTML = '<div class="eb-verdict ' + verdict(g1) + '">' + verdict(g1).toUpperCase() +
      '</div><p>' + (g1.feedback || '') + '</p>' +
      '<p class="eb-follow"><b>Follow-up:</b> ' + g1.followup + '</p>';
    const ta2 = document.createElement('textarea'); ta2.className = 'eb-input'; ta2.rows = 3;
    const btn2 = document.createElement('button'); btn2.textContent = 'Answer follow-up';
    out.append(ta2, btn2);
    btn2.onclick = async () => {
      btn2.disabled = true; ta2.disabled = true;
      const g2 = await grade({ topic, text: ta2.value, followup: g1.followup });
      if (!g2) { btn2.disabled = false; ta2.disabled = false; return; }
      const correct = (s1 ? 1 : 0) + (g2.correct ? 1 : 0);
      const done = document.createElement('div'); done.className = 'eb-done';
      done.innerHTML = '<div class="eb-verdict ' + verdict(g2) + '">' + verdict(g2).toUpperCase() +
        '</div><p>' + (g2.feedback || '') + '</p>' +
        '<p class="eb-score">Explanation score: ' + correct + ' / 2</p>';
      out.appendChild(done);
      U.report(container, { correct, total: 2 });
    };
  };
};

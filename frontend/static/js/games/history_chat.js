// Talk to history (Phase H): converse with a real person named in the corpus
// material. All intelligence is server-side (grounded persona + graded probes)
// — this renderer only draws the transcript and posts turns to
// /student/sessions/{sid}/steps/{step_id}/history-turn. The probe tally becomes
// the step result. Cognitive level: application.
window.Games = window.Games || {};
window.Games.history_chat = function (container, data) {
  const U = window.Games.util;
  const fig = data.figure || {};
  if (!fig.name) { U.empty(container, 'No historical figure is named in this material.'); return; }
  if (!data.session_id || !data.step_id) {
    U.empty(container, 'The conversation runs inside a learning session — start one from the map.');
    return;
  }

  container.innerHTML = '';
  const panel = document.createElement('div'); panel.className = 'hc';
  panel.innerHTML =
    '<div class="hc-head"><span class="hc-avatar">' + (fig.avatar || '🏛️') + '</span>' +
    '<div><div class="hc-name">' + fig.name + '</div>' +
    '<div class="hc-role">' + (fig.role || '') + '</div></div></div>' +
    '<div class="hc-log"></div>' +
    '<div class="hc-input"><textarea rows="2" placeholder="Ask ' + fig.name +
    ' about ' + (data.topic || 'this topic') + '…"></textarea>' +
    '<button class="hc-send">Send</button></div>' +
    '<button class="hc-end">End conversation &amp; score</button>';
  container.appendChild(panel);

  const log = panel.querySelector('.hc-log');
  const ta = panel.querySelector('textarea');
  const send = panel.querySelector('.hc-send');
  const endBtn = panel.querySelector('.hc-end');
  let tally = { asked: 0, correct: 0 };
  let busy = false, ended = false;

  function bubble(role, text) {
    const b = document.createElement('div');
    b.className = 'hc-msg ' + (role === 'user' ? 'hc-user' : 'hc-fig');
    b.textContent = text;
    log.appendChild(b);
    log.scrollTop = log.scrollHeight;
    return b;
  }

  function finish() {
    if (ended) return;
    ended = true;
    ta.disabled = send.disabled = true;
    endBtn.disabled = true;
    U.report(container, { correct: tally.correct, total: tally.asked, missed: [] });
  }

  async function turn(text) {
    busy = true; ta.disabled = send.disabled = true;
    const thinking = bubble('fig', '…');
    thinking.classList.add('hc-thinking');
    try {
      const r = await fetch('/student/sessions/' + data.session_id + '/steps/' +
                            data.step_id + '/history-turn', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text }) });
      const d = await r.json().catch(() => ({}));
      log.removeChild(thinking);
      if (!r.ok) { bubble('fig', d.detail || ('HTTP ' + r.status)); return; }
      // Server returns the whole transcript — redraw it (also covers resume).
      log.innerHTML = '';
      (d.turns || []).forEach(t => bubble(t.role, t.text));
      tally = d.tally || tally;
      if (d.closed) { finish(); return; }
    } catch (e) {
      log.removeChild(thinking);
      bubble('fig', 'A courier was lost on the way — try once more.');
    } finally {
      busy = false;
      if (!ended) { ta.disabled = send.disabled = false; ta.focus(); }
    }
  }

  send.onclick = () => {
    const text = ta.value.trim();
    if (!text || busy || ended) return;
    ta.value = '';
    turn(text);
  };
  ta.addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send.onclick(); }
  });
  endBtn.onclick = finish;

  // Resume renders the stored transcript; a fresh step asks for the greeting.
  if (Array.isArray(data.turns) && data.turns.length) {
    data.turns.forEach(t => bubble(t.role, t.text));
    turn('');           // no-op server-side; re-syncs tally/closed state
  } else {
    turn('');
  }
};

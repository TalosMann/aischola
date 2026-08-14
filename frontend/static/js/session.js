// Phase D-2 — adaptive learning-session runner, full-screen. Drives the
// server-side step machine: fetch step → render (explanation text, or a game via
// window.Games) → capture the game's result → POST it → next step. Wrong answers
// make the server turn the next teaching beat into a focused re-explanation and
// enqueue the missed items for review; mastery climbs the cognitive-gated ladder.
const KIND_LABEL = {
  explain: 'Learn', explain_focus: 'Revisit', bubble_shooter: 'Bubble shooter',
  match_word: 'Match the word', fill_blanks: 'Fill in the blanks',
  sequence: 'Put in order', explain_back: 'Teach it back',
  history_chat: 'Talk to history',
};

export async function startSession(container, { topic, topicId, onDone } = {}) {
  container.style.display = 'block';
  container.className = 'lsession';
  document.body.classList.add('ls-lock');
  const exit = () => {
    document.body.classList.remove('ls-lock');
    container.style.display = 'none';
    container.innerHTML = '';
    if (typeof onDone === 'function') onDone();
  };
  container._lsExit = exit;
  container.innerHTML =
    '<div class="ls-topbar"><span class="ls-topic">' + (topic || 'Learning') + '</span>' +
    '<div class="ls-bar"><div style="width:0"></div></div>' +
    '<button class="ls-exit" title="Exit session">✕</button></div>' +
    '<div class="ls-scroll"><div class="ls-inner">' +
    '<p class="ls-note">Preparing your session — one grounded pass over the corpus, ' +
    'then we interleave teaching and games…</p></div></div>';
  container.querySelector('.ls-exit').onclick = exit;
  container.scrollTop = 0;

  const inner = container.querySelector('.ls-inner');
  let data;
  try {
    const r = await fetch('/student/sessions', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ topic, topic_id: topicId || null }) });
    if (!r.ok) {
      const d = await r.json().catch(() => ({}));
      inner.innerHTML = '<p class="ls-warn">Couldn\'t start the session: ' +
        (d.detail || ('HTTP ' + r.status)) + '</p>';
      return;
    }
    data = await r.json();
  } catch (e) {
    inner.innerHTML = '<p class="ls-warn">Network error starting the session.</p>';
    return;
  }
  renderStep(container, data.session.id, data.session, data.step, onDone);
}

function renderStep(container, sid, session, step, onDone) {
  const inner = container.querySelector('.ls-inner');
  const scroll = container.querySelector('.ls-scroll');
  container.querySelector('.ls-topic').textContent = session.topic;
  container.querySelector('.ls-bar > div').style.width =
    Math.round(session.position / Math.max(1, session.total_steps) * 100) + '%';
  if (scroll) scroll.scrollTop = 0;

  const c = step.content || {};
  const isGame = c.kind === 'game';
  const cog = step.cognitive
    ? `<span class="ls-cog ls-${step.cognitive}">${step.cognitive}</span>` : '';
  const flag = session.out_of_scope
    ? `<div class="ls-flag">${session.disclaimer || 'Not from your corpus — please verify.'}</div>` : '';
  inner.innerHTML =
    `<div class="ls-kind">${KIND_LABEL[step.kind] || step.kind}` +
    ` <span class="ls-step">Step ${session.position + 1} / ${session.total_steps}</span> ${cog}</div>` +
    flag + '<div class="ls-body"></div>' +
    '<div class="ls-foot"><button class="ls-next" disabled>Continue →</button>' +
    (isGame ? '<button class="ls-skip">skip</button>' : '') + '</div>';

  const body = inner.querySelector('.ls-body');
  const next = inner.querySelector('.ls-next');
  const go = result => advance(container, sid, step.id, result, onDone);

  if (!isGame) {                                   // explanation / focused re-explanation
    if (step.kind === 'explain_focus') {
      const n = document.createElement('div'); n.className = 'ls-refocus';
      n.textContent = 'Let’s revisit what tripped you up:'; body.appendChild(n);
    }
    const p = document.createElement('div'); p.className = 'ls-explain';
    p.textContent = c.script || '(no explanation available)';
    body.appendChild(p);
    next.disabled = false;
    next.onclick = () => go({ correct: 0, total: 0, missed: [] });
    return;
  }

  const stage = document.createElement('div'); stage.className = 'ls-stage';
  body.appendChild(stage);
  let captured = null;
  stage._onResult = res => {
    captured = res;
    next.disabled = false;
    next.textContent = 'Continue → (' + (res.correct ?? 0) + '/' + (res.total ?? 0) + ')';
  };
  const renderer = window.Games[c.game];
  if (renderer) renderer(stage, c.data);
  else body.innerHTML = '<p class="ls-warn">No renderer for game: ' + c.game + '</p>';
  next.onclick = () => go(captured || { correct: 0, total: 0, missed: [] });
  inner.querySelector('.ls-skip').onclick = () =>
    go({ correct: 0, total: 0, missed: [], skipped: true });
}

async function advance(container, sid, stepId, result, onDone) {
  const next = container.querySelector('.ls-next');
  if (next) { next.disabled = true; next.textContent = 'Loading…'; }
  let d;
  try {
    const r = await fetch(`/student/sessions/${sid}/steps/${stepId}/result`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(result) });
    d = await r.json();
  } catch (e) {
    container.querySelector('.ls-inner').innerHTML =
      '<p class="ls-warn">Network error — your progress is saved; reload to resume.</p>';
    return;
  }
  if (d.done) { renderDone(container, d.session); return; }
  renderStep(container, sid, d.session, d.step, onDone);
}

function renderDone(container, session) {
  container.querySelector('.ls-bar > div').style.width = '100%';
  container.querySelector('.ls-inner').innerHTML =
    '<div class="ls-complete"><div class="ls-check">✓</div>' +
    '<h2>Session complete</h2>' +
    `<p class="ls-note">You worked through <b>${session.topic}</b>. Your mastery ` +
    'has been updated on the map, and anything you missed is queued for review.</p>' +
    '<button class="ls-next" data-exit>Back to the map</button></div>';
  container.querySelector('[data-exit]').onclick = container._lsExit;
}

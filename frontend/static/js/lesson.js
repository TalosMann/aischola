// Lesson driver: requests a lesson from the JSON API and dispatches the
// DeliveryPayload to the matching renderer. Games register themselves on
// window.Games[<game key>]; adding a game = drop a new bundle + <script> tag,
// no change here (payload.game selects it).
window.Games = window.Games || {};

function renderPayload(container, payload) {
  container.innerHTML = '';
  if (payload.kind === 'text_lesson') {
    const p = document.createElement('div'); p.textContent = payload.body;
    p.style.whiteSpace = 'pre-wrap'; container.appendChild(p);
  } else if (payload.kind === 'audio_script') {
    const h = document.createElement('p'); h.className='muted';
    h.textContent = 'Narration script:'; container.appendChild(h);
    const p = document.createElement('div'); p.textContent = payload.script;
    p.style.whiteSpace='pre-wrap'; container.appendChild(p);
  } else if (payload.kind === 'quiz') {
    window.Games.bubble_shooter(container, {items: (payload.questions||[]).map(q =>
      ({prompt:q.question, bubbles:[q.answer, ...(q.distractors||[])], answer:q.answer}))});
  } else if (payload.kind === 'game') {
    const r = window.Games[payload.game];
    if (r) r(container, payload.data);
    else container.textContent = 'No renderer for game: ' + payload.game;
  } else {
    container.textContent = 'Unknown lesson format.';
  }
}

document.getElementById('go').onclick = async () => {
  const topic = document.getElementById('topic').value.trim();
  const mode = document.getElementById('mode').value;
  const flag = document.getElementById('flag');
  const box = document.getElementById('lesson');
  if (!topic) return;
  flag.innerHTML = ''; box.style.display='block'; box.textContent = 'Preparing…';
  const body = {text: topic}; if (mode) body.mode = mode;
  const r = await fetch('/student/lesson', {method:'POST',
    headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
  if (!r.ok) { box.textContent = 'Error: ' + r.status; return; }
  const d = await r.json();
  if (d.out_of_scope) { flag.innerHTML =
    '<div class="flag">' + (d.disclaimer || 'Outside your corpus — please verify.') + '</div>'; }
  const h = document.createElement('p'); h.className='muted';
  h.textContent = 'Format: ' + d.mode + ' · source: ' + d.source;
  box.innerHTML = ''; box.appendChild(h);
  const c = document.createElement('div'); box.appendChild(c);
  renderPayload(c, d.payload);
};

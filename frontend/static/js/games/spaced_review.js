// Spaced-repetition review: quizzes the items the student previously missed and
// are now due. MCQ when distractors exist, else type-the-answer. Fetches its own
// due items if none are passed in (the "Review due" button); a learning session
// (Phase D-2) can pass {items:[...]} directly. Posts outcomes to apply Leitner.
window.Games = window.Games || {};
window.Games.spaced_review = async function (container, data) {
  const U = window.Games.util;
  let items = (data && data.items) || null;
  if (!items) {
    try { items = (await (await fetch('/student/review')).json()).items || []; }
    catch (e) { container.innerHTML = '<p class="diag-warn">Could not load your review queue.</p>'; return; }
  }
  items = items.filter(it => it && it.question && it.answer);
  if (!items.length) { U.empty(container, "Nothing due for review — you're all caught up!"); return; }

  container.innerHTML = '';
  const stage = document.createElement('div'); container.appendChild(stage);
  const results = []; let i = 0, correctCount = 0;

  function answer(it, ok, body) {
    results.push({ item_id: it.id, correct: ok });
    if (ok) correctCount++;
    [...body.children].forEach(x => {
      if (x.tagName === 'BUTTON' && x.textContent === it.answer) x.classList.add('correct');
      x.disabled = true;
    });
    setTimeout(() => { i++; draw(); }, ok ? 600 : 1150);
  }

  function draw() {
    if (i >= items.length) return finish();
    const it = items[i];
    stage.innerHTML = '<div class="sr-prog">Review ' + (i + 1) + ' / ' + items.length + '</div>' +
      '<p class="sr-q">' + it.question + '</p><div class="sr-body"></div>';
    const body = stage.querySelector('.sr-body');
    if ((it.distractors || []).length) {
      U.shuffle([it.answer, ...it.distractors]).forEach(opt => {
        const b = document.createElement('button'); b.className = 'sr-opt'; b.textContent = opt;
        b.onclick = () => { if (!ok0(opt, it)) b.classList.add('wrong'); answer(it, opt === it.answer, body); };
        body.appendChild(b);
      });
    } else {
      const inp = document.createElement('input'); inp.className = 'fb-input';
      const b = document.createElement('button'); b.textContent = 'Check';
      b.onclick = () => {
        const ok = inp.value.trim().toLowerCase() === it.answer.trim().toLowerCase();
        inp.classList.add(ok ? 'ok' : 'bad');
        if (!ok) { const s = document.createElement('span'); s.className = 'fb-mark bad';
          s.textContent = '✗ ' + it.answer; body.appendChild(s); }
        answer(it, ok, body);
      };
      body.append(inp, b);
    }
  }
  const ok0 = (opt, it) => opt === it.answer;

  async function finish() {
    stage.innerHTML = '<p class="muted">Saving…</p>';
    try {
      await fetch('/student/review/result', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ results }) });
    } catch (e) { /* keep the summary even if the save failed */ }
    stage.innerHTML = '<h3>Review complete</h3><p class="muted">' + correctCount + ' / ' +
      items.length + ' recalled. Missed items come back sooner; recalled ones later.</p>';
    U.report(container, { correct: correctCount, total: items.length });
  }
  draw();
};

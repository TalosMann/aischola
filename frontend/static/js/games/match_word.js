// Match the word: click a term, then its description, to pair them. Correct
// pairs lock in green; wrong attempts flash. Consumes
// GamePayload.data = {topic, pairs:[{term, description}]}.
window.Games = window.Games || {};
window.Games.match_word = function (container, data) {
  const U = window.Games.util;
  const pairs = (data.pairs || []).filter(p => p && p.term && p.description);
  if (!pairs.length) { U.empty(container, 'No term/description pairs could be built for this topic.'); return; }

  container.innerHTML = '';
  const wrap = document.createElement('div'); wrap.className = 'match-cols';
  const left = document.createElement('div'), right = document.createElement('div');
  left.innerHTML = '<div class="match-head">Terms</div>';
  right.innerHTML = '<div class="match-head">Descriptions</div>';
  wrap.append(left, right); container.appendChild(wrap);

  const status = document.createElement('p'); status.className = 'muted match-status';
  container.appendChild(status);
  let selTerm = null, matched = 0;
  const missed = new Set();                            // terms mispaired at least once
  const setStatus = () => {
    status.textContent =
      matched === pairs.length ? '✓ All ' + pairs.length + ' matched — nice work!'
                               : 'Matched ' + matched + ' / ' + pairs.length;
    if (matched === pairs.length) {
      U.report(container, { correct: pairs.length - missed.size,
                            total: pairs.length, missed: [...missed] });
    }
  };

  function item(text, col) {
    const d = document.createElement('div'); d.className = 'match-item';
    d.textContent = text; col.appendChild(d); return d;
  }

  U.shuffle(pairs.map((p, i) => ({ ...p, i }))).forEach(t => {
    const el = item(t.term, left); el.dataset.i = t.i;
    el.onclick = () => {
      if (el.classList.contains('done')) return;
      left.querySelectorAll('.sel').forEach(x => x.classList.remove('sel'));
      el.classList.add('sel'); selTerm = el;
    };
  });
  U.shuffle(pairs.map((p, i) => ({ ...p, i }))).forEach(dd => {
    const el = item(dd.description, right); el.dataset.i = dd.i;
    el.onclick = () => {
      if (!selTerm || el.classList.contains('done')) return;
      if (selTerm.dataset.i === el.dataset.i) {
        el.classList.add('done'); selTerm.classList.add('done'); selTerm.classList.remove('sel');
        selTerm = null; matched++; setStatus();
      } else {
        el.classList.add('wrong'); const s = selTerm;
        s.classList.add('wrong');
        missed.add(pairs[+s.dataset.i].term);          // term = qa answer (for review)
        setTimeout(() => { el.classList.remove('wrong'); s.classList.remove('wrong'); }, 420);
      }
    };
  });
  setStatus();
};

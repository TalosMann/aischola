// Match the word: click a term, then its description, to pair them.
// Consumes GamePayload.data = {topic, pairs:[{term, description}]}.
window.Games = window.Games || {};
window.Games.match_word = function (container, data) {
  container.innerHTML = '';
  const pairs = data.pairs || [];
  const wrap = document.createElement('div'); wrap.className = 'match-cols';
  const left = document.createElement('div'), right = document.createElement('div');
  left.innerHTML = '<strong>Terms</strong>'; right.innerHTML = '<strong>Descriptions</strong>';
  wrap.appendChild(left); wrap.appendChild(right); container.appendChild(wrap);

  const status = document.createElement('p'); status.className = 'muted';
  container.appendChild(status);
  let selTerm = null, matched = 0;

  const terms = pairs.map((p, i) => ({ ...p, i })).sort(() => Math.random() - 0.5);
  const descs = pairs.map((p, i) => ({ ...p, i })).sort(() => Math.random() - 0.5);

  function item(text, col) {
    const d = document.createElement('div'); d.className = 'match-item';
    d.textContent = text; col.appendChild(d); return d;
  }
  const setStatus = () => status.textContent = 'Matched ' + matched + ' / ' + pairs.length;

  terms.forEach(t => {
    const el = item(t.term, left); el.dataset.i = t.i;
    el.onclick = () => {
      if (el.classList.contains('done')) return;
      left.querySelectorAll('.sel').forEach(x => x.classList.remove('sel'));
      el.classList.add('sel'); selTerm = el;
    };
  });
  descs.forEach(dd => {
    const el = item(dd.description, right); el.dataset.i = dd.i;
    el.onclick = () => {
      if (!selTerm || el.classList.contains('done')) return;
      if (selTerm.dataset.i === el.dataset.i) {
        el.classList.add('done'); selTerm.classList.add('done'); selTerm.classList.remove('sel');
        selTerm = null; matched++; setStatus();
      } else {
        el.classList.add('wrong'); setTimeout(() => el.classList.remove('wrong'), 400);
      }
    };
  });
  setStatus();
};

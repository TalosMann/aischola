// Fill in the blanks: an input per cloze sentence. Check marks each ✓/✗ and
// reveals the answer where wrong. Consumes
// GamePayload.data = {topic, items:[{sentence, answer}]}.
window.Games = window.Games || {};
window.Games.fill_blanks = function (container, data) {
  const U = window.Games.util;
  const items = (data.items || []).filter(it => it && it.answer && it.sentence);
  if (!items.length) { U.empty(container, 'No fill-in-the-blank sentences could be built for this topic.'); return; }

  container.innerHTML = '';
  const inputs = [];
  items.forEach(it => {
    const block = document.createElement('div'); block.className = 'fb-line';
    const parts = it.sentence.split('_____');
    block.appendChild(document.createTextNode(parts[0] || ''));
    const inp = document.createElement('input'); inp.className = 'fb-input';
    inp.autocomplete = 'off'; inputs.push({ inp, answer: it.answer, block });
    block.appendChild(inp);
    block.appendChild(document.createTextNode(parts[1] || ''));
    const mark = document.createElement('span'); mark.className = 'fb-mark';
    block.appendChild(mark);
    container.appendChild(block);
  });

  const btn = document.createElement('button'); btn.textContent = 'Check answers';
  const out = document.createElement('p'); out.className = 'muted';
  const norm = s => (s || '').trim().toLowerCase();
  btn.onclick = () => {
    let correct = 0; const missed = [];
    inputs.forEach(({ inp, answer, block }) => {
      const ok = norm(inp.value) === norm(answer);
      inp.classList.remove('ok', 'bad'); inp.classList.add(ok ? 'ok' : 'bad');
      const mark = block.querySelector('.fb-mark');
      mark.textContent = ok ? '✓' : '✗ ' + answer;
      mark.className = 'fb-mark ' + (ok ? 'ok' : 'bad');
      if (ok) correct++; else missed.push(answer);
    });
    out.textContent = 'Correct: ' + correct + ' / ' + inputs.length +
      (correct === inputs.length ? ' — perfect!' : '');
    U.report(container, { correct, total: inputs.length, missed });   // first check = the attempt
  };
  container.append(btn, out);
};

// Fill in the blanks: an input per cloze sentence; check answers on demand.
// Consumes GamePayload.data = {topic, items:[{sentence, answer}]}.
window.Games = window.Games || {};
window.Games.fill_blanks = function (container, data) {
  container.innerHTML = '';
  const items = data.items || [];
  const inputs = [];
  items.forEach(it => {
    const block = document.createElement('div'); block.style.margin = '.6rem 0';
    const parts = it.sentence.split('_____');
    const line = document.createElement('div');
    line.appendChild(document.createTextNode(parts[0] || ''));
    const inp = document.createElement('input'); inp.style.width = '10rem';
    inp.style.display = 'inline-block'; inputs.push({inp, answer: it.answer});
    line.appendChild(inp);
    line.appendChild(document.createTextNode(parts[1] || ''));
    block.appendChild(line); container.appendChild(block);
  });
  const btn = document.createElement('button'); btn.textContent = 'Check';
  const out = document.createElement('p'); out.className = 'muted';
  btn.onclick = () => {
    let correct = 0;
    inputs.forEach(({inp, answer}) => {
      const ok = inp.value.trim().toLowerCase() === (answer || '').trim().toLowerCase();
      inp.style.borderColor = ok ? '#2f6f4f' : '#a12';
      if (ok) correct++;
    });
    out.textContent = 'Correct: ' + correct + ' / ' + inputs.length;
  };
  container.appendChild(btn); container.appendChild(out);
};

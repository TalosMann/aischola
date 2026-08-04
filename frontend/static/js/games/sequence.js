// Sequence / timeline: put the shuffled steps back into the correct order with
// ↑/↓, then Check. Consumes GamePayload.data = {topic, order:[correct order]}.
// Cognitive level: sequence.
window.Games = window.Games || {};
window.Games.sequence = function (container, data) {
  const U = window.Games.util;
  const order = (data.order || []).map(s => String(s)).filter(Boolean);
  if (order.length < 2) {
    U.empty(container, "This topic doesn't have an ordered sequence to arrange.");
    return;
  }
  container.innerHTML = '';
  let current = U.shuffle(order);
  if (current.every((s, i) => s === order[i])) current = [...current.slice(1), current[0]];

  const list = document.createElement('ol'); list.className = 'seq-list';
  const out = document.createElement('p'); out.className = 'muted';
  const btn = document.createElement('button'); btn.textContent = 'Check order';
  const hint = document.createElement('p'); hint.className = 'muted';
  hint.textContent = 'Use ↑ / ↓ to put the steps in the correct order.';

  function draw() {
    list.innerHTML = '';
    current.forEach((txt, i) => {
      const li = document.createElement('li'); li.className = 'seq-item';
      const t = document.createElement('span'); t.className = 'seq-text'; t.textContent = txt;
      const ctrl = document.createElement('span'); ctrl.className = 'seq-ctrl';
      const up = document.createElement('button'); up.className = 'seq-move';
      up.textContent = '↑'; up.disabled = i === 0;
      const dn = document.createElement('button'); dn.className = 'seq-move';
      dn.textContent = '↓'; dn.disabled = i === current.length - 1;
      up.onclick = () => { [current[i - 1], current[i]] = [current[i], current[i - 1]]; draw(); };
      dn.onclick = () => { [current[i + 1], current[i]] = [current[i], current[i + 1]]; draw(); };
      ctrl.append(up, dn); li.append(t, ctrl); list.appendChild(li);
    });
  }

  btn.onclick = () => {
    let correct = 0;
    [...list.children].forEach((li, i) => {
      const ok = current[i] === order[i];
      li.classList.toggle('ok', ok); li.classList.toggle('bad', !ok);
      if (ok) correct++;
    });
    out.textContent = 'In order: ' + correct + ' / ' + order.length +
      (correct === order.length ? ' — perfect!' : '');
    U.report(container, { correct, total: order.length });   // first check = the attempt
  };

  container.append(hint, list, btn, out);
  draw();
};

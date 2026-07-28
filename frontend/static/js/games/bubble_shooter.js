// Bubble shooter: for each item, show the prompt and clickable answer bubbles.
// Consumes GamePayload.data = {topic, items:[{prompt, bubbles:[...], answer}]}.
// Knows nothing about RAG/pedagogy — just the JSON contract (§5).
window.Games = window.Games || {};
window.Games.bubble_shooter = function (container, data) {
  container.innerHTML = '';
  let score = 0, answered = 0;
  const total = (data.items || []).length;
  const scoreEl = document.createElement('p'); scoreEl.className = 'muted';
  const setScore = () => scoreEl.textContent = 'Score: ' + score + ' / ' + total;
  (data.items || []).forEach(item => {
    const block = document.createElement('div');
    const q = document.createElement('p'); q.innerHTML = '<strong>' + item.prompt + '</strong>';
    block.appendChild(q);
    const row = document.createElement('div'); row.className = 'bubbles';
    const shuffled = [...item.bubbles].sort(() => Math.random() - 0.5);
    let done = false;
    shuffled.forEach(opt => {
      const b = document.createElement('span'); b.className = 'bubble'; b.textContent = opt;
      b.onclick = () => {
        if (done) return; done = true; answered++;
        if (opt === item.answer) { b.classList.add('correct'); score++; }
        else { b.classList.add('wrong');
               [...row.children].forEach(x => { if (x.textContent === item.answer) x.classList.add('correct'); }); }
        setScore();
      };
      row.appendChild(b);
    });
    block.appendChild(row); container.appendChild(block);
  });
  setScore(); container.appendChild(scoreEl);
};

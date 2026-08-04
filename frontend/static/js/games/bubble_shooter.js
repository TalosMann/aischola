// Bubble shooter — arcade Q&A game. Answer bubbles drift upward from the bottom;
// the question sits in the launcher bar; pop the correct bubble to score. Rising
// bubbles wrap around (no hard time-out) so it rewards knowing the answer, not
// twitch reflexes. Consumes GamePayload.data = {topic, items:[{prompt, bubbles, answer}]}.
window.Games = window.Games || {};
window.Games.bubble_shooter = function (container, data) {
  const U = window.Games.util;
  const items = (data.items || []).filter(it => it && it.answer && (it.bubbles || []).length);
  if (!items.length) {
    U.empty(container, 'No question bubbles could be built for this topic.');
    return;
  }

  container.innerHTML = '';
  const gen = (container._bsGen = (container._bsGen || 0) + 1);
  const alive = () => container.isConnected && container._bsGen === gen;

  const arena = document.createElement('div');
  arena.className = 'bs-arena';
  arena.innerHTML =
    '<div class="bs-hud">' +
      '<span class="bs-stat" data-q>Q 1 / ' + items.length + '</span>' +
      '<span class="bs-stat">Score <b data-score>0</b></span>' +
      '<span class="bs-stat">Streak <b data-streak>0</b></span>' +
    '</div>' +
    '<div class="bs-layer"></div>' +
    '<div class="bs-flash" data-flash></div>' +
    '<div class="bs-prompt"><span data-prompt></span>' +
      '<span class="bs-hint">pop the correct answer ↑</span></div>';
  container.appendChild(arena);

  const layer = arena.querySelector('.bs-layer');
  const flashEl = arena.querySelector('[data-flash]');
  const set = (sel, v) => { arena.querySelector(sel).textContent = v; };
  const PAL = ['#05d8f0', '#9d5cf5', '#10d4a4', '#f9c94e', '#fb7185', '#4ab0cc'];

  let qi = 0, score = 0, streak = 0, best = 0, raf = 0, bubbles = [], locked = false;
  const missed = new Set();                            // answers the student fumbled

  const flash = (txt, cls) => {
    flashEl.textContent = txt; flashEl.className = 'bs-flash show ' + cls;
    setTimeout(() => { if (alive()) flashEl.className = 'bs-flash'; }, 700);
  };

  function loadQuestion() {
    bubbles.forEach(b => b.el.remove()); bubbles = [];
    const it = items[qi];
    set('[data-q]', 'Q ' + (qi + 1) + ' / ' + items.length);
    set('[data-prompt]', it.prompt || 'Choose the correct answer');
    const W = layer.clientWidth || 600, H = layer.clientHeight || 320;
    U.shuffle(it.bubbles).forEach((opt, k) => {
      const el = document.createElement('button');
      el.className = 'bs-bubble'; el.textContent = opt;
      el.style.setProperty('--c', PAL[k % PAL.length]);
      const r = Math.max(30, Math.min(50, 22 + String(opt).length * 2.1));
      el.style.width = el.style.height = (r * 2) + 'px';
      layer.appendChild(el);
      const b = {
        el, opt, r, dead: false,
        x: 16 + Math.random() * Math.max(1, W - 32 - r * 2),
        y: H + Math.random() * H * 0.7,          // staggered start below the view
        spd: 0.35 + Math.random() * 0.5,
        amp: 6 + Math.random() * 16, ph: Math.random() * Math.PI * 2,
      };
      el.onclick = () => choose(b);
      bubbles.push(b);
    });
    locked = false;
  }

  function choose(b) {
    if (locked || b.dead) return;
    if (b.opt === items[qi].answer) {
      locked = true; b.dead = true; b.el.classList.add('pop');
      score++; streak++; best = Math.max(best, streak);
      set('[data-score]', score); set('[data-streak]', streak);
      flash(streak > 1 ? 'Correct! ×' + streak : 'Correct!', 'good');
      setTimeout(() => {
        if (!alive()) return;
        qi++;
        if (qi >= items.length) finish(); else loadQuestion();
      }, 640);
    } else {
      streak = 0; set('[data-streak]', 0);
      missed.add(items[qi].answer);
      b.el.classList.add('shake', 'bad'); flash('Not quite', 'bad');
      setTimeout(() => b.el.classList.remove('shake', 'bad'), 480);
    }
  }

  function finish() {
    cancelAnimationFrame(raf);
    U.report(container, { correct: score, total: items.length, missed: [...missed] });
    bubbles.forEach(b => b.el.remove()); bubbles = [];
    arena.querySelector('.bs-prompt').style.display = 'none';
    const pct = Math.round(score / items.length * 100);
    const s = document.createElement('div');
    s.className = 'bs-summary';
    s.innerHTML = '<div class="bs-big">' + score + ' / ' + items.length + '</div>' +
      '<div class="bs-sub">' + pct + '% · best streak ' + best + '</div>' +
      '<button class="bs-again">Play again</button>';
    layer.appendChild(s);
    s.querySelector('.bs-again').onclick = () => window.Games.bubble_shooter(container, data);
  }

  function tick() {
    if (!alive()) return;                        // stop stale loop after re-render
    const W = layer.clientWidth || 600, H = layer.clientHeight || 320;
    for (const b of bubbles) {
      if (b.dead) continue;
      b.y -= b.spd; b.ph += 0.02;
      if (b.y < -b.r * 2) { b.y = H + b.r; b.x = 16 + Math.random() * Math.max(1, W - 32 - b.r * 2); }
      b.el.style.transform = 'translate(' + (b.x + Math.sin(b.ph) * b.amp) + 'px,' + b.y + 'px)';
    }
    raf = requestAnimationFrame(tick);
  }

  loadQuestion();
  tick();
};

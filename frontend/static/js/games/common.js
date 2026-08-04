// Shared game helpers. Loaded before the individual game bundles so they can
// use window.Games.util (shuffle, empty-state). Keeps each game self-contained
// otherwise — a game is still just window.Games[key](container, data).
window.Games = window.Games || {};
window.Games.util = {
  shuffle(arr) {
    const a = [...arr];
    for (let i = a.length - 1; i > 0; i--) {
      const j = (Math.random() * (i + 1)) | 0;
      [a[i], a[j]] = [a[j], a[i]];
    }
    return a;
  },
  // Friendly fallback when a topic produced no playable items (e.g. the corpus
  // couldn't ground enough Q&A). Never leave the arena blank.
  empty(container, msg) {
    container.innerHTML =
      '<div class="game-empty"><div class="ge-icon">🫧</div>' +
      '<p>' + msg + '</p>' +
      '<p class="ge-hint">Try the <b>Text</b> format from the dropdown, or pick ' +
      'another topic — games need question/answer pairs the corpus can support.</p></div>';
  },
  // A game reports its result ({correct, total}) exactly once. A learning
  // session (Phase D-2) sets container._onResult to capture it; standalone play
  // (single-mode lesson) leaves it unset, so this is a harmless no-op.
  report(container, result) {
    if (!container || container._reported) return;
    container._reported = true;
    if (typeof container._onResult === 'function') container._onResult(result);
  },
};

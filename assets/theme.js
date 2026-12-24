// Runs before the first paint, so the page never flashes in the wrong theme.
(function () {
  var saved = null;
  try { saved = localStorage.getItem('theme'); } catch (e) {}
  var root = document.documentElement;
  root.className = 'js';
  if (saved === 'dark' || saved === 'light') root.setAttribute('data-theme', saved);
})();

(function () {
  var root = document.documentElement;

  // ---- theme: follows the device until the visitor picks one
  var button = document.querySelector('.theme');
  var system = window.matchMedia('(prefers-color-scheme: dark)');
  function current() {
    return root.getAttribute('data-theme') || (system.matches ? 'dark' : 'light');
  }
  function paint() {
    var dark = current() === 'dark';
    button.dataset.now = dark ? 'dark' : 'light';
    button.querySelector('span').textContent = dark ? 'تم روشن' : 'تم تیره';
    document.querySelector('meta[name=theme-color]').content = dark ? '#15131c' : '#f3f1f8';
  }
  button.hidden = false;
  button.addEventListener('click', function () {
    var next = current() === 'dark' ? 'light' : 'dark';
    root.setAttribute('data-theme', next);
    try { localStorage.setItem('theme', next); } catch (e) {}
    paint();
  });
  if (system.addEventListener) system.addEventListener('change', paint);
  paint();

  // ---- platform: the visitor's own device first, the other two one tap away
  var tabs = [].slice.call(document.querySelectorAll('[data-tab]'));
  var names = tabs.map(function (t) { return t.dataset.tab; });
  function detect() {
    var ua = navigator.userAgent;
    if (/android/i.test(ua)) return 'android';
    if (/iphone|ipad|ipod/i.test(ua)) return 'ios';
    if (/macintosh/i.test(ua) && navigator.maxTouchPoints > 1) return 'ios'; // iPad says it is a Mac
    if (/windows/i.test(ua)) return 'windows';
    return '';
  }
  function show(name) {
    tabs.forEach(function (t) {
      if (t.dataset.tab === name) t.setAttribute('aria-current', 'true');
      else t.removeAttribute('aria-current');
    });
    names.forEach(function (n) { document.getElementById(n).hidden = n !== name; });
  }
  var mine = detect();
  var asked = location.hash.slice(1);
  var hint = document.querySelector('.hint');
  if (names.indexOf(asked) < 0 && names.indexOf(mine) >= 0) {
    hint.hidden = false;
  }
  if (names.length) show(names.indexOf(asked) >= 0 ? asked : (names.indexOf(mine) >= 0 ? mine : names[0]));
  tabs.forEach(function (t) {
    t.addEventListener('click', function (e) {
      e.preventDefault();
      hint.hidden = true;
      show(t.dataset.tab);
      history.replaceState(null, '', '#' + t.dataset.tab);
    });
  });
  window.addEventListener('hashchange', function () {
    var n = location.hash.slice(1);
    if (names.indexOf(n) >= 0) show(n);
  });

  // ---- copying the SHA-256
  if (navigator.clipboard) {
    [].forEach.call(document.querySelectorAll('[data-copy]'), function (b) {
      b.hidden = false;
      b.addEventListener('click', function () {
        navigator.clipboard.writeText(b.dataset.copy).then(function () {
          b.textContent = 'کپی شد';
          setTimeout(function () { b.textContent = 'کپی'; }, 1600);
        }, function () { b.textContent = 'کپی نشد'; });
      });
    });
  }
})();

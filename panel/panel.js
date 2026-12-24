(function () {
  'use strict';
  var root = document.getElementById('root'), data = null, dirty = false, poll = 0;
  var PLATFORM = {};

  // ---- small helpers. Text always goes in as text, never as HTML.
  function h(tag, props) {
    var el = document.createElement(tag), kids = [].slice.call(arguments, 2);
    Object.keys(props || {}).forEach(function (k) {
      var v = props[k];
      if (v === null || v === undefined || v === false) return;
      if (k.slice(0, 2) === 'on') el.addEventListener(k.slice(2), v);
      else if (k === 'value' || k === 'checked' || k === 'disabled') el[k] = v;
      else el.setAttribute(k, v === true ? '' : v);
    });
    (function add(list) {
      list.forEach(function (kid) {
        if (Array.isArray(kid)) add(kid);
        else if (kid !== null && kid !== undefined && kid !== false) el.append(kid);
      });
    })(kids);
    return el;
  }
  function icon(name) {
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'i'); svg.setAttribute('aria-hidden', 'true');
    var use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', '#i-' + name); svg.append(use); return svg;
  }
  function fa(x) { return String(x).replace(/\d/g, function (d) { return '۰۱۲۳۴۵۶۷۸۹'[d]; }); }
  function size(n) { if (n && n < 1e6) return 'کمتر از ۱ مگابایت'; return n >= 1e9 ? fa((n / 1e9).toFixed(1)).replace('.', '٫') + ' گیگابایت' : fa(Math.round(n / 1e6)) + ' مگابایت'; }
  function ago(t) {
    if (!t) return 'هنوز نشده';
    var m = Math.max(0, Math.round((Date.now() / 1000 - t) / 60));
    if (m < 1) return 'همین الان';
    if (m < 60) return fa(m) + ' دقیقه پیش';
    if (m < 2880) return fa(Math.round(m / 60)) + ' ساعت پیش';
    return fa(Math.round(m / 1440)) + ' روز پیش';
  }
  var toastTimer;
  function toast(text, bad) {
    var t = document.getElementById('toast');
    t.textContent = text; t.className = bad ? 'on bad' : 'on';
    clearTimeout(toastTimer); toastTimer = setTimeout(function () { t.className = ''; }, bad ? 6000 : 2200);
  }
  function sure(text, yes) {
    return new Promise(function (done) {
      var d = document.getElementById('ask');
      d.querySelector('p').textContent = text;
      d.querySelector('[value=yes]').textContent = yes;
      d.onclick = function (e) { if (e.target.value) d.close(e.target.value); };
      d.onclose = function () { done(d.returnValue === 'yes'); };
      d.returnValue = ''; d.showModal(); d.querySelector('[value=no]').focus();
    });
  }
  function api(name, body) {
    var opt = { headers: {}, credentials: 'same-origin' };
    if (body !== undefined) {
      opt.method = 'POST'; opt.headers['X-Panel'] = data ? data.csrf : 'login';
      opt.body = body instanceof Blob ? body : JSON.stringify(body);
    }
    return fetch('api/' + name, opt).then(function (r) {
      return r.json().catch(function () { return { error: 'سرور جواب درستی نداد. چند لحظه‌ی دیگه دوباره امتحان کن.' }; })
        .then(function (j) {
          if (r.ok) return j;
          if (r.status === 401 && name !== 'login') { data = null; dirty = false; gate(); }
          throw new Error(j.error || 'ذخیره نشد.');
        });
    }, function () { throw new Error('به سرور وصل نشدیم. اینترنتت رو چک کن.'); });
  }
  function fail(e) { toast(e.message, true); }
  function load() { return api('state').then(function (d) { data = d; d.platforms.forEach(function (p) { PLATFORM[p[0]] = p[1]; }); return d; }); }
  // Runs a save, keeps the button busy, and reports the result once.
  function run(button, work, done) {
    if (button) button.disabled = true;
    return work().then(load).then(function () { if (done) toast(done); return true; }, function (e) { fail(e); return false; })
      .then(function (ok) { if (button) button.disabled = false; return ok; });
  }

  // ---- theme of the panel itself
  function theme(next) {
    var now = document.documentElement;
    if (next === undefined) { try { next = localStorage.getItem('panel-theme'); } catch (e) {} }
    else { try { localStorage.setItem('panel-theme', next); } catch (e) {} }
    now.setAttribute('data-theme', next === 'light' ? 'light' : 'dark');
  }
  function flip() { theme(document.documentElement.getAttribute('data-theme') === 'light' ? 'dark' : 'light'); }
  theme();

  // ---- sign in
  function gate() {
    clearTimeout(poll);
    var pass = h('input', { type: 'password', id: 'pass', autocomplete: 'current-password', required: true });
    var go = h('button', { class: 'btn main', type: 'submit' }, 'ورود');
    root.replaceChildren(h('div', { class: 'gate' }, h('form', {
      onsubmit: function (e) {
        e.preventDefault(); go.disabled = true;
        api('login', { password: pass.value }).then(load).then(route)
          .catch(function (err) { fail(err); go.disabled = false; pass.select(); });
      }
    }, h('h1', {}, 'پنل مدیریت سایت'), h('div', { class: 'field' }, h('label', { for: 'pass' }, 'رمز پنل'), pass), go,
      h('p', { class: 'help' }, 'رمزت رو گم کردی؟ روی سرور بزن: ', h('bdi', { class: 'ltr' }, 'sudo appsite password')))));
    pass.focus();
  }

  // ---- pages
  var PAGES = [['apps', 'برنامه‌ها'], ['texts', 'متن‌ها'], ['look', 'ظاهر'], ['account', 'حساب']];
  function out() { api('logout', {}).catch(function () {}).then(function () { data = null; gate(); }); }
  function shell(page, content) {
    root.replaceChildren(
      h('nav', { class: 'side', 'aria-label': 'بخش‌های پنل' },
        h('strong', {}, text('name')),
        PAGES.map(function (p) { return h('a', { href: '#' + p[0], 'aria-current': p[0] === page ? 'page' : null }, icon(p[0]), p[1]); }),
        h('span', { class: 'gap' }),
        h('a', { class: 'wide', href: '/', target: '_blank', rel: 'noopener' }, icon('open'), 'دیدن سایت'),
        h('button', { class: 'wide', type: 'button', onclick: flip }, icon('moon'), 'تم پنل'),
        h('button', { class: 'wide', type: 'button', onclick: out }, icon('exit'), 'خروج')),
      h('main', {}, content));
  }
  function text(key) {
    var t = data.texts.find(function (x) { return x.key === key; });
    return t.value || t.default;
  }
  function route() {
    if (!data) return;
    dirty = false; clearTimeout(poll);
    var parts = location.hash.slice(1).split('/');
    if (parts[0] === 'app') editor(decodeURIComponent(parts[1] || ''));
    else ({ texts: texts, look: look, account: account }[parts[0]] || apps)();
    scrollTo(0, 0);
  }
  var here = location.hash;
  window.addEventListener('hashchange', function () {
    if (!dirty) { here = location.hash; route(); return; }
    var next = location.hash;
    history.replaceState(null, '', here || '#apps');
    sure('تغییرهات ذخیره نشده. بدون ذخیره بری بیرون؟', 'آره، بی‌خیال شو').then(function (ok) {
      if (ok) { dirty = false; location.hash = next; }
    });
  });
  window.addEventListener('beforeunload', function (e) { if (dirty) e.preventDefault(); });
  function watch(form) { form.addEventListener('input', function () { dirty = true; }); return form; }

  // ---- apps
  function picture(name, file) {
    return file ? h('img', { class: 'pic', src: '/assets/icons/' + file, alt: '', width: 48, height: 48 })
      : h('span', { class: 'pic', 'aria-hidden': 'true' }, (name || '؟').charAt(0).toUpperCase());
  }
  function toggle(label, on, change) {
    return h('label', { class: 'switch' }, h('input', { type: 'checkbox', role: 'switch', checked: on, onchange: change }), h('i'), label);
  }
  function status(app) {
    var s = app.status, list = [];
    function say(t, cls) { list.push(h('p', { class: 'say ' + (cls || '') }, t)); }
    if (app.store) { say('لینک مستقیم به ' + app.store.label); return list; }
    if (s.version) say(['نسخه‌ی ', h('bdi', {}, s.version), s.size ? '، ' + size(s.size) : '']);
    else if (!s.error) say('هنوز بررسی نشده');
    if (s.error) say(s.error, 'bad');
    if (s.missing) say('فایلی که انتخاب کرده بودی توی این نسخه نیست. از «ویرایش» دوباره انتخابش کن.', 'bad');
    if (s.copy_error) say(s.copy_error, 'bad');
    if (s.copy && s.copy === s.version) say('کپی سرور با گیت‌هاب یکیه', 'good');
    else if (s.copy) say(['کپی سرور هنوز نسخه‌ی ', h('bdi', {}, s.copy), ' هست']);
    return list;
  }
  function apps() {
    var newest = Math.max.apply(null, [0].concat(data.apps.map(function (a) { return a.status.checked; })));
    var busy = h('div', { class: 'busy', role: 'status', hidden: true }, h('span'), h('i'));
    var now = h('button', { class: 'btn', type: 'button', onclick: function () {
      run(now, function () { return api('check', {}); }).then(function (ok) { if (ok) follow(); });
    } }, icon('sync'), 'الان چک کن');
    function follow() {
      clearTimeout(poll);
      api('job').then(function (j) {
        if (!busy.isConnected) return;
        busy.hidden = !j.busy; now.disabled = j.busy;
        busy.firstChild.textContent = !j.name ? 'در صف بررسی…' : j.size ? 'کپی ' + j.name : 'بررسی ' + j.name;
        busy.lastChild.style.setProperty('--done', (j.size ? Math.round(j.done / j.size * 100) : 0) + '%');
        if (j.busy) { data.job.busy = true; poll = setTimeout(follow, 900); }
        else if (data.job.busy) load().then(function () { if (busy.isConnected) apps(); }, fail);
      }, function () { poll = setTimeout(follow, 4000); });
    }
    shell('apps', [
      h('div', { class: 'head' }, h('h1', {}, 'برنامه‌ها'),
        h('a', { class: 'btn narrow', href: '/', target: '_blank', rel: 'noopener' }, icon('open'), 'دیدن سایت'), now,
        h('a', { class: 'btn main', href: '#app/' }, icon('plus'), 'برنامه‌ی جدید')),
      busy,
      h('div', { class: 'strip' },
        h('div', {}, h('span', {}, 'توی سایت'), h('b', {}, fa(data.apps.filter(function (a) { return !a.hidden; }).length) + ' برنامه')),
        h('div', {}, h('span', {}, 'آخرین بررسی'), h('b', {}, ago(newest))),
        h('div', {}, h('span', {}, 'حجم کپی‌ها'), h('b', {}, size(data.used)))),
      data.platforms.map(function (p) {
        var list = data.apps.filter(function (a) { return a.platform === p[0]; });
        return list.length ? h('section', { class: 'group' }, h('h2', {}, p[1]), h('div', { class: 'card' }, list.map(function (app, i) {
          return row(app, i, list.length, follow);
        }))) : null;
      }),
      data.apps.length ? null : h('p', { class: 'help' }, 'هنوز برنامه‌ای نداری. از «برنامه‌ی جدید» شروع کن.')
    ]);
    if (data.job.busy) follow();
  }
  function row(app, i, count, follow) {
    function set(field) {
      return function (e) {
        var box = e.target, on = box.checked;
        run(box, function () { return api('switch', { id: app.id, field: field, on: on }); }, 'ذخیره شد').then(function (ok) {
          if (!ok) { box.checked = !on; return; }
          var y = scrollY; apps(); scrollTo(0, y);
        });
      };
    }
    function move(up) {
      return h('button', { type: 'button', 'aria-label': (up ? 'بالاتر بردن ' : 'پایین‌تر بردن ') + app.name, disabled: up ? i === 0 : i === count - 1,
        onclick: function (e) {
          run(e.currentTarget, function () { return api('move', { id: app.id, up: up }); }).then(function (ok) {
            if (ok) { var y = scrollY; apps(); scrollTo(0, y); }
          });
        } }, icon(up ? 'up' : 'down'));
    }
    return h('div', { class: 'app' + (app.hidden ? ' off' : '') }, picture(app.name, app.icon),
      h('div', {}, h('h3', {}, h('bdi', {}, app.name)), status(app)),
      h('div', { class: 'move' }, move(true), move(false)),
      h('div', { class: 'tools' }, toggle('توی سایت باشه', !app.hidden, set('shown')),
        app.github ? toggle('کپی روی سرور خودم', !!app.mirror, set('mirror')) : null,
        h('a', { class: 'btn', href: '#app/' + encodeURIComponent(app.id) }, 'ویرایش')));
  }

  // ---- add or edit one app
  function field(label, input, help) {
    var id = 'f' + Math.random().toString(36).slice(2); input.id = id;
    return h('div', { class: 'field' }, h('label', { for: id }, label), input, help ? h('p', { class: 'help' }, help) : null);
  }
  function choose(name, options, value, change) {
    return h('div', { class: 'pick', role: 'radiogroup' }, options.map(function (o) {
      return h('label', {}, h('input', { type: 'radio', name: name, value: o[0], checked: o[0] === value, onchange: function () { if (change) change(o[0]); } }), h('span', {}, o[1]));
    }));
  }
  function shrink(file) { // any photo becomes a small square PNG before it is sent
    return createImageBitmap(file).then(function (img) {
      var side = Math.min(img.width, img.height), c = document.createElement('canvas');
      c.width = c.height = Math.min(192, side);
      c.getContext('2d').drawImage(img, (img.width - side) / 2, (img.height - side) / 2, side, side, 0, 0, c.width, c.height);
      return new Promise(function (ok) { c.toBlob(ok, 'image/png'); });
    }, function () { throw new Error('این فایل عکس نیست یا مرورگرت بازش نمی‌کنه.'); });
  }
  function editor(id) {
    var old = data.apps.find(function (a) { return a.id === id; });
    if (id && !old) { location.hash = '#apps'; return; }
    var app = old || { platform: 'android', status: {}, mirror: true };
    var v = { platform: app.platform, kind: app.store ? 'store' : 'github', icon: app.icon || '', file: '', lite: null };

    var name = h('input', { type: 'text', value: app.name || '', maxlength: 40 });
    var pic = h('span', {}, picture(app.name, app.icon));
    var upload = h('input', { type: 'file', accept: 'image/png,image/jpeg,image/webp', hidden: true, onchange: function () {
      if (!upload.files[0]) return;
      shrink(upload.files[0]).then(function (blob) { return api('icon', blob); }).then(function (r) {
        v.icon = r.icon; dirty = true; pic.replaceChildren(picture(name.value, r.icon));
      }).catch(fail);
      upload.value = '';
    } });
    var github = h('input', { type: 'text', class: 'ltr', inputmode: 'url', autocapitalize: 'off', spellcheck: 'false', value: app.github ? 'https://github.com/' + app.github : '', placeholder: 'https://github.com/2dust/v2rayNG' });
    var files = h('div', {});
    function current() {
      files.replaceChildren(app.github ? h('p', { class: 'now' }, 'فایل فعلی: ', app.status.file ? h('bdi', { class: 'ltr' }, app.status.file) : 'هنوز پیدا نشده',
        app.lite ? [h('br'), 'نسخه‌ی سبک: ', app.status.lite ? h('bdi', { class: 'ltr' }, app.status.lite) : 'هنوز پیدا نشده'] : null) : '');
    }
    current();
    var bring = h('button', { class: 'btn', type: 'button', onclick: function () {
      bring.disabled = true;
      api('release?repo=' + encodeURIComponent(github.value)).then(function (r) {
        github.value = 'https://github.com/' + r.repo; v.file = ''; v.lite = null;
        if (!r.files.length) { files.replaceChildren(h('p', { class: 'now' }, 'آخرین نسخه‌ی این مخزن فایلی برای دانلود نداره.')); return; }
        function list(group, first, set) {
          return h('div', { class: 'files', role: 'radiogroup' }, first, r.files.map(function (f) {
            return h('label', {}, h('input', { type: 'radio', name: group, onchange: function () { set(f.name); dirty = true; } }), h('bdi', { class: 'ltr' }, f.name), h('small', {}, size(f.size)));
          }));
        }
        files.replaceChildren(
          h('div', { class: 'field' }, h('span', { class: 'label' }, h('span', {}, ['فایل اصلی (نسخه‌ی ', h('bdi', {}, r.version), ')'])), list('file', null, function (n) { v.file = n; }),
            h('p', { class: 'help' }, 'برای اندروید، فایلی رو بزن که universal تو اسمشه. نسخه‌های بعدی همین فایل خودکار پیدا می‌شن.')),
          h('details', {}, h('summary', {}, 'نسخه‌ی سبک‌تر هم داشته باشه'),
            list('lite', h('label', {}, h('input', { type: 'radio', name: 'lite', checked: true, onchange: function () { v.lite = ''; } }), h('span', {}, 'نداشته باشه'), h('small')), function (n) { v.lite = n; }),
            h('p', { class: 'help' }, 'برای اندروید معمولا فایل arm64-v8a.')));
        v.lite = '';
      }).catch(fail).then(function () { bring.disabled = false; });
    } }, 'فایل‌ها رو بیار');
    var mirror = toggle('کپی روی سرور خودم هم باشه', app.mirror !== false && !!app.mirror);
    var fits = h('input', { type: 'text', value: app.fits || '', maxlength: 60, placeholder: 'مثلا: ویندوز ۶۴ بیتی' });
    var extra = (app.stores || [])[0] || {};
    var exLabel = h('input', { type: 'text', value: extra.label || '', maxlength: 30, placeholder: 'مثلا: گوگل‌پلی', 'aria-label': 'اسم فروشگاه' });
    var exUrl = h('input', { type: 'url', class: 'ltr', value: extra.url || '', placeholder: 'https://', 'aria-label': 'لینک فروشگاه' });
    var stLabel = h('input', { type: 'text', value: app.store ? app.store.label : 'اپ استور', maxlength: 30 });
    var stUrl = h('input', { type: 'url', class: 'ltr', value: app.store ? app.store.url : '', placeholder: 'https://apps.apple.com/app/…' });
    var guide = h('textarea', { value: (app.guide || []).join('\n'), rows: 5 });

    var partGithub = h('div', { class: 'card form' }, h('div', { class: 'field' }, field('آدرس گیت‌هاب سازنده', github), bring), files,
      h('div', {}, mirror, h('p', { class: 'help' }, 'برای وقتی که گیت‌هاب برای کاربر باز نمی‌شه. فقط تا وقتی نشون داده می‌شه که با فایل گیت‌هاب یکی باشه.')),
      field('توضیح کوتاه (اختیاری)', fits),
      h('div', { class: 'field' }, h('span', { class: 'label' }, 'لینک فروشگاه (اختیاری)'), exLabel, exUrl));
    var partStore = h('div', { class: 'card form' }, field('اسم فروشگاه', stLabel), field('لینک برنامه توی فروشگاه', stUrl));
    function parts(kind) { v.kind = kind; partGithub.hidden = kind !== 'github'; partStore.hidden = kind !== 'store'; }
    parts(v.kind);

    var save = h('button', { class: 'btn main', type: 'submit' }, old ? 'ذخیره' : 'اضافه کن');
    var form = watch(h('form', { onsubmit: function (e) {
      e.preventDefault();
      var stores = [{ label: exLabel.value, url: exUrl.value }].concat((app.stores || []).slice(1));
      run(save, function () {
        return api('app', { id: old ? old.id : '', name: name.value, platform: v.platform, icon: v.icon, kind: v.kind, github: github.value,
          file: v.file, lite: v.lite || '', keep_lite: v.lite === null, mirror: mirror.querySelector('input').checked, fits: fits.value,
          stores: stores, store: { label: stLabel.value, url: stUrl.value }, guide: guide.value });
      }, old ? 'ذخیره شد' : 'اضافه شد').then(function (ok) { if (ok) { dirty = false; location.hash = '#apps'; } });
    } },
      h('div', { class: 'card form' }, field('اسم برنامه', name),
        h('div', { class: 'field' }, h('span', { class: 'label' }, 'آیکون'), h('div', { class: 'iconpick' }, pic, upload,
          h('button', { class: 'btn', type: 'button', onclick: function () { upload.click(); } }, 'انتخاب عکس'))),
        h('div', { class: 'field' }, h('span', { class: 'label' }, 'برای کدوم دستگاه؟'), choose('platform', data.platforms, v.platform, function (x) { v.platform = x; })),
        h('div', { class: 'field' }, h('span', { class: 'label' }, 'از کجا نصب می‌شه؟'), choose('kind', [['github', 'گیت‌هاب سازنده'], ['store', 'فقط فروشگاه']], v.kind, parts))),
      partGithub, partStore,
      h('div', { class: 'card form' }, field('راهنمای نصب', guide, 'هر خط یه مرحله‌ست. خالی بذاری، نشون داده نمی‌شه.')),
      h('div', { class: 'save' }, save, old ? h('button', { class: 'btn danger', type: 'button', onclick: function (e) {
        var b = e.currentTarget;
        sure('«' + old.name + '» برای ' + PLATFORM[old.platform] + ' از سایت و پنل پاک بشه؟ اگه فقط می‌خوای دیده نشه، «توی سایت باشه» رو خاموش کن.', 'آره، پاک کن').then(function (ok) {
          if (ok) run(b, function () { return api('delete', { id: old.id }); }, 'پاک شد').then(function (done) { if (done) { dirty = false; location.hash = '#apps'; } });
        });
      } }, 'پاک کردن') : null)));
    shell('apps', [h('button', { class: 'back', type: 'button', onclick: function () { location.hash = '#apps'; } }, icon('back'), 'برنامه‌ها'),
      h('div', { class: 'head' }, h('h1', {}, old ? ['ویرایش ', h('bdi', {}, old.name)] : 'برنامه‌ی جدید')), form]);
  }

  // ---- texts and look
  function sitePage(page, title, body, collect) {
    var save = h('button', { class: 'btn main', type: 'submit' }, 'ذخیره');
    var form = watch(h('form', { onsubmit: function (e) {
      e.preventDefault();
      run(save, function () { return api('site', collect()); }, 'ذخیره شد و روی سایته').then(function (ok) {
        if (ok) { dirty = false; var y = scrollY; ({ texts: texts, look: look })[page](); scrollTo(0, y); }
      });
    } }, body, h('div', { class: 'save' }, save)));
    shell(page, [h('div', { class: 'head' }, h('h1', {}, title)), form]);
  }
  function texts() {
    var inputs = {}, groups = [];
    data.texts.forEach(function (t) {
      var g = groups.find(function (x) { return x[0] === t.group; });
      if (!g) groups.push(g = [t.group, []]);
      var input = inputs[t.key] = h(t.kind === 'text' ? 'textarea' : 'input', { type: t.kind === 'text' ? null : 'text', id: 't-' + t.key, value: t.value || t.default });
      var reset = h('button', { class: 'reset', type: 'button', hidden: !t.value, onclick: function () { input.value = t.default; reset.hidden = true; dirty = true; } }, 'برگشت به پیش‌فرض');
      input.addEventListener('input', function () { reset.hidden = input.value === t.default; });
      g[1].push(h('div', { class: 'field' }, h('span', { class: 'label' }, h('label', { for: 't-' + t.key }, t.label), reset), input));
    });
    var support = h('input', { type: 'url', class: 'ltr', value: data.look.support_url, placeholder: 'https://t.me/…' });
    groups[groups.length - 1][1].push(field('لینک پشتیبانی', support, 'خالی باشه، توی سایت نشون داده نمی‌شه.'));
    sitePage('texts', 'متن‌ها', groups.map(function (g) { return h('div', { class: 'card form' }, h('h2', {}, g[0]), g[1]); }), function () {
      var all = { support_url: support.value };
      Object.keys(inputs).forEach(function (k) { all[k] = inputs[k].value; });
      return all;
    });
  }
  function look() {
    var mode = data.look.theme, color = data.look.color, own = '#6f2bd1';
    var input = h('input', { type: 'color', value: color || own, oninput: function () { color = input.value; } });
    sitePage('look', 'ظاهر', h('div', { class: 'card form' },
      h('div', { class: 'field' }, h('span', { class: 'label' }, 'تم اول سایت'),
        choose('theme', [['', 'مثل گوشی کاربر'], ['dark', 'تیره'], ['light', 'روشن']], mode, function (x) { mode = x; }),
        h('p', { class: 'help' }, 'کاربر هر وقت بخواد با دکمه‌ی بالای سایت عوضش می‌کنه.')),
      h('div', { class: 'field' }, h('span', { class: 'label' }, 'رنگ دکمه‌ها و لینک‌ها'),
        h('div', { class: 'iconpick' }, input, h('button', { class: 'btn', type: 'button', onclick: function () { input.value = own; color = ''; dirty = true; } }, 'بنفش پیش‌فرض')),
        h('p', { class: 'help' }, 'اگه رنگ خیلی روشن یا تیره باشه، برای هر تم کمی تغییرش می‌دیم تا نوشته‌ها خونده بشن.'))),
      function () { return { theme: mode, color: color }; });
  }
  function account() {
    var a = h('input', { type: 'password', autocomplete: 'current-password', required: true });
    var b = h('input', { type: 'password', autocomplete: 'new-password', required: true, minlength: 10 });
    var save = h('button', { class: 'btn main', type: 'submit' }, 'عوض کردن رمز');
    shell('account', [h('div', { class: 'head' }, h('h1', {}, 'حساب')),
      h('form', { class: 'card form', onsubmit: function (e) {
        e.preventDefault();
        run(save, function () { return api('password', { old: a.value, new: b.value }); }, 'رمز عوض شد. بقیه‌ی دستگاه‌ها از پنل بیرون افتادن.').then(function (ok) { if (ok) a.value = b.value = ''; });
      } }, field('رمز فعلی', a), field('رمز جدید', b, 'حداقل ۱۰ حرف.'), h('div', {}, save)),
      h('div', { class: 'head narrow' }, h('button', { class: 'btn', type: 'button', onclick: flip }, icon('moon'), 'تم پنل'), h('button', { class: 'btn', type: 'button', onclick: out }, icon('exit'), 'خروج'))]);
  }

  load().then(route, function (e) { if (!root.firstChild) { gate(); if (!/وارد شو/.test(e.message)) fail(e); } });
})();

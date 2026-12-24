#!/usr/bin/env python3
"""Finds the latest official release of every app, keeps verified copies, writes the page.

  update.py            check GitHub, refresh the copies, rebuild the page
  update.py --render   only rebuild the page (after editing apps.json or the template)

The admin panel (panel.py) imports this file and uses the same functions and the same locks.

Rule the page depends on: a file is served from this server only while its SHA-256 equals the
one GitHub publishes for it. The copy is hashed again on every run, not only when it arrives.
"""
import contextlib
import datetime as dt
import fcntl
import hashlib
import html
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.environ.get("APPSITE_WEB", "/var/www/appsite")
STATE = os.environ.get("APPSITE_STATE", "/var/lib/appsite")
CONFIG = os.path.join(STATE, "apps.json")          # the owner's own list, written by the panel
DEFAULTS = os.path.join(HERE, "apps.default.json")  # what a new site starts with
STATE_FILE = os.path.join(STATE, "state.json")
ICONS = os.path.join(STATE, "icons")
API = os.environ.get("APPSITE_API", "https://api.github.com")
GITHUB = os.environ.get("APPSITE_GITHUB", "https://github.com")
MAX_BYTES = 700 * 1024 * 1024
TEHRAN = dt.timezone(dt.timedelta(hours=3, minutes=30))
PLATFORMS = [("android", "اندروید"), ("ios", "آیفون"), ("windows", "ویندوز")]

# Every text a visitor reads: key, group, label in the panel, default, "line" or "text".
TEXTS = [
    ("name", "بالای صفحه", "اسم سایت", "دانلود برنامه‌ها", "line"),
    ("title", "بالای صفحه", "تیتر بزرگ", "آخرین نسخه‌ی برنامه رو از خود سازنده‌ش بگیر", "line"),
    ("lead", "بالای صفحه", "توضیح زیر تیتر",
     "گشتن توی گیت‌هاب برای خیلی‌ها سخته. ما فقط لینک درست رو جلوی دستت گذاشتیم و به فایل‌ها دست نمی‌زنیم.", "text"),
    ("hint", "بالای صفحه", "پیام تشخیص دستگاه",
     "دستگاهت رو خودمون تشخیص دادیم. اگه برای یه دستگاه دیگه می‌خوای، از همین بالا عوضش کن.", "text"),
    ("btn_github", "دکمه‌ها", "دکمه‌ی اصلی دانلود", "دانلود از گیت‌هاب سازنده", "line"),
    ("btn_copy", "دکمه‌ها", "دکمه‌ی دانلود از سرور خودت", "گیت‌هاب باز نشد؟ از سرور ما بگیر", "line"),
    ("btn_official", "دکمه‌ها", "دکمه وقتی فایل پیدا نشده", "صفحه‌ی دانلود رسمی", "line"),
    ("btn_lite", "دکمه‌ها", "لینک نسخه‌ی سبک", "نسخه‌ی سبک‌تر برای گوشی‌های جدید", "line"),
    ("same", "اعتماد", "پیام یکی بودن فایل‌ها", "هر دو فایل یکی‌ان", "line"),
    ("file_github", "اعتماد", "اسم ردیف اول", "فایل گیت‌هاب", "line"),
    ("file_ours", "اعتماد", "اسم ردیف دوم", "فایل سرور ما", "line"),
    ("check", "اعتماد", "عنوان بخش چک کردن", "خودم می‌خوام چک کنم", "line"),
    ("check_text", "اعتماد", "توضیح کد SHA-256",
     "هر فایل یه کد داره به اسم SHA-256. اگه حتی یه ذره از فایل عوض بشه، این کد هم کلاً عوض می‌شه. "
     "کدی که گیت‌هاب برای این فایل اعلام کرده اینه:", "text"),
    ("guide", "اعتماد", "عنوان راهنمای نصب", "راهنمای نصب", "line"),
    ("foot_title", "پایین صفحه", "عنوان", "این فایل‌ها از کجا میان؟", "line"),
    ("foot_text", "پایین صفحه", "متن (هر خط یه پاراگراف)",
     "این سایت مال سازنده‌های این برنامه‌ها نیست. دکمه‌ی اصلی هر برنامه مستقیم به فایل خود سازنده توی گیت‌هاب یا به اپ استور می‌ره.\n"
     "برای بعضی برنامه‌ها یه کپی هم روی سرور خودمون هست، برای وقتی که گیت‌هاب باز نمی‌شه. سرور کد SHA-256 هر کپی رو "
     "با کد گیت‌هاب مقایسه می‌کنه و اگه یکی نباشن، اون کپی از سایت برداشته می‌شه.", "text"),
    ("support_label", "پایین صفحه", "اسم لینک پشتیبانی", "پشتیبانی", "line"),
]


def log(msg):
    print(msg, flush=True)


@contextlib.contextmanager
def locked(name, wait=True):
    """"run" covers a whole check, "files" only the moment the list, the state or the page is
    written, so the panel can save while a long download is still going on."""
    os.makedirs(STATE, exist_ok=True)
    with open(os.path.join(STATE, name + ".lock"), "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        yield


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def load_config():
    return read_json(CONFIG, None) or read_json(DEFAULTS, None)


def load_states():
    try:
        return read_json(STATE_FILE, {})
    except ValueError:
        return {}


# ---------------------------------------------------------------- GitHub

def open_url(url, timeout=60):
    req = urllib.request.Request(url, headers={
        "User-Agent": "appsite-updater",
        "Accept": "application/vnd.github+json" if url.startswith(API) else "*/*",
    })
    return urllib.request.urlopen(req, timeout=timeout)


def describe(asset, repo):
    """The fields the page needs, or None when the entry is not what GitHub normally sends."""
    url = asset.get("browser_download_url") or ""
    name = asset.get("name") or ""
    if not url.startswith(f"{GITHUB}/{repo}/releases/download/"):
        return None
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,150}", name):
        return None
    m = re.fullmatch(r"sha256:([0-9a-f]{64})", asset.get("digest") or "")
    return {"name": name, "url": url, "size": int(asset.get("size") or 0),
            "sha256": m.group(1) if m else ""}


def pick(assets, patterns, skip):
    """Patterns are tried in order, so the first one is the preferred file."""
    left = [a for a in assets if not (skip and re.search(skip, a["name"], re.I))]
    for pattern in patterns:
        for asset in left:
            if re.search(pattern, asset["name"]):
                return asset
    return None


def latest(app):
    # /releases/latest never returns a pre-release or a draft.
    repo = app["github"]
    with open_url(f"{API}/repos/{repo}/releases/latest") as r:
        rel = json.load(r)
    assets = [d for d in (describe(a, repo) for a in rel.get("assets") or []) if d]
    lite = pick(assets, [app["lite"]], app.get("skip")) if app.get("lite") else None
    return {
        "version": re.sub(r"^v(?=\d)", "", str(rel.get("tag_name") or "")),
        "page": f"{GITHUB}/{repo}/releases/tag/{urllib.parse.quote(str(rel.get('tag_name') or ''))}",
        "published": rel.get("published_at") or "",
        "file": pick(assets, app["pick"], app.get("skip")),
        "lite": lite,
    }


def source_of(app):
    """Changes when the app points at another project or file: the old state is then void."""
    return hashlib.sha256(json.dumps([app.get(k) for k in ("github", "pick", "skip", "lite")])
                          .encode()).hexdigest()[:16]


def state_of(app, states):
    state = states.get(app["id"]) or {}
    return state if state.get("source") in (None, source_of(app)) else {}


def why(error):
    """The reason a check failed, in words the owner can act on."""
    if isinstance(error, urllib.error.HTTPError):
        if error.code == 404:
            return "گیت‌هاب این مخزن رو پیدا نکرد یا هنوز نسخه‌ی پایداری نداده."
        if error.code in (403, 429):
            return "گیت‌هاب فعلاً جواب نمی‌ده (سقف درخواست). بررسی بعدی دوباره امتحان می‌شه."
    return "به گیت‌هاب وصل نشدیم. بررسی بعدی دوباره امتحان می‌شه."


# ---------------------------------------------------------------- verified copies

def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_part(text):
    return re.sub(r"[^A-Za-z0-9._+-]", "_", text).lstrip(".") or "x"


def fetch_copy(app, rel, progress):
    """Downloads next to the final place, verifies, then renames: a half file is never served."""
    asset = rel["file"]
    if not asset["sha256"]:
        raise ValueError("GitHub gives no SHA-256 for this file, so no copy is kept")
    if not 0 < asset["size"] <= MAX_BYTES:
        raise ValueError(f"unexpected size {asset['size']}")
    folder = os.path.join(WEB, "files", app["id"], safe_part(rel["version"]))
    os.makedirs(folder, exist_ok=True)
    if shutil.disk_usage(folder).free < asset["size"] + 300 * 1024 * 1024:
        raise OSError("not enough free disk space")
    final = os.path.join(folder, asset["name"])
    part = final + ".part"
    try:
        h, got = hashlib.sha256(), 0
        with open_url(asset["url"], timeout=120) as r, open(part, "wb") as f:
            while chunk := r.read(1 << 20):
                got += len(chunk)
                if got > asset["size"]:
                    raise ValueError("file is larger than GitHub says")
                h.update(chunk)
                f.write(chunk)
                progress(app, got, asset["size"])
        if got != asset["size"]:
            raise ValueError(f"incomplete: {got} of {asset['size']} bytes")
        if h.hexdigest() != asset["sha256"]:
            raise ValueError("SHA-256 does not match GitHub")
        os.chmod(part, 0o644)
        os.replace(part, final)
    finally:
        if os.path.exists(part):
            os.unlink(part)
    return {"version": rel["version"], "path": os.path.relpath(final, WEB),
            "name": asset["name"], "size": asset["size"], "sha256": asset["sha256"]}


def copy_is_good(copy):
    path = os.path.join(WEB, copy["path"])
    return os.path.isfile(path) and sha256_of(path) == copy["sha256"]


def refresh(app, old, progress=lambda *a: None):
    """New state of one app. Whatever fails, the last good state stays."""
    if not app.get("github"):
        return {}
    state = dict(old, source=source_of(app))
    state.pop("error", None)
    state.pop("copy_error", None)
    try:
        state["release"] = latest(app)
        state["checked"] = int(time.time())
    except Exception as e:
        state["error"] = why(e)
        log(f"[{app['id']}] GitHub check failed, keeping the last known release: {e}")

    rel, copy = state.get("release"), state.get("copy")
    if copy and not app.get("mirror"):
        copy = None
    if copy and not copy_is_good(copy):
        log(f"[{app['id']}] the copy on this server is missing or changed; it is taken off the page")
        copy = None
    if copy and rel and rel["file"] and copy["version"] == rel["version"] \
            and copy["sha256"] != rel["file"]["sha256"]:
        log(f"[{app['id']}] the publisher replaced the file of {rel['version']}; the old copy is dropped")
        copy = None

    if app.get("mirror") and rel and rel["file"]:
        if not rel["file"]["sha256"]:
            state["copy_error"] = "گیت‌هاب برای این فایل کد SHA-256 نداده، برای همین کپی نگه نمی‌داریم."
        elif not copy or copy["sha256"] != rel["file"]["sha256"]:
            for attempt in range(1, 4):
                try:
                    copy = fetch_copy(app, rel, progress)
                    state.pop("copy_error", None)
                    log(f"[{app['id']}] {rel['version']} copied and verified")
                    break
                except (ValueError, OSError) as e:
                    state["copy_error"] = "کپی فایل کامل یا سالم نیومد. بررسی بعدی دوباره امتحان می‌شه."
                    if "disk space" in str(e):
                        state["copy_error"] = "فضای خالی سرور برای کپی این فایل کافی نیست."
                    log(f"[{app['id']}] copy attempt {attempt} failed: {e}")
                    time.sleep(float(os.environ.get("APPSITE_RETRY_WAIT", "10")) * attempt)
    state.pop("copy", None)
    if copy:
        state["copy"] = copy
    return state


def drop_old_files(states):
    keep = {os.path.join(WEB, s["copy"]["path"]) for s in states.values() if s.get("copy")}
    root = os.path.join(WEB, "files")
    for folder, _, names in os.walk(root, topdown=False):
        for name in names:
            path = os.path.join(folder, name)
            if path not in keep:
                os.unlink(path)
        if folder != root and not os.listdir(folder):
            os.rmdir(folder)


# ---------------------------------------------------------------- page

def fa(value):
    return str(value).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def jalali(day):
    g_days = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy, gm, gd = day.year, day.month, day.day
    gy2 = gy + 1 if gm > 2 else gy
    days = (355666 + 365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400
            + gd + g_days[gm - 1])
    jy = -1595 + 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        return jy, 1 + days // 31, 1 + days % 31
    return jy, 7 + (days - 186) // 30, 1 + (days - 186) % 30


MONTHS = ("فروردین اردیبهشت خرداد تیر مرداد شهریور مهر آبان آذر دی بهمن اسفند").split()


def fa_date(moment):
    y, m, d = jalali(moment.astimezone(TEHRAN))
    return f"{fa(d)} {MONTHS[m - 1]} {fa(y)}"


def fa_size(size):
    return f"{fa(max(1, round(size / 1_000_000)))} مگابایت"


def esc(value):
    return html.escape(str(value), quote=True)


def web_url(value):
    if not str(value).startswith("https://") and not str(value).startswith(GITHUB):
        raise ValueError(f"a link must start with https:// : {value}")
    return esc(value)


def barcode(sha):
    """The SHA-256 drawn as 32 bars, one per byte: equal files give equal drawings."""
    bars = "".join(
        f'<rect x="{i * 6}" y="{28 - h}" width="4" height="{h}" rx="1"/>'
        for i, h in enumerate(4 + b * 24 // 255 for b in bytes.fromhex(sha)))
    return f'<svg class="bars" viewBox="0 0 190 28" aria-hidden="true">{bars}</svg>'


def out(href, label, cls):
    return f'<a class="{cls}" href="{web_url(href)}" rel="noopener">{label}</a>'


def row(app, state, t):
    rel = state.get("release")
    copy = state.get("copy") if app.get("mirror") else None
    asset = rel["file"] if rel else None
    store = app.get("store")
    parts = []

    if app.get("icon"):
        icon = f'<img class="icon" src="assets/icons/{esc(app["icon"])}" alt="" width="60" height="60">'
    else:
        icon = f'<span class="icon letter" aria-hidden="true">{esc(app["name"][0].upper())}</span>'
    if store:
        source = '<span class="from">نصب از خود اپ استور</span>'
    else:
        home = f'{GITHUB}/{app["github"]}'
        source = (f'<span class="from">سازنده: <a href="{web_url(home)}" rel="noopener">'
                  f'<bdi dir="ltr">github.com/{esc(app["github"])}</bdi></a></span>')
    parts.append(f'<header>{icon}<div><h3><bdi>{esc(app["name"])}</bdi></h3>{source}</div></header>')

    facts = []
    if rel and rel["version"]:
        facts.append(f'<li>نسخه‌ی <bdi dir="ltr">{esc(rel["version"])}</bdi></li>')
        if rel["published"]:
            when = dt.datetime.fromisoformat(rel["published"].replace("Z", "+00:00"))
            facts.append(f"<li>{fa_date(when)}</li>")
    if asset:
        facts.append(f'<li>{fa_size(asset["size"])}</li>')
    if app.get("fits") and asset:
        facts.append(f'<li>{esc(app["fits"])}</li>')
    if facts:
        parts.append(f'<ul class="facts">{"".join(facts)}</ul>')

    # The publisher's own link always comes first; our copy is the way round a blocked GitHub.
    if store:
        parts.append(f'<div class="get">{out(store["url"], "باز کردن در " + esc(store["label"]), "main")}</div>')
    else:
        if asset:
            main = out(asset["url"], t["btn_github"], "main")
        else:
            main = out(f'{GITHUB}/{app["github"]}/releases/latest', t["btn_official"], "main")
        extra = ""
        if copy:
            note = "" if rel and copy["version"] == rel["version"] else \
                f' <small>(نسخه‌ی <bdi dir="ltr">{esc(copy["version"])}</bdi>)</small>'
            href = urllib.parse.quote(copy["path"])
            extra = (f'<a class="second" href="{esc(href)}" download>'
                     f'{t["btn_copy"]}{note}</a>')
        parts.append(f'<div class="get">{main}{extra}</div>')

    small = [out(s["url"], "نصب از " + esc(s["label"]), "") for s in app.get("stores", [])]
    if rel and rel.get("lite"):
        small.append(out(rel["lite"]["url"],
                         f'{t["btn_lite"]} ({fa_size(rel["lite"]["size"])})', ""))
    if small:
        parts.append(f'<p class="more">{"".join(small)}</p>')

    # Only drawn for the same release: two different versions rightly have different codes.
    if copy and asset and copy["sha256"] == asset["sha256"]:
        parts.append(
            '<figure class="match"><div><span>' + t["file_github"] + '</span>' + barcode(asset["sha256"]) +
            '</div><div><span>' + t["file_ours"] + '</span>' + barcode(copy["sha256"]) +
            '</div><figcaption>' + t["same"] + '</figcaption></figure>')

    if app.get("guide"):
        steps = "".join(f"<li>{esc(s)}</li>" for s in app["guide"])
        parts.append(f"<details><summary>{t['guide']}</summary><ol>{steps}</ol></details>")

    if asset and asset["sha256"]:
        sha = asset["sha256"]
        name = esc(asset["name"])
        how = ""
        if app["platform"] == "windows":
            how = ('<p>توی پوشه‌ی فایل، PowerShell رو باز کن و این رو بزن. باید همین کد رو نشون بده:</p>'
                   f'<code class="cmd" dir="ltr">certutil -hashfile "{name}" SHA256</code>')
        parts.append(
            f"<details><summary>{t['check']}</summary><p>{t['check_text']}</p>"
            f'<div class="sha"><code dir="ltr">{sha}</code>'
            f'<button type="button" data-copy="{sha}" hidden>کپی</button></div>{how}'
            '<p class="more">' + out(rel["page"], "دیدن همین کد روی گیت‌هاب", "") +
            out(f"https://www.virustotal.com/gui/file/{sha}", "بررسی با آنتی‌ویروس‌ها در VirusTotal", "") +
            "</p></details>")
    return f'<article class="app">{"".join(parts)}</article>'


def mix(color, other, share):
    a, b = (bytes.fromhex(c[1:]) for c in (color, other))
    return "#" + "".join(f"{round(x + (y - x) * share):02x}" for x, y in zip(a, b))


def contrast(one, two):
    def light(color):
        parts = [v / 255 for v in bytes.fromhex(color[1:])]
        r, g, b = (v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in parts)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    high, low = sorted((light(one), light(two)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def readable(color, against, toward):
    """The nearest shade of the chosen colour that can still be read there."""
    for step in range(0, 101, 4):
        shade = mix(color, toward, step / 100)
        if min(contrast(shade, a) for a in against) >= 4.6:
            return shade
    return toward


def color_css(color):
    """The owner picks one colour; both themes get shades of it that stay readable."""
    if not color:
        return ""
    fill = readable(color, ["#ffffff"], "#000000")
    light = readable(color, ["#ffffff", "#f3f1f8"], "#000000")
    dark = readable(color, ["#1e1b27", "#15131c"], "#ffffff")
    over = mix(fill, "#000000", 0.16)
    night = f"--accent:{dark};--fill:{fill};--fill-over:{over}"
    return (f":root{{--accent:{light};--fill:{fill};--fill-over:{over}}}\n"
            f"@media (prefers-color-scheme:dark){{:root:not([data-theme=light]){{{night}}}}}\n"
            f":root[data-theme=dark]{{{night}}}\n")


def stamp(css):
    """Part of the asset links, so browsers fetch them again only when they change."""
    h = hashlib.sha256(css.encode())
    for name in ("app.css", "app.js", "theme.js"):
        with open(os.path.join(HERE, "assets", name), "rb") as f:
            h.update(f.read())
    return h.hexdigest()[:10]


def render(config, states):
    site = config["site"]
    t = {key: esc(site.get(key) or default) for key, _, _, default, _ in TEXTS}
    sections, tabs = [], []
    for key, label in PLATFORMS:
        apps = [a for a in config["apps"] if a["platform"] == key and not a.get("hidden")]
        if not apps:
            continue
        tabs.append(f'<a href="#{key}" data-tab="{key}">{label}</a>')
        rows = "".join(row(a, state_of(a, states), t) for a in apps)
        sections.append(f'<section id="{key}" aria-labelledby="h-{key}">'
                        f'<h2 id="h-{key}">برنامه‌های {label}</h2>{rows}</section>')
    checks = [c for c in (state_of(a, states).get("checked") for a in config["apps"]
                          if not a.get("hidden")) if c]
    checked = ""
    if checks:
        when = dt.datetime.fromtimestamp(min(checks), TEHRAN)
        checked = f"آخرین بار {fa_date(when)} ساعت {fa(when.strftime('%H:%M'))} نسخه‌ها رو با گیت‌هاب چک کردیم."
    support = out(site["support_url"], t["support_label"], "") if site.get("support_url") else ""
    css = color_css(site.get("color"))
    mark = stamp(css)
    theme = site.get("theme")
    with open(os.path.join(HERE, "template.html"), encoding="utf-8") as f:
        page = f.read()
    values = {
        "NAME": t["name"], "TITLE": t["title"], "LEAD": t["lead"], "HINT": t["hint"],
        "FOOTTITLE": t["foot_title"],
        "FOOTTEXT": "".join(f"<p>{line}</p>" for line in t["foot_text"].splitlines() if line.strip()),
        "TABS": "".join(tabs), "SECTIONS": "".join(sections), "CHECKED": checked, "SUPPORT": support,
        "THEME": f' data-theme="{theme}"' if theme in ("light", "dark") else "",
        "COLOR": f'<link rel="stylesheet" href="assets/color.css?{mark}">' if css else "",
        "STAMP": mark,
    }
    return re.sub(r"\{\{([A-Z]+)\}\}", lambda m: values[m.group(1)], page), css


def write(path, text, mode=0o644):
    tmp = path + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def publish(config, states):
    """Writes the page. Call it with the "files" lock held. A broken list raises before that."""
    page, css = render(config, states)
    os.makedirs(os.path.join(WEB, "files"), exist_ok=True)
    shutil.copytree(os.path.join(HERE, "assets"), os.path.join(WEB, "assets"), dirs_exist_ok=True)
    if os.path.isdir(ICONS):
        shutil.copytree(ICONS, os.path.join(WEB, "assets", "icons"), dirs_exist_ok=True)
    write(os.path.join(WEB, "assets", "color.css"), css)
    write(os.path.join(WEB, "index.html"), page)


def save_state(app, state):
    """Stores one finished app against the list as it is now: it may have been edited meanwhile."""
    with locked("files"):
        config, states = load_config(), load_states()
        now = {a["id"]: a for a in config["apps"]}
        if app["id"] in now and source_of(now[app["id"]]) == source_of(app):
            states[app["id"]] = state
        states = {k: v for k, v in states.items() if k in now}
        write(STATE_FILE, json.dumps(states, ensure_ascii=False, indent=1))
        publish(config, states)


def check(only=None, wait=False, progress=lambda *a: None):
    """One round over all apps, or over the ids in `only`."""
    with locked("run", wait):
        for app in load_config()["apps"]:
            if only is None or app["id"] in only:
                progress(app, 0, 0)
                save_state(app, refresh(app, state_of(app, load_states()), progress))
        with locked("files"):
            config, states = load_config(), load_states()
            publish(config, states)
            drop_old_files({a["id"]: state_of(a, states) for a in config["apps"] if a.get("mirror")})
    log("page written")


def main():
    os.makedirs(STATE, exist_ok=True)
    if not os.path.exists(CONFIG):
        shutil.copyfile(DEFAULTS, CONFIG)
    if "--render" in sys.argv:
        with locked("files"):
            publish(load_config(), load_states())
        log("page written")
        return
    try:
        check()
    except BlockingIOError:
        log("another check is still running")


if __name__ == "__main__":
    main()

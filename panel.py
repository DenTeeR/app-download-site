#!/usr/bin/env python3
"""The admin panel of the download site, served at /admin/ through Nginx or Apache.

  panel.py --serve          run the panel (systemd does this)
  panel.py --new-password   make a new random password, print it, sign everybody out

It listens on a socket file only the web server can open, never on a network port.
"""
import base64
import hashlib
import hmac
import http.server
import json
import os
import queue
import re
import secrets
import shutil
import socketserver
import sys
import threading
import time
import urllib.parse

import update as site

HERE = os.path.dirname(os.path.abspath(__file__))
SOCKET = os.environ.get("APPSITE_SOCKET", "/run/appsite/panel.sock")
SECRET = os.path.join(site.STATE, "panel.json")
BASE = "/admin/"
IDLE, LONGEST = 12 * 3600, 7 * 86400
TRIES, PAUSE = 5, 15 * 60
MAX_BODY = 600 * 1024
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; font-src 'self'; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
STATIC = {"": ("panel.html", "text/html; charset=utf-8"),
          "panel.css": ("panel.css", "text/css; charset=utf-8"),
          "panel.js": ("panel.js", "text/javascript; charset=utf-8")}


class Refused(Exception):
    """A message for the person using the panel."""

    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------- password and sessions

def scrypt(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** 15, r=8, p=1,
                          maxmem=64 * 1024 * 1024, dklen=32)


def set_password(password):
    salt = secrets.token_bytes(16)
    os.makedirs(site.STATE, exist_ok=True)
    site.write(SECRET, json.dumps({"salt": base64.b64encode(salt).decode(),
                                   "hash": base64.b64encode(scrypt(password, salt)).decode()}), 0o600)


def password_mark():
    """Part of every session: changing the password anywhere ends all of them."""
    return (site.read_json(SECRET, None) or {}).get("hash", "")


one_at_a_time = threading.Lock()   # scrypt is heavy on purpose; parallel guesses must not pile up


def password_ok(password):
    saved = site.read_json(SECRET, None)
    if not saved or not isinstance(password, str) or len(password) > 200:
        return False
    with one_at_a_time:
        got = scrypt(password, base64.b64decode(saved["salt"]))
    return hmac.compare_digest(got, base64.b64decode(saved["hash"]))


class Door:
    """Sessions and the pause after wrong passwords. Kept in memory: a restart signs out."""

    def __init__(self):
        self.lock = threading.Lock()
        self.sessions = {}
        self.wrong = {}

    def attempt(self, ip):
        """Counts before the password is checked, so parallel guesses are counted too."""
        now = time.time()
        with self.lock:
            self.wrong = {k: v for k, v in self.wrong.items() if v[1] > now}
            count, until = self.wrong.get(ip, (0, 0))
            if count >= TRIES:
                raise Refused(f"رمز چند بار اشتباه وارد شد. {site.fa(max(1, round((until - now) / 60)))} دقیقه‌ی دیگه دوباره امتحان کن.", 429)
            self.wrong[ip] = (count + 1, now + PAUSE)

    def open(self, ip):
        now, token = time.time(), secrets.token_urlsafe(32)
        with self.lock:
            self.wrong.pop(ip, None)
            self.sessions = {k: v for k, v in self.sessions.items() if v["idle"] > now}
            self.sessions[token] = {"csrf": secrets.token_urlsafe(24), "idle": now + IDLE,
                                    "end": now + LONGEST, "mark": password_mark()}
        return token

    def who(self, token):
        now = time.time()
        with self.lock:
            s = self.sessions.get(token or "")
            if not s:
                return None
            if now > min(s["idle"], s["end"]) or s["mark"] != password_mark():
                del self.sessions[token]
                return None
            s["idle"] = now + IDLE
            return s

    def close(self, token):
        with self.lock:
            self.sessions.pop(token, None)


door = Door()


# ---------------------------------------------------------------- background checks

class Worker(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.jobs = queue.Queue()
        self.now = {"busy": False, "app": "", "name": "", "done": 0, "size": 0}

    def ask(self, ids=None):
        if self.jobs.qsize() < 20:
            self.now.update(busy=True)
            self.jobs.put(ids)

    def step(self, app, done, size):
        self.now.update(app=app["id"], name=app["name"], done=done, size=size)

    def run(self):
        while True:
            ids = self.jobs.get()
            self.now.update(busy=True, app="", name="", done=0, size=0)
            try:
                site.check(ids, wait=True, progress=self.step)
            except Exception as e:
                site.log(f"check from the panel failed: {e!r}")
            if self.jobs.empty():
                self.now.update(busy=False)


worker = Worker()


# ---------------------------------------------------------------- what the panel may save

def line(value, limit, what, need=False):
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value or "")).strip()
    if need and not text:
        raise Refused(f"{what} خالیه.")
    if len(text) > limit:
        raise Refused(f"{what} خیلی بلنده (حداکثر {site.fa(limit)} حرف).")
    return text


def lines(value, limit, what):
    text = "\n".join(x.strip() for x in str(value or "").splitlines() if x.strip())
    text = re.sub(r"[\x00-\x09\x0b-\x1f\x7f]+", " ", text)
    if len(text) > limit:
        raise Refused(f"{what} خیلی بلنده (حداکثر {site.fa(limit)} حرف).")
    return text


def link(value, what, need=True):
    url = line(value, 500, what, need)
    if not url:
        return ""
    if re.search(r'[\s"<>\\]', url) or not re.match(r"https://[^/?#@]+\.[^/?#@]+([/?#]|$)", url):
        raise Refused(f"{what} باید یه لینک کامل باشه که با https:// شروع می‌شه.")
    return url


def repo_name(value):
    """Takes "owner/name" or any link inside the project."""
    text = re.sub(r"^(https?://)?(www\.)?github\.com/", "", str(value or "").strip())
    m = re.match(r"([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9._-]{1,100})(?:[/?#].*)?$", text)
    name = re.sub(r"\.git$", "", m.group(2)) if m else ""
    if not name.strip("."):
        raise Refused("آدرس گیت‌هاب درست نیست. نمونه: https://github.com/2dust/v2rayNG")
    return f"{m.group(1)}/{name}"


def pattern_for(name):
    """A rule that finds the same file in later releases: only its version number may differ."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,150}", str(name or "")):
        raise Refused("اسم این فایل قابل قبول نیست.")
    parts = re.split(r"(\d+(?:\.\d+)+)", name)
    return "^" + "".join(r"\d+(\.\d+)+" if i % 2 else re.escape(p) for i, p in enumerate(parts)) + "$"


def clean_app(raw, old, taken):
    platform = raw.get("platform")
    if platform not in dict(site.PLATFORMS):
        raise Refused("دستگاه رو انتخاب کن.")
    app = {"id": old["id"] if old else "", "platform": platform,
           "name": line(raw.get("name"), 40, "اسم برنامه", True)}
    if not old:
        slug = re.sub(r"[^a-z0-9]+", "-", app["name"].lower()).strip("-") or "app"
        app["id"] = f"{slug}-{platform}"
        n = 2
        while app["id"] in taken:
            app["id"], n = f"{slug}-{platform}-{n}", n + 1
    icon = str(raw.get("icon") or "")
    if icon:
        known = [os.path.join(site.ICONS, icon), os.path.join(HERE, "assets", "icons", icon)]
        if not re.fullmatch(r"[a-z0-9-]+\.(png|webp|jpg)", icon) or not any(map(os.path.isfile, known)):
            raise Refused("آیکون پیدا نشد. دوباره انتخابش کن.")
        app["icon"] = icon
    if raw.get("kind") == "store":
        store = raw.get("store") or {}
        app["store"] = {"label": line(store.get("label"), 30, "اسم فروشگاه", True),
                        "url": link(store.get("url"), "لینک فروشگاه")}
    else:
        app["github"] = repo_name(raw.get("github"))
        same = old and old.get("github") == app["github"]
        if raw.get("file"):
            app["pick"] = [pattern_for(raw["file"])]
        elif same:
            app["pick"] = old["pick"]
            if old.get("skip"):
                app["skip"] = old["skip"]
        else:
            raise Refused("فایل برنامه رو انتخاب کن: «فایل‌ها رو بیار» رو بزن و یکی رو انتخاب کن.")
        if raw.get("lite"):
            app["lite"] = pattern_for(raw["lite"])
        elif raw.get("keep_lite") and same and old.get("lite"):
            app["lite"] = old["lite"]
        app["mirror"] = bool(raw.get("mirror"))
        stores = [{"label": line(s.get("label"), 30, "اسم فروشگاه", True),
                   "url": link(s.get("url"), "لینک فروشگاه")}
                  for s in (raw.get("stores") or [])[:4] if s.get("label") or s.get("url")]
        if stores:
            app["stores"] = stores
        fits = line(raw.get("fits"), 60, "توضیح کوتاه")
        if fits:
            app["fits"] = fits
    guide = lines(raw.get("guide"), 2000, "راهنمای نصب").splitlines()
    if guide:
        app["guide"] = guide
    if old and old.get("hidden"):
        app["hidden"] = True
    return app


def clean_site(raw, old):
    new = {k: v for k, v in old.items() if k in ("support_url", "color", "theme")}
    texts = {k: old[k] for k in old if k not in new}
    for key, _, label, default, kind in site.TEXTS:
        if key in raw:
            value = lines(raw[key], 1500, label) if kind == "text" else line(raw[key], 120, label)
            texts.pop(key, None)
            if value and value != default:   # only real changes are kept, so "default" stays default
                texts[key] = value
    if "support_url" in raw:
        new["support_url"] = link(raw["support_url"], "لینک پشتیبانی", False)
    if "color" in raw:
        if raw["color"] and not re.fullmatch(r"#[0-9a-f]{6}", str(raw["color"])):
            raise Refused("این رنگ درست نیست.")
        new["color"] = raw["color"] or ""
    if "theme" in raw:
        if raw["theme"] not in ("", "light", "dark"):
            raise Refused("این تم رو نمی‌شناسیم.")
        new["theme"] = raw["theme"]
    return dict(texts, **{k: v for k, v in new.items() if v})


def change(edit):
    """One change of the list: the page is built from it first, so a bad list is never stored."""
    with site.locked("files"):
        config = site.load_config()
        result = edit(config)
        states = site.load_states()
        site.render(config, states)
        site.write(site.CONFIG, json.dumps(config, ensure_ascii=False, indent=2))
        site.publish(config, states)
    return result


def find(config, app_id):
    for i, app in enumerate(config["apps"]):
        if app["id"] == app_id:
            return i, app
    raise Refused("این برنامه دیگه توی لیست نیست. صفحه رو تازه کن.", 404)


# ---------------------------------------------------------------- actions

def see_state(_):
    config, states = site.load_config(), site.load_states()
    apps = []
    for app in config["apps"]:
        state = site.state_of(app, states)
        rel, copy = state.get("release"), state.get("copy")
        asset = rel and rel.get("file")
        apps.append(dict(app, status={
            "version": rel["version"] if rel else "", "file": asset["name"] if asset else "",
            "size": asset["size"] if asset else 0,
            "lite": rel["lite"]["name"] if rel and rel.get("lite") else "",
            "copy": copy["version"] if copy and app.get("mirror") else "",
            "error": state.get("error", ""), "copy_error": state.get("copy_error", "") if app.get("mirror") else "",
            "missing": bool(rel and not asset), "checked": state.get("checked", 0)}))
    used = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(os.path.join(site.WEB, "files"))
               for f in fs)
    texts = [{"key": k, "group": g, "label": label, "default": default, "kind": kind,
              "value": config["site"].get(k, "")} for k, g, label, default, kind in site.TEXTS]
    look = {k: config["site"].get(k, "") for k in ("support_url", "color", "theme")}
    return {"apps": apps, "platforms": site.PLATFORMS, "texts": texts, "look": look, "job": worker.now,
            "used": used, "free": shutil.disk_usage(site.WEB).free}


def see_job(_):
    return worker.now


def see_release(query):
    repo = repo_name(query.get("repo"))
    try:
        with site.open_url(f"{site.API}/repos/{repo}/releases/latest", timeout=20) as r:
            rel = json.load(r)
    except Exception as e:
        raise Refused(site.why(e).replace(" بررسی بعدی دوباره امتحان می‌شه.", " کمی بعد دوباره امتحان کن."), 502)
    files = [f for f in (site.describe(a, repo) for a in rel.get("assets") or []) if f]
    files = [{"name": f["name"], "size": f["size"], "coded": bool(f["sha256"])} for f in files
             if not re.search(r"\.(sig|asc|sha256|sha256sum|txt|json|yml|yaml|blockmap|dgst)$", f["name"], re.I)]
    return {"repo": repo, "version": str(rel.get("tag_name") or ""), "files": files}


def do_app(raw):
    def edit(config):
        old = None
        if raw.get("id"):
            i, old = find(config, raw["id"])
        app = clean_app(raw, old, {a["id"] for a in config["apps"]})
        if old:
            config["apps"][i] = app
        elif len(config["apps"]) >= 60:
            raise Refused("لیست پر شده (۶۰ برنامه).")
        else:
            config["apps"].append(app)
        return app, old
    app, old = change(edit)
    if app.get("github") and (not old or site.source_of(old) != site.source_of(app)
                              or bool(old.get("mirror")) != app["mirror"]):
        worker.ask([app["id"]])
    return {"id": app["id"]}


def do_switch(raw):
    field, on = raw.get("field"), bool(raw.get("on"))

    def edit(config):
        _, app = find(config, raw.get("id"))
        if field == "shown":
            app.pop("hidden", None)
            if not on:
                app["hidden"] = True
        elif field == "mirror" and app.get("github"):
            app["mirror"] = on
        else:
            raise Refused("این تنظیم رو نمی‌شناسیم.")
    change(edit)
    if field == "mirror":
        worker.ask([raw["id"]])


def do_move(raw):
    step = -1 if raw.get("up") else 1

    def edit(config):
        apps = config["apps"]
        i, app = find(config, raw.get("id"))
        j = i + step
        while 0 <= j < len(apps) and apps[j]["platform"] != app["platform"]:
            j += step
        if 0 <= j < len(apps):
            apps[i], apps[j] = apps[j], apps[i]
    change(edit)


def do_delete(raw):
    change(lambda config: config["apps"].pop(find(config, raw.get("id"))[0]))
    worker.ask([])   # nothing to check, only the files nobody links to any more


def do_site(raw):
    def edit(config):
        config["site"] = clean_site(raw, config["site"])
    change(edit)


def do_check(raw):
    worker.ask([str(raw["id"])] if raw.get("id") else None)


def do_password(raw):
    new = str(raw.get("new") or "")
    if not password_ok(raw.get("old")):
        raise Refused("رمز فعلی درست نیست.", 403)
    if not 10 <= len(new) <= 200:
        raise Refused("رمز جدید باید حداقل ۱۰ حرف باشه.")
    set_password(new)


def save_icon(body):
    kinds = ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"))
    ext = next((e for magic, e in kinds if body.startswith(magic)), None)
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        ext = "webp"
    if not ext:
        raise Refused("عکس باید PNG، JPG یا WebP باشه.")
    name = f"u-{hashlib.sha256(body).hexdigest()[:16]}.{ext}"
    os.makedirs(site.ICONS, exist_ok=True)
    for folder in (site.ICONS, os.path.join(site.WEB, "assets", "icons")):
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, name), "wb") as f:
            f.write(body)
    return {"icon": name}


GETS = {"state": see_state, "job": see_job, "release": see_release}
POSTS = {"app": do_app, "switch": do_switch, "move": do_move, "delete": do_delete,
         "site": do_site, "check": do_check}


# ---------------------------------------------------------------- HTTP

class Handler(http.server.BaseHTTPRequestHandler):
    timeout = 30
    server_version, sys_version = "appsite", ""

    def address_string(self):
        return self.headers.get("X-Real-IP", "?") if getattr(self, "headers", None) else "?"

    def log_message(self, form, *args):
        pass   # the web server already keeps an access log

    def reply(self, code, body, kind="application/json; charset=utf-8", cookie=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        for key, value in (("Content-Type", kind), ("Content-Length", str(len(body))),
                           ("Cache-Control", "no-store"), ("Content-Security-Policy", CSP),
                           ("X-Content-Type-Options", "nosniff"), ("X-Robots-Tag", "noindex, nofollow"),
                           ("Referrer-Policy", "same-origin")):
            self.send_header(key, value)
        if cookie is not None:
            age = LONGEST if cookie else 0
            self.send_header("Set-Cookie", f"appsite={cookie}; Path={BASE}; Max-Age={age}; "
                                           "HttpOnly; Secure; SameSite=Strict")
        self.end_headers()
        self.wfile.write(body)

    def token(self):
        m = re.search(r"(?:^|;\s*)appsite=([A-Za-z0-9_-]{20,80})(?:;|$)", self.headers.get("Cookie") or "")
        return m.group(1) if m else ""

    def handle_one(self, work):
        try:
            if self.headers.get("X-Forwarded-Proto") != "https":
                text = "پنل فقط با HTTPS باز می‌شه تا رمزت لو نره. اول گواهی HTTPS سایت باید فعال باشه: دوباره install.sh رو اجرا کن."
                self.reply(403, f'<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8"><title>پنل</title><p>{text}</p></html>'.encode(),
                           "text/html; charset=utf-8")
                return
            work()
        except Refused as e:
            self.reply(e.code, {"error": str(e)})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception as e:
            site.log(f"panel error on {self.command} {self.path.split('?')[0]}: {e!r}")
            self.reply(500, {"error": "یه مشکلی توی سرور پیش اومد و چیزی ذخیره نشد. گزارشش: journalctl -u appsite-panel"})

    def do_GET(self):
        self.handle_one(self.get)

    def do_POST(self):
        self.handle_one(self.post)

    def get(self):
        url = urllib.parse.urlsplit(self.path)
        name = url.path[len(BASE):] if url.path.startswith(BASE) else None
        if name in STATIC:
            file, kind = STATIC[name]
            with open(os.path.join(HERE, "panel", file), "rb") as f:
                self.reply(200, f.read(), kind)
            return
        action = GETS.get(name[4:]) if name and name.startswith("api/") else None
        if not action:
            raise Refused("این صفحه وجود نداره.", 404)
        session = door.who(self.token())
        if not session:
            raise Refused("اول وارد شو.", 401)
        result = action(dict(urllib.parse.parse_qsl(url.query)))
        if name == "api/state":
            result["csrf"] = session["csrf"]
        self.reply(200, result)

    def body(self):
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        if not 0 <= size <= MAX_BODY:
            for _ in range(min(max(size, 0), 2_000_000) // 65536 + 1):   # read it, or the reply gets lost
                if size <= 0 or not self.rfile.read(min(65536, size)):
                    break
                size -= 65536
            raise Refused("حجمش زیاده.", 413)
        return self.rfile.read(size)

    def post(self):
        name = self.path[len(BASE) + 4:] if self.path.startswith(BASE + "api/") else ""
        body = self.body()
        # A form on another site cannot send this header, with or without the cookie.
        if not self.headers.get("X-Panel"):
            raise Refused("درخواست قبول نشد.", 403)
        if name == "icon":
            raw = {}
        else:
            try:
                raw = json.loads(body or b"{}")
            except ValueError:
                raw = None
            if not isinstance(raw, dict):
                raise Refused("درخواست قبول نشد.")

        if name == "login":
            ip = self.address_string()
            door.attempt(ip)
            if not password_ok(raw.get("password")):
                site.log(f"wrong panel password from {ip}")
                raise Refused("رمز درست نیست.", 403)
            self.reply(200, {}, cookie=door.open(ip))
            return

        token = self.token()
        session = door.who(token)
        if not session:
            raise Refused("اول وارد شو.", 401)
        if not hmac.compare_digest(self.headers.get("X-Panel").encode(), session["csrf"].encode()):
            raise Refused("صفحه قدیمی شده. یه بار تازه‌ش کن.", 403)
        if name == "logout":
            door.close(token)
            self.reply(200, {}, cookie="")
        elif name == "password":
            door.attempt("password")
            do_password(raw)
            self.reply(200, {}, cookie=door.open("password"))
        elif name == "icon":
            self.reply(200, save_icon(body))
        elif name in POSTS:
            self.reply(200, POSTS[name](raw) or {})
        else:
            raise Refused("این صفحه وجود نداره.", 404)


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    request_queue_size = 64


def serve():
    if os.path.exists(SOCKET):
        os.unlink(SOCKET)
    if not os.path.exists(site.CONFIG):
        os.makedirs(site.STATE, exist_ok=True)
        shutil.copyfile(site.DEFAULTS, site.CONFIG)
    server = Server(SOCKET, Handler)
    os.chmod(SOCKET, 0o660)
    worker.start()
    site.log("panel is ready")
    server.serve_forever()


if __name__ == "__main__":
    if "--new-password" in sys.argv:
        fresh = "-".join(secrets.token_hex(3) for _ in range(4))
        set_password(fresh)
        print(fresh)
    elif "--serve" in sys.argv:
        serve()
    else:
        print(__doc__)

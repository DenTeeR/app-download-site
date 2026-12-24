#!/usr/bin/env python3
"""Runs the real panel on a socket file against the fake GitHub:  python3 tests/test_panel.py"""
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_update as gh  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 50


class Conn(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=20)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(20)
        self.sock.connect(self.path)


class Panel(unittest.TestCase):
    def setUp(self):
        gh.Update.setUp(self)
        t = self.tmp.name
        self.sock = t + "/p.sock"
        self.env = dict(os.environ, APPSITE_WEB=self.web, APPSITE_STATE=t + "/state", APPSITE_SOCKET=self.sock,
                        APPSITE_API=gh.BASE + "/api", APPSITE_GITHUB=gh.BASE, APPSITE_RETRY_WAIT="0")
        subprocess.run([sys.executable, "-B", gh.ROOT + "/update.py", "--render"], env=self.env, check=True,
                       capture_output=True)
        self.password = self.new_password()
        self.log = open(t + "/log", "w+")
        self.proc = subprocess.Popen([sys.executable, "-B", gh.ROOT + "/panel.py", "--serve"], env=self.env,
                                     stdout=self.log, stderr=self.log)
        for _ in range(100):   # until it really answers, not only until the file is there
            try:
                probe = Conn(self.sock)
                probe.connect()
                probe.close()
                break
            except OSError:
                time.sleep(0.05)
        self.cookie = self.csrf = ""

    def tearDown(self):
        self.proc.terminate()
        self.proc.wait()
        self.log.close()
        self.tmp.cleanup()

    def new_password(self):
        return subprocess.run([sys.executable, "-B", gh.ROOT + "/panel.py", "--new-password"], env=self.env,
                              check=True, capture_output=True, text=True).stdout.strip()

    def call(self, name, body=None, **headers):
        h = {"X-Forwarded-Proto": "https", "X-Real-IP": "10.0.0.1"}
        if self.cookie:
            h["Cookie"] = "appsite=" + self.cookie
        if body is not None:
            h["X-Panel"] = self.csrf or "login"
        h.update({k.replace("_", "-"): v for k, v in headers.items()})
        c = Conn(self.sock)
        c.request("GET" if body is None else "POST", "/admin/" + name,
                  body if isinstance(body, (bytes, type(None))) else json.dumps(body), h)
        r = c.getresponse()
        raw = r.read()
        self.headers = r.headers
        c.close()
        return r.status, json.loads(raw) if "json" in r.headers["Content-Type"] else raw.decode()

    def login(self):
        code, _ = self.call("api/login", {"password": self.password})
        self.assertEqual(code, 200)
        self.cookie = self.headers["Set-Cookie"].split(";")[0].split("=", 1)[1]
        self.csrf = self.state()["csrf"]

    def state(self):
        return self.call("api/state")[1]

    def app(self, app_id):
        return next(a for a in self.state()["apps"] if a["id"] == app_id)

    def settle(self):
        for _ in range(200):
            if not self.call("api/job")[1]["busy"]:
                return
            time.sleep(0.05)
        self.fail("the check never ended")

    def page(self):
        with open(self.web + "/index.html", encoding="utf-8") as f:
            return f.read()

    def new(self, **kw):
        return dict({"name": "Test", "platform": "windows", "kind": "github",
                     "github": "https://github.com/hiddify/hiddify-app/releases",
                     "file": "Hiddify-Windows-Portable-x64.zip", "mirror": True}, **kw)

    # ---- the door
    def test_closed_without_login(self):
        for name in ("api/state", "api/job", "api/release?repo=a/b"):
            self.assertEqual(self.call(name)[0], 401)
        for name in ("app", "switch", "move", "delete", "site", "check", "password", "icon", "logout"):
            self.assertEqual(self.call("api/" + name, {})[0], 401, name)
        self.assertEqual(self.call("")[0], 200)
        for name in ("../update.py", "panel.py", "%2e%2e/panel.json", "api/", "api/login"):
            self.assertEqual(self.call(name)[0], 404, name)

    def test_only_over_https(self):
        self.assertEqual(self.call("", X_Forwarded_Proto="http")[0], 403)
        self.assertEqual(self.call("api/login", {"password": self.password}, X_Forwarded_Proto="http")[0], 403)

    def test_cookie_and_headers(self):
        self.login()
        self.call("api/login", {"password": self.password})
        for part in ("HttpOnly", "Secure", "SameSite=Strict", "Path=/admin/"):
            self.assertIn(part, self.headers["Set-Cookie"])
        self.assertIn("frame-ancestors 'none'", self.headers["Content-Security-Policy"])
        self.assertEqual(os.stat(self.tmp.name + "/state/panel.json").st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(self.sock).st_mode & 0o777, 0o660)

    def test_guessing_is_stopped(self):
        codes = []
        threads = [threading.Thread(target=lambda: codes.append(gh_call(self, "wrong"))) for _ in range(12)]
        [t.start() for t in threads], [t.join() for t in threads]
        self.assertEqual((codes.count(403), codes.count(429)), (5, 7))
        self.assertEqual(self.call("api/login", {"password": self.password})[0], 429)
        self.assertEqual(self.call("api/login", {"password": self.password}, X_Real_IP="10.0.0.2")[0], 200)

    def test_foreign_page_cannot_act(self):
        self.login()
        good = self.csrf
        for bad in ("x", "", "é"):
            self.csrf = bad
            self.assertEqual(self.call("api/delete", {"id": "v2rayng"}, X_Panel=bad)[0], 403)
        self.csrf = good
        self.assertEqual(len(self.state()["apps"]), 7)

    def test_password_change_ends_other_sessions(self):
        self.login()
        first = self.cookie
        self.assertEqual(self.call("api/password", {"old": "no", "new": "a-long-password"})[0], 403)
        self.assertEqual(self.call("api/password", {"old": self.password, "new": "short"})[0], 400)
        self.assertEqual(self.call("api/password", {"old": self.password, "new": "a-long-password"})[0], 200)
        fresh = self.headers["Set-Cookie"].split(";")[0].split("=", 1)[1]
        self.assertEqual(self.call("api/state")[0], 401)
        self.cookie = fresh
        self.assertEqual(self.call("api/state")[0], 200)
        self.assertNotEqual(first, fresh)
        self.new_password()   # from the server's command line
        self.assertEqual(self.call("api/state")[0], 401)

    def test_logout(self):
        self.login()
        self.assertEqual(self.call("api/logout", {})[0], 200)
        self.assertEqual(self.call("api/state")[0], 401)

    # ---- the list
    def test_check_now(self):
        self.login()
        self.assertEqual(self.call("api/check", {})[0], 200)
        self.settle()
        s = self.app("v2rayng")["status"]
        self.assertEqual((s["version"], s["copy"], s["file"]), ("2.3.15", "2.3.15", "v2rayNG_2.3.15_universal.apk"))
        self.assertGreater(self.state()["used"], 0)

    def test_add_edit_delete(self):
        self.login()
        code, rel = self.call("api/release?repo=https://github.com/2dust/v2rayNG")
        self.assertEqual(code, 200)
        self.assertNotIn(".sig", str(rel["files"]))
        code, r = self.call("api/app", self.new(github="2dust/v2rayNG", platform="android",
                                                file="v2rayNG_2.3.15_universal.apk", guide="یک\n\n دو \n"))
        self.assertEqual((code, r["id"]), (200, "test-android"))
        self.settle()
        self.assertIn("test-android/2.3.15/v2rayNG_2.3.15_universal.apk", str(gh.Update.copies(self)))
        gh.ng("2.4.0")   # fdroid is listed first again and must still lose
        self.call("api/check", {"id": r["id"]})
        self.settle()
        app = self.app(r["id"])
        self.assertEqual((app["status"]["file"], app["guide"]), ("v2rayNG_2.4.0_universal.apk", ["یک", "دو"]))
        # An edit without choosing a file again keeps the chosen one.
        self.assertEqual(self.call("api/app", self.new(id=r["id"], name="نام <b>تازه", file="", platform="android",
                                                       github="2dust/v2rayNG"))[0], 200)
        self.assertIn("نام &lt;b&gt;تازه", self.page())
        self.assertEqual(self.call("api/delete", {"id": r["id"]})[0], 200)
        self.settle()
        self.assertNotIn("تازه", self.page())
        self.assertNotIn("test-android", str(gh.Update.copies(self)))

    def test_changing_the_project_drops_the_old_file(self):
        self.login()
        self.call("api/check", {})
        self.settle()
        gh.DOWN.add("api")
        code, _ = self.call("api/app", self.new(id="hiddify", name="Hiddify", github="2dust/v2rayN",
                                                file="v2rayN-windows-64.zip"))
        self.assertEqual(code, 200)
        self.assertNotIn("Hiddify-Windows-Setup", self.page())
        self.settle()
        self.assertNotIn("hiddify/", str(gh.Update.copies(self)))
        self.assertIn("گیت‌هاب", self.app("hiddify")["status"]["error"])

    def test_switches_and_order(self):
        self.login()
        self.call("api/check", {})
        self.settle()
        self.call("api/switch", {"id": "v2rayng", "field": "mirror", "on": False})
        self.assertNotIn('href="files/v2rayng', self.page())
        self.settle()
        self.assertNotIn("v2rayng/", str(gh.Update.copies(self)))
        for i in ("streisand", "happ-ios"):
            self.call("api/switch", {"id": i, "field": "shown", "on": False})
        self.assertNotIn('data-tab="ios"', self.page())
        # Editing a hidden app does not quietly publish it.
        self.call("api/app", {"id": "streisand", "name": "Streisand", "platform": "ios", "kind": "store",
                              "store": {"label": "اپ استور", "url": "https://apps.apple.com/app/id6450534064"}})
        self.assertTrue(self.app("streisand")["hidden"])
        self.call("api/move", {"id": "v2rayn", "up": True})
        self.call("api/move", {"id": "v2rayn", "up": True})
        self.call("api/move", {"id": "v2rayn", "up": True})
        order = [a["id"] for a in self.state()["apps"] if a["platform"] == "windows"]
        self.assertEqual(order, ["v2rayn", "hiddify", "happ-windows"])
        self.assertEqual(self.state()["apps"][0]["id"], "v2rayng")

    def test_bad_input_changes_nothing(self):
        self.login()
        before = self.state()["apps"]
        for body in (self.new(name=" "), self.new(platform="linux"), self.new(github="https://evil.example/a/b"),
                     self.new(github="../.."), self.new(file=""), self.new(file="../x.exe"), self.new(file="a b"),
                     self.new(icon="../../panel.json"), self.new(icon="nope.png"), self.new(name="x" * 41),
                     self.new(stores=[{"label": "x", "url": "javascript:alert(1)"}]),
                     self.new(stores=[{"label": "x", "url": 'https://a.com/"onclick='}]),
                     self.new(kind="store", store={"label": "x", "url": "http://a.com"}), self.new(id="missing")):
            code, r = self.call("api/app", body)
            self.assertIn(code, (400, 404), body)
            self.assertTrue(r["error"])
        for body in ({"support_url": "javascript:1"}, {"color": "red;}"}, {"theme": '"><script>'}, {"title": "x" * 200}):
            self.assertEqual(self.call("api/site", body)[0], 400)
        for raw in (b"[1]", b"{", b"null", b"\xff"):
            self.assertEqual(self.call("api/site", raw)[0], 400)
        self.assertEqual(self.call("api/icon", b"<svg onload=alert(1)>")[0], 400)
        self.assertEqual(self.call("api/icon", PNG + b"0" * 700_000)[0], 413)
        self.assertEqual(before, self.state()["apps"])

    def test_icon(self):
        self.login()
        code, r = self.call("api/icon", PNG)
        self.assertEqual(code, 200)
        self.call("api/app", self.new(icon=r["icon"]))
        self.assertIn("assets/icons/" + r["icon"], self.page())
        self.assertTrue(os.path.isfile(self.web + "/assets/icons/" + r["icon"]))

    def test_texts_and_look(self):
        self.login()
        self.assertEqual(self.call("api/site", {"title": "تیتر <i>من", "foot_text": "یک\nدو", "color": "#00aa55",
                                                "theme": "dark", "support_url": "https://t.me/x"})[0], 200)
        page = self.page()
        for want in ("تیتر &lt;i&gt;من", "<p>یک</p><p>دو</p>", 'data-theme="dark"', "color.css?", "https://t.me/x"):
            self.assertIn(want, page)
        self.call("api/site", {"title": ""})   # empty means the default, the rest stays
        self.assertIn("آخرین نسخه‌ی برنامه رو از خود سازنده‌ش بگیر", self.page())
        self.assertIn('data-theme="dark"', self.page())

    def test_saving_during_a_long_download(self):
        self.login()
        gate, original = threading.Event(), gh.Fake.do_GET

        def slow(handler):
            if handler.path.endswith("universal.apk"):
                gate.wait(10)
            original(handler)
        gh.Fake.do_GET = slow
        try:
            self.call("api/check", {})
            time.sleep(0.6)
            self.assertEqual(self.call("api/job")[1]["app"], "v2rayng")
            start = time.time()
            self.call("api/site", {"title": "وسط دانلود"})
            self.call("api/delete", {"id": "happ-ios"})
            self.assertLess(time.time() - start, 2)
            self.assertIn("وسط دانلود", self.page())
        finally:
            gate.set()
            gh.Fake.do_GET = original
        self.settle()
        self.assertIn("وسط دانلود", self.page())
        self.assertNotIn("happ-ios", [a["id"] for a in self.state()["apps"]])
        self.assertEqual(self.app("v2rayng")["status"]["copy"], "2.3.15")

    def test_missing_file_is_reported(self):
        self.login()
        gh.release("2dust/v2rayN", "8.0", ["v2rayN-win-x64.zip"])
        self.call("api/check", {"id": "v2rayn"})
        self.settle()
        self.assertTrue(self.app("v2rayn")["status"]["missing"])
        self.assertIn("/2dust/v2rayN/releases/latest", self.page())


def gh_call(test, password):
    c = Conn(test.sock)
    c.request("POST", "/admin/api/login", json.dumps({"password": password}),
              {"X-Forwarded-Proto": "https", "X-Real-IP": "10.0.0.1", "X-Panel": "login"})
    status = c.getresponse().status
    c.close()
    return status


if __name__ == "__main__":
    unittest.main(defaultTest="Panel")

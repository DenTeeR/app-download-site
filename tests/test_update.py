#!/usr/bin/env python3
"""Runs update.py against a fake GitHub on this machine:  python3 tests/test_update.py"""
import copy
import hashlib
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REL, BODY, DOWN = {}, {}, set()


class Fake(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/api/"):
            repo = self.path[len("/api/repos/"):-len("/releases/latest")]
            data = json.dumps(REL[repo]).encode() if repo in REL and "api" not in DOWN else None
        else:
            data = BODY.get(self.path)
        self.send_response(200 if data is not None else 503)
        self.end_headers()
        self.wfile.write(data or b"")

    def log_message(self, *a):
        pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
BASE = f"http://127.0.0.1:{server.server_port}"
threading.Thread(target=server.serve_forever, daemon=True).start()


def release(repo, tag, names, when="2026-11-01T09:00:00Z"):
    assets = []
    for n in names:
        path = f"/{repo}/releases/download/{tag}/{n}"
        BODY[path] = (n + tag).encode() * 1000
        assets.append({"name": n, "size": len(BODY[path]), "browser_download_url": BASE + path,
                       "digest": "sha256:" + hashlib.sha256(BODY[path]).hexdigest()})
    REL[repo] = {"tag_name": tag, "published_at": when, "assets": assets}


NG = ["v2rayNG_{v}-fdroid_universal.apk", "v2rayNG_{v}_arm64-v8a.apk", "v2rayNG_{v}_armeabi-v7a.apk",
      "v2rayNG_{v}_universal.apk", "v2rayNG_{v}_universal.apk.sig"]


def ng(v):
    release("2dust/v2rayNG", v, [n.format(v=v) for n in NG])


class Update(unittest.TestCase):
    def setUp(self):
        REL.clear(), BODY.clear(), DOWN.clear()
        ng("2.3.15")
        release("2dust/v2rayN", "7.25.6", ["v2rayN-windows-64-desktop.zip", "v2rayN-windows-64.zip",
                                           "v2rayN-windows-arm64.zip"])
        release("hiddify/hiddify-app", "v5.9.15", ["Hiddify-Windows-Portable-x64.zip",
                                                   "Hiddify-Windows-Setup-x64.exe"])
        release("Happ-proxy/happ-desktop", "4.2.1", ["setup-Happ.arm64.exe", "setup-Happ.x64.exe"])
        release("Happ-proxy/happ-android", "4.3.0", ["Happ_beta.apk", "Happ.apk"])
        self.tmp = tempfile.TemporaryDirectory()
        self.web = os.path.join(self.tmp.name, "web")

    def tearDown(self):
        self.tmp.cleanup()

    def run_it(self, *args):
        env = dict(os.environ, APPSITE_WEB=self.web, APPSITE_STATE=self.tmp.name + "/state",
                   APPSITE_API=BASE + "/api", APPSITE_GITHUB=BASE, APPSITE_RETRY_WAIT="0")
        p = subprocess.run([sys.executable, "-B", ROOT + "/update.py", *args], env=env,
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.out = p.stdout
        with open(self.web + "/index.html", encoding="utf-8") as f:
            self.page = f.read()

    def copies(self):
        return sorted(os.path.relpath(os.path.join(d, f), self.web + "/files")
                      for d, _, fs in os.walk(self.web + "/files") for f in fs)

    def test_picks_the_right_files(self):
        self.run_it()
        self.assertEqual(self.copies(), ["hiddify/5.9.15/Hiddify-Windows-Setup-x64.exe",
                                         "v2rayn/7.25.6/v2rayN-windows-64.zip",
                                         "v2rayng/2.3.15/v2rayNG_2.3.15_universal.apk"])
        for want in ("4.3.0/Happ.apk", "4.2.1/setup-Happ.x64.exe", "v2rayNG_2.3.15_arm64-v8a.apk",
                     "id6450534064", "id6504287215", "۱۰ آبان ۱۴۰۵"):
            self.assertIn(want, self.page)
        for never in ("fdroid", "Happ_beta", "desktop.zip", "{{"):
            self.assertNotIn(never, self.page)
        self.assertEqual(self.page.count("هر دو فایل یکی‌ان"), 3)

    def test_new_version_replaces_the_old_copy(self):
        self.run_it()
        ng("2.4.0")
        self.run_it()
        self.assertIn("v2rayng/2.4.0/v2rayNG_2.4.0_universal.apk", self.copies())
        self.assertNotIn("2.3.15", self.page + str(self.copies()))

    def test_altered_download_is_never_served(self):
        path = "/2dust/v2rayNG/releases/download/2.3.15/v2rayNG_2.3.15_universal.apk"
        BODY[path] = b"X" + BODY[path][1:]
        self.run_it()
        self.assertNotIn("v2rayng", str(self.copies()))
        self.assertNotIn('href="files/v2rayng', self.page)
        self.assertIn(BASE + path, self.page)
        self.assertIn("SHA-256 does not match GitHub", self.out)

    def test_cut_download_keeps_the_previous_copy(self):
        self.run_it()
        ng("2.4.0")
        path = "/2dust/v2rayNG/releases/download/2.4.0/v2rayNG_2.4.0_universal.apk"
        BODY[path] = BODY[path][:500]
        self.run_it()
        self.assertIn("v2rayng/2.3.15/v2rayNG_2.3.15_universal.apk", self.copies())
        self.assertNotIn(".part", str(self.copies()))
        self.assertIn('<small>(نسخه‌ی <bdi dir="ltr">2.3.15</bdi>)', self.page)
        self.assertEqual(self.page.count("هر دو فایل یکی‌ان"), 2)

    def test_file_changed_on_the_server(self):
        self.run_it()
        f = self.web + "/files/v2rayng/2.3.15/v2rayNG_2.3.15_universal.apk"
        with open(f, "ab") as h:
            h.write(b"malware")
        DOWN.add("api")
        BODY.clear()
        self.run_it()
        self.assertFalse(os.path.exists(f))
        self.assertNotIn('href="files/v2rayng', self.page)

    def test_publisher_replaces_the_file_of_the_same_version(self):
        self.run_it()
        a = REL["2dust/v2rayNG"]["assets"][3]
        a["digest"] = "sha256:" + "0" * 64
        self.run_it()
        self.assertNotIn('href="files/v2rayng', self.page)

    def test_github_down_keeps_everything(self):
        self.run_it()
        before, files = self.page, self.copies()
        DOWN.add("api")
        self.run_it()
        self.assertEqual(files, self.copies())
        self.assertEqual(before.split("<footer>")[0], self.page.split("<footer>")[0])

    def test_first_run_with_github_down(self):
        DOWN.add("api")
        self.run_it()
        self.assertIn("/2dust/v2rayNG/releases/latest", self.page)
        self.assertIn("صفحه‌ی دانلود رسمی", self.page)

    def test_no_digest_means_no_copy(self):
        for a in REL["2dust/v2rayN"]["assets"]:
            a["digest"] = None
        self.run_it()
        self.assertNotIn("v2rayn/", str(self.copies()))
        self.assertIn("7.25.6/v2rayN-windows-64.zip", self.page)

    def test_strange_answers_are_ignored(self):
        good = copy.deepcopy(REL["hiddify/hiddify-app"])
        for name, url in (("Hiddify-Windows-Setup-x64.exe", "https://evil.example/x.exe"),
                          ("../../Hiddify-Windows-Setup-x64.exe", None)):
            REL["hiddify/hiddify-app"] = copy.deepcopy(good)
            a = REL["hiddify/hiddify-app"]["assets"][1]
            a["name"], a["browser_download_url"] = name, url or a["browser_download_url"]
            self.run_it()
            self.assertNotIn("evil", self.page)
            self.assertNotIn("hiddify/", str(self.copies()))
        REL["hiddify/hiddify-app"] = dict(good, tag_name='"><script>alert(1)</script>/../..')
        self.run_it()
        self.assertNotIn("<script>alert", self.page)

    def test_render_only(self):
        self.run_it()
        DOWN.add("api")
        files = self.copies()
        self.run_it("--render")
        self.assertEqual(files, self.copies())
        self.assertEqual(self.page.count("هر دو فایل یکی‌ان"), 3)


class Dates(unittest.TestCase):
    def test_jalali(self):
        import datetime as dt
        sys.path.insert(0, ROOT)
        sys.dont_write_bytecode = True
        import update
        for g, j in (((2026, 3, 21), (1405, 1, 1)), ((2025, 3, 20), (1403, 12, 30)),
                     ((2025, 3, 21), (1404, 1, 1)), ((2026, 12, 24), (1405, 10, 3)),
                     ((2024, 3, 20), (1403, 1, 1)), ((2026, 11, 1), (1405, 8, 10))):
            self.assertEqual(update.jalali(dt.date(*g)), j)


if __name__ == "__main__":
    unittest.main()

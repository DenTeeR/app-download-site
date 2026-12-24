#!/usr/bin/env bash
# Installs the download site from GitHub, or updates it.
#   curl -fsSL https://raw.githubusercontent.com/DenTeeR/app-download-site/main/get.sh | sudo bash -s app.example.com
set -euo pipefail

URL=https://github.com/DenTeeR/app-download-site.git
BRANCH=main
SRC=/opt/appsite-src

say()  { printf '\n\033[1;35m%s\033[0m\n' "$*"; }
fail() { printf '\n\033[1;31m%s\033[0m\n' "$*" >&2; exit 1; }

# The installer may ask for the domain. When this file came in through a pipe, the pipe is not
# the keyboard, so the question goes to the terminal itself.
setup() {
  if [ ! -t 0 ] && { : < /dev/tty; } 2>/dev/null; then bash "$SRC/install.sh" "$@" < /dev/tty
  else bash "$SRC/install.sh" "$@"; fi
}

main() {
  [ "$(id -u)" = 0 ] || fail "باید با sudo اجرا بشه."
  command -v apt-get >/dev/null || fail "این اسکریپت فقط برای Ubuntu و Debian نوشته شده."
  if ! command -v git >/dev/null; then
    say "نصب پیش‌نیازها"
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -q
    apt-get install -yq git ca-certificates < /dev/null
  fi
  export GIT_TERMINAL_PROMPT=0

  local old="" new
  say "گرفتن آخرین نسخه از گیت‌هاب"
  if [ -d "$SRC/.git" ]; then
    old=$(git -C "$SRC" rev-parse HEAD)
    git -C "$SRC" remote set-url origin "$URL"
    git -C "$SRC" fetch -q --depth 1 origin "$BRANCH" || fail "به گیت‌هاب وصل نشدیم. چیزی عوض نشد؛ کمی بعد دوباره بزن."
    new=$(git -C "$SRC" rev-parse FETCH_HEAD)
    git -C "$SRC" reset -q --hard "$new"
  else
    rm -rf "$SRC.new"
    git clone -q --depth 1 --branch "$BRANCH" "$URL" "$SRC.new" || fail "به گیت‌هاب وصل نشدیم. اینترنت سرور رو چک کن و دوباره بزن."
    rm -rf "$SRC"
    mv "$SRC.new" "$SRC"
    new=$(git -C "$SRC" rev-parse HEAD)
  fi

  if setup "$@"; then
    if [ "$old" = "$new" ]; then printf '\nنسخه‌ی تازه‌ای نبود؛ همون آخرین نسخه دوباره نصب شد.\n'; fi
    return
  fi
  if [ -z "$old" ] || [ "$old" = "$new" ]; then fail "نصب کامل نشد. پیام بالا رو برای رفع مشکل بفرست."; fi
  say "نسخه‌ی جدید نصب نشد؛ برمی‌گردیم به نسخه‌ی قبلی"
  git -C "$SRC" reset -q --hard "$old"
  setup "$@" || true
  fail "سایت روی نسخه‌ی قبلی موند. پیام‌های بالا رو برای رفع مشکل بفرست."
}

# All of the file is read before anything runs: an update replaces this very file.
main "$@"; exit

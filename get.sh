#!/usr/bin/env bash
# Installs the download site from its private GitHub repository, or updates it.
#   sudo bash get.sh [domain]
# The server makes its own key; GitHub is told to let that key read this one repository.
set -euo pipefail

REPO=DenTeeR/app-download-site
BRANCH=main
SRC=/opt/appsite-src
KEYS=/etc/appsite
KEY=$KEYS/deploy_key
HOSTS=$KEYS/known_hosts

say()  { printf '\n\033[1;35m%s\033[0m\n' "$*"; }
fail() { printf '\n\033[1;31m%s\033[0m\n' "$*" >&2; exit 1; }

# GitHub's own server keys, read over HTTPS, so the first SSH connection is not a blind one.
learn_github() {
  local meta
  if meta=$(curl -fsS -m 25 --retry 2 https://api.github.com/meta) && python3 -c '
import json, sys
keys = json.load(sys.stdin)["ssh_keys"]
assert keys
for key in keys:
    print("github.com,[ssh.github.com]:443", key)' <<<"$meta" > "$HOSTS.new"; then
    mv "$HOSTS.new" "$HOSTS"
  else
    rm -f "$HOSTS.new"
    [ -s "$HOSTS" ] || fail "به گیت‌هاب وصل نشدیم. اینترنت سرور رو چک کن و دوباره اجرا کن."
  fi
}

# Sets URL. 0: the key may read the repository, 1: not yet, 2: GitHub cannot be reached.
URL=""
can_read() {
  local out
  for URL in "ssh://git@github.com/$REPO.git" "ssh://git@ssh.github.com:443/$REPO.git"; do
    if out=$(timeout 40 git ls-remote "$URL" "refs/heads/$BRANCH" 2>&1); then return 0; fi
    case $out in *"Permission denied"*|*"Repository not found"*) return 1 ;; esac
  done
  printf '%s\n' "$out" >&2
  return 2
}

main() {
  [ "$(id -u)" = 0 ] || fail "با sudo اجراش کن:  sudo bash get.sh"
  command -v apt-get >/dev/null || fail "این اسکریپت فقط برای Ubuntu و Debian نوشته شده."

  local need=() tool
  for tool in git:git ssh-keygen:openssh-client curl:curl python3:python3; do
    command -v "${tool%%:*}" >/dev/null || need+=("${tool##*:}")
  done
  if [ ${#need[@]} -gt 0 ]; then
    say "نصب پیش‌نیازها"
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -q
    apt-get install -yq ca-certificates "${need[@]}"
  fi

  install -d -m 700 "$KEYS"
  [ -f "$KEY" ] || ssh-keygen -q -t ed25519 -N "" -C "appsite@$(hostname)" -f "$KEY"
  learn_github
  export GIT_SSH_COMMAND="ssh -i $KEY -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=12 -o StrictHostKeyChecking=yes -o UserKnownHostsFile=$HOSTS"

  local state shown=""
  while :; do
    state=0; can_read || state=$?
    [ "$state" != 0 ] || break
    [ "$state" = 1 ] || fail "گیت‌هاب با SSH جواب نداد (نه پورت ۲۲ و نه ۴۴۳). فایروال سرور رو چک کن و دوباره اجرا کن."
    if [ -z "$shown" ]; then
      say "یه بار باید به این سرور اجازه‌ی خوندن ریپو رو بدی"
      printf '1) این صفحه رو باز کن:\n   https://github.com/%s/settings/keys/new\n' "$REPO"
      printf '2) توی Title بنویس server و این خط رو کامل توی Key بذار:\n\n%s\n\n' "$(cat "$KEY.pub")"
      printf '3) تیک Allow write access رو نزن و Add key رو بزن.\n'
      shown=1
    else
      printf '\nگیت‌هاب هنوز این کلید رو قبول نمی‌کنه. ببین کامل کپی شده و Add key رو زدی.\n'
    fi
    # The keyboard, also when the script itself came in through a pipe.
    printf '\nبعدش Enter رو بزن (برای بیرون اومدن Ctrl+C): '
    { read -r _ < /dev/tty; } 2>/dev/null \
      || fail "کلید رو اضافه کن و همین اسکریپت رو دوباره اجرا کن."
  done

  local old="" new
  if [ -d "$SRC/.git" ]; then
    old=$(git -C "$SRC" rev-parse HEAD)
    git -C "$SRC" remote set-url origin "$URL"
    say "گرفتن آخرین نسخه"
    git -C "$SRC" fetch -q --depth 1 origin "$BRANCH"
    new=$(git -C "$SRC" rev-parse FETCH_HEAD)
    git -C "$SRC" reset -q --hard "$new"
  else
    say "گرفتن فایل‌ها از گیت‌هاب"
    rm -rf "$SRC.new"
    git clone -q --depth 1 --branch "$BRANCH" "$URL" "$SRC.new"
    chmod 700 "$SRC.new"
    rm -rf "$SRC"
    mv "$SRC.new" "$SRC"
    new=$(git -C "$SRC" rev-parse HEAD)
  fi

  if bash "$SRC/install.sh" "$@"; then
    [ -z "$old" ] || [ "$old" != "$new" ] || printf '\nنسخه‌ی تازه‌ای نبود؛ همون آخرین نسخه دوباره نصب شد.\n'
    return
  fi
  if [ -z "$old" ] || [ "$old" = "$new" ]; then fail "نصب کامل نشد. پیام بالا رو برای رفع مشکل بفرست."; fi
  say "نسخه‌ی جدید نصب نشد؛ برمی‌گردیم به نسخه‌ی قبلی"
  git -C "$SRC" reset -q --hard "$old"
  bash "$SRC/install.sh" "$@" || true
  fail "سایت روی نسخه‌ی قبلی موند. پیام‌های بالا رو برای رفع مشکل بفرست."
}

# All of the file is read before anything runs: an update replaces this very file.
main "$@"; exit

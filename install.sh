#!/usr/bin/env bash
# Installs or updates the download site on Ubuntu/Debian.
#   sudo bash install.sh              asks for the domain
#   sudo bash install.sh example.com  does not ask
# Running it again updates the site and keeps your apps, texts, password and certificate.
set -euo pipefail

SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
APP=/opt/appsite
WEB=/var/www/appsite
STATE=/var/lib/appsite

say()  { printf '\n\033[1;35m%s\033[0m\n' "$*"; }
fail() { printf '\n\033[1;31m%s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || fail "با sudo اجراش کن:  sudo bash install.sh"
command -v apt-get >/dev/null || fail "این نصب‌کننده فقط برای Ubuntu و Debian نوشته شده."

DOMAIN=${1:-}
if [ -z "$DOMAIN" ] && [ -f "$APP/domain" ]; then DOMAIN=$(cat "$APP/domain"); fi
if [ -z "$DOMAIN" ]; then read -rp "دامنه‌ی سایت (مثلا app.example.com): " DOMAIN; fi
DOMAIN=${DOMAIN,,}
[[ $DOMAIN =~ ^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$ ]] || fail "این دامنه درست نیست: $DOMAIN"

# Whatever already answers on port 80 keeps doing so; this site only adds its own domain to it.
port80=$(ss -ltnpH 'sport = :80' 2>/dev/null || true)
case $port80 in
  *apache2*) SERVER=apache ;;
  *nginx*)   SERVER=nginx ;;
  "")        if command -v apache2 >/dev/null && ! command -v nginx >/dev/null
             then SERVER=apache; else SERVER=nginx; fi ;;
  *)         fail "پورت ۸۰ دست یه برنامه‌ی دیگه‌ست و Nginx یا Apache نیست:
$port80" ;;
esac

if [ "$SERVER" = nginx ]; then
  CONF=/etc/nginx/sites-available/appsite.conf
  [ -d /etc/nginx/sites-available ] || [ ! -d /etc/nginx/conf.d ] || CONF=/etc/nginx/conf.d/appsite.conf
  PANEL=/etc/nginx/appsite-panel.inc
  others=$(grep -rlsE "server_name[^;]*[[:space:]]${DOMAIN//./\\.}[[:space:];]" /etc/nginx/sites-enabled /etc/nginx/conf.d || true)
else
  CONF=/etc/apache2/sites-available/appsite.conf
  PANEL=/etc/apache2/appsite-panel.inc
  others=$(grep -rlsiE "Server(Name|Alias)[[:space:]].*${DOMAIN//./\\.}([[:space:]]|$)" /etc/apache2/sites-enabled || true)
fi
others=$(printf '%s\n' "$others" | grep -v '/appsite' || true)
[ -z "$others" ] || fail "این دامنه همین الان روی این سرور برای یه سایت دیگه استفاده می‌شه:
$others
یه زیردامنه‌ی جدا بساز و دوباره اجرا کن."

say "نصب پیش‌نیازها ($SERVER)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
if [ "$SERVER" = nginx ]; then
  apt-get install -yq python3 ca-certificates nginx certbot python3-certbot-nginx
else
  apt-get install -yq python3 ca-certificates apache2 certbot python3-certbot-apache
fi

say "کپی فایل‌ها"
id appsite >/dev/null 2>&1 || useradd --system --home-dir "$STATE" --shell /usr/sbin/nologin appsite
install -d -m 755 "$APP" "$WEB"
install -d -m 750 -o appsite -g appsite "$STATE"
# The first version kept the list next to the program; now it lives with the rest of the data.
if [ -f "$APP/apps.json" ] && [ ! -f "$STATE/apps.json" ]; then mv "$APP/apps.json" "$STATE/apps.json"; fi
if [ "$SRC" != "$APP" ]; then
  rm -rf "$APP/assets" "$APP/panel" "$APP/apps.json.new"
  cp -r "$SRC/assets" "$SRC/panel" "$SRC/template.html" "$SRC/update.py" "$SRC/panel.py" \
        "$SRC/apps.default.json" "$SRC/install.sh" "$APP/"
fi
chown -R appsite:appsite "$STATE"
chown -R root:root "$APP"
chmod -R u=rwX,go=rX "$APP"
chown -R appsite:appsite "$WEB"
echo "$DOMAIN" > "$APP/domain"

cat > /etc/systemd/system/appsite.service <<UNIT
[Unit]
Description=Download site: check for new releases
Wants=network-online.target
After=network-online.target

[Service]
Type=oneshot
User=appsite
Environment=APPSITE_WEB=$WEB APPSITE_STATE=$STATE
ExecStart=/usr/bin/python3 $APP/update.py
TimeoutStartSec=2h
Nice=10
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=$WEB $STATE
UNIT
# The panel answers on a socket file that only the web server's group can open.
if [ "$SERVER" = nginx ]; then
  WEBUSER=$(nginx -T 2>/dev/null | awk '$1 == "user" { sub(/;$/, "", $2); print $2; exit }')
else
  WEBUSER=$(set +u; . /etc/apache2/envvars; echo "$APACHE_RUN_USER")
fi
WEBGROUP=$(id -gn "${WEBUSER:-www-data}")
cat > /etc/systemd/system/appsite-panel.service <<UNIT
[Unit]
Description=Download site: admin panel
After=network.target

[Service]
User=appsite
Group=$WEBGROUP
Environment=APPSITE_WEB=$WEB APPSITE_STATE=$STATE PYTHONDONTWRITEBYTECODE=1
ExecStart=/usr/bin/python3 $APP/panel.py --serve
Restart=on-failure
RestartSec=3
RuntimeDirectory=appsite
RuntimeDirectoryMode=0750
UMask=0022
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=$WEB $STATE

[Install]
WantedBy=multi-user.target
UNIT
cat > /usr/local/bin/appsite.new <<CMD
#!/bin/sh
# Shortcuts for the download site.
as() { runuser -u appsite -- env APPSITE_WEB=$WEB APPSITE_STATE=$STATE PYTHONDONTWRITEBYTECODE=1 python3 "\$@"; }
[ "\$(id -u)" = 0 ] || { echo "sudo appsite \$*"; exit 1; }
case "\$1" in
  password) echo "رمز جدید پنل:"; as $APP/panel.py --new-password ;;
  check)    systemctl start appsite ;;
  update)   [ -f /opt/appsite-src/get.sh ] || { echo "این نصب از ریپو نبوده. یه بار get.sh رو اجرا کن."; exit 1; }
            exec bash /opt/appsite-src/get.sh ;;
  log)      journalctl -u appsite -u appsite-panel -n 60 --no-pager ;;
  *)        echo "appsite password | check | update | log" ;;
esac
CMD
chmod 755 /usr/local/bin/appsite.new
mv /usr/local/bin/appsite.new /usr/local/bin/appsite   # "appsite update" may be what is running now

cat > /etc/systemd/system/appsite.timer <<'UNIT'
[Unit]
Description=Download site: check for new releases every 3 hours

[Timer]
OnBootSec=5min
OnUnitActiveSec=3h
RandomizedDelaySec=10min

[Install]
WantedBy=timers.target
UNIT

CSP="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
if [ "$SERVER" = nginx ]; then
  cat > "$PANEL" <<'INC'
location = /admin { return 301 /admin/; }
location /admin/ {
    proxy_pass http://unix:/run/appsite/panel.sock;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 60s;
    client_max_body_size 1m;
    # One header here keeps the public page's stricter ones out; the panel sends its own.
    add_header X-Frame-Options DENY always;
}
INC
else
  cat > "$PANEL" <<'INC'
RedirectMatch 301 ^/admin$ /admin/
<Location /admin/>
    ProxyPass unix:/run/appsite/panel.sock|http://localhost/admin/
    RequestHeader set X-Real-IP "expr=%{REMOTE_ADDR}"
    RequestHeader set X-Forwarded-Proto "expr=%{REQUEST_SCHEME}"
    Header always unset Content-Security-Policy
    Header always unset Referrer-Policy
    Header always unset X-Content-Type-Options
</Location>
INC
fi

# Certbot adds the HTTPS part to this file, so an existing one for the same domain is kept.
if [ -f "$CONF" ] && grep -qE "(server_name|ServerName) $DOMAIN;?$" "$CONF"; then
  echo "تنظیم وب‌سرور از قبل هست و همون موند."
elif [ "$SERVER" = nginx ]; then
  V6=""
  if [ -s /proc/net/if_inet6 ]; then V6="listen [::]:80;"; fi   # Nginx refuses to start without IPv6
  cat > "$CONF" <<SITE
server {
    listen 80;
    $V6
    server_name $DOMAIN;
    root $WEB;
    include $PANEL;
    index index.html;

    add_header Content-Security-Policy "$CSP" always;
    add_header X-Content-Type-Options nosniff always;
    add_header Referrer-Policy no-referrer always;
    gzip on;
    gzip_types text/css application/javascript image/svg+xml;

    location / { try_files \$uri \$uri/ =404; }
    location /files/ {
        types {
            application/vnd.android.package-archive apk;
            application/zip zip;
            application/octet-stream exe;
        }
        default_type application/octet-stream;
        try_files \$uri =404;
    }
}
SITE
else
  cat > "$CONF" <<SITE
<VirtualHost *:80>
    ServerName $DOMAIN
    DocumentRoot $WEB
    Include $PANEL
    <Directory $WEB>
        Options -Indexes
        AllowOverride None
        Require all granted
    </Directory>
    AddType application/vnd.android.package-archive .apk
    AddType application/octet-stream .exe
    Header always set Content-Security-Policy "$CSP"
    Header always set X-Content-Type-Options nosniff
    Header always set Referrer-Policy no-referrer
</VirtualHost>
SITE
fi

# A site installed before the panel existed gets the one missing line, also in Certbot's copy.
for f in "$CONF" "${CONF%.conf}-le-ssl.conf"; do
  if [ -f "$f" ] && ! grep -q "$PANEL" "$f"; then
    cp -p "$f" "$f.before-panel"
    if [ "$SERVER" = nginx ]; then sed -i "s|^\\( *\\)root $WEB;.*|&\\n\\1include $PANEL;|" "$f"
    else sed -i "s|^\\( *\\)DocumentRoot $WEB *$|&\\n\\1Include $PANEL|" "$f"; fi
  fi
done

say "ساختن صفحه"
runuser -u appsite -- env APPSITE_WEB="$WEB" APPSITE_STATE="$STATE" python3 "$APP/update.py" --render

if [ "$SERVER" = nginx ]; then
  case $CONF in */sites-available/*) ln -sf "$CONF" /etc/nginx/sites-enabled/appsite.conf ;; esac
  nginx -t || { rm -f /etc/nginx/sites-enabled/appsite.conf; [[ $CONF != */conf.d/* ]] || mv "$CONF" "$CONF.off"; fail "تنظیم Nginx قبول نشد. سایت‌های دیگه‌ت دست نخوردن."; }
  systemctl enable --now nginx
  systemctl reload nginx
else
  a2enmod -q headers proxy proxy_http
  a2ensite -q appsite
  apache2ctl configtest || { a2dissite -q appsite; fail "تنظیم Apache قبول نشد. سایت‌های دیگه‌ت دست نخوردن."; }
  systemctl enable --now apache2
  systemctl restart apache2
fi

say "روشن کردن پنل"
systemctl daemon-reload
systemctl enable appsite-panel.service
systemctl restart appsite-panel.service
PASSWORD=""
if [ ! -f "$STATE/panel.json" ]; then PASSWORD=$(appsite password | tail -n 1); fi

say "گرفتن آخرین نسخه‌ها از گیت‌هاب (بسته به سرعت سرور چند دقیقه طول می‌کشه)"
systemctl enable --now appsite.timer
systemctl start appsite.service || echo "بررسی گیت‌هاب کامل نشد. دلیلش:  journalctl -u appsite -n 30"

say "گرفتن گواهی HTTPS"
URL=http://$DOMAIN
if certbot "--$SERVER" -d "$DOMAIN" --non-interactive --agree-tos \
     --register-unsafely-without-email --redirect --keep-until-expiring; then
  URL=https://$DOMAIN
else
  echo "گواهی گرفته نشد. معمولا یعنی دامنه هنوز به آی‌پی این سرور وصل نیست. وصلش کن و دوباره همین نصب‌کننده رو اجرا کن."
fi

say "تموم شد:  $URL"
if [ "${URL%%:*}" = https ]; then echo "پنل مدیریت:  $URL/admin/"
else echo "پنل مدیریت بعد از فعال شدن HTTPS باز می‌شه:  https://$DOMAIN/admin/"; fi
if [ -n "$PASSWORD" ]; then
  printf 'رمز پنل:  \033[1m%s\033[0m\n' "$PASSWORD"
  echo "این رمز دیگه نشون داده نمی‌شه. بعد از ورود، از بخش «حساب» عوضش کن."
fi
cat <<INFO

رمز جدید اگه گمش کردی:   sudo appsite password
گزارش آخرین کارها:        sudo appsite log
آپدیت سایت از گیت‌هاب:     sudo appsite update
INFO

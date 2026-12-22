#!/usr/bin/env bash
# Применяет на VPS файлы, заранее загруженные в /tmp/pixie_upload/:
#   license_server.py  -> рабочая папка systemd-сервиса pixie-license
#   *.html, js/*, assets/* -> /opt/pixie/site
# Перед заменой делает бэкап в /opt/pixie/backups/<время>/ (вне веб-корня).
# Если сервис после рестарта не поднялся — автоматически откатывает сервер.
# Секретов не содержит. Запуск: bash /tmp/pixie_upload/remote_apply.sh
set -euo pipefail

UNIT=pixie-license
UP=/tmp/pixie_upload
SITE=/opt/pixie/site
TS=$(date +%Y%m%d-%H%M%S)
BK=/opt/pixie/backups/$TS
mkdir -p "$BK"

# --- сервер лицензий ---
if [ -f "$UP/license_server.py" ]; then
  WD=$(systemctl show -p WorkingDirectory --value "$UNIT")
  [ -n "$WD" ] && [ -f "$WD/license_server.py" ] || { echo "!! Не найден license_server.py сервиса $UNIT (WorkingDirectory='$WD')"; exit 1; }

  BIN=$(systemctl show -p ExecStart --value "$UNIT" | sed -n 's/.*path=\([^ ;]*\).*/\1/p')
  PY="$(dirname "$BIN")/python"; [ -x "$PY" ] || PY=python3
  echo "== Проверка синтаксиса ($PY)"
  "$PY" -m py_compile "$UP/license_server.py"

  cp -p "$WD/license_server.py" "$BK/license_server.py"
  # Консистентный бэкап БД лицензий (sqlite backup API — безопасно при работающем сервисе):
  # новая версия сервера может мигрировать схему при старте.
  DB=$(sed -n 's/^PIXIE_LICENSE_DB=//p' /opt/pixie/.env 2>/dev/null | tail -1); DB=${DB:-$WD/licenses.db}
  if [ -f "$DB" ]; then
    "$PY" -c 'import sqlite3,sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()' "$DB" "$BK/licenses.db"
    chmod 600 "$BK/licenses.db"
    echo "== БД сохранена: $BK/licenses.db"
  fi
  cp "$UP/license_server.py" "$WD/license_server.py"   # cp поверх сохраняет владельца/права
  systemctl restart "$UNIT"; sleep 3
  if ! systemctl is-active --quiet "$UNIT"; then
    echo "!! Сервис не поднялся — откат"
    journalctl -u "$UNIT" -n 30 --no-pager || true
    cp "$BK/license_server.py" "$WD/license_server.py"
    systemctl restart "$UNIT"
    exit 1
  fi
  echo "== $UNIT active, сервер обновлён ($WD)"
fi

# --- сайт ---
shopt -s nullglob
for f in "$UP"/*.html "$UP"/js/*.js "$UP"/assets/*; do
  [ -f "$f" ] || continue
  rel=${f#"$UP"/}
  [ -f "$SITE/$rel" ] && { mkdir -p "$BK/site/$(dirname "$rel")"; cp -p "$SITE/$rel" "$BK/site/$rel"; }
  mkdir -p "$SITE/$(dirname "$rel")"
  cp "$f" "$SITE/$rel"
  echo "== сайт: $rel"
done

rm -rf "$UP"
echo "== Готово. Бэкап: $BK"

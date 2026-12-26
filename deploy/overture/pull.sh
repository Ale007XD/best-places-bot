#!/usr/bin/env bash
# Скачивание предсобранной базы Overture Places (overture-latest) на VPS без DuckDB.
# Собирается ежемесячно workflow .github/workflows/overture-sync.yml (19-го в 04:00 UTC).
# Cron на хосте (на час позже сборки):
#   0 5 19 * * cd /opt/best-places-bot && ./deploy/overture/pull.sh >> /var/log/overture_pull.log 2>&1
#
# Переменные окружения:
#   OVERTURE_REPO        репозиторий GitHub (по умолчанию: Ale007XD/best-places-bot)
#   OVERTURE_TAG         тег rolling-релиза (по умолчанию: overture-latest)
#   OVERTURE_DATA_DIR    каталог назначения (по умолчанию: <repo>/bot/data)
#   OVERTURE_MIN_ROWS    минимальное число строк в places (по умолчанию: 1000)
#   OVERTURE_URL         прямой URL архива overture_places.db.gz (переопределяет REPO/TAG)
#   OVERTURE_REPORT_URL  прямой URL overture_report.json (переопределяет REPO/TAG)
#   GITHUB_TOKEN         опционально, для приватных репозиториев / повышения лимитов
#
# Флаги:
#   --no-report          не скачивать overture_report.json

set -euo pipefail

FETCH_REPORT=1
for arg in "$@"; do
  case "$arg" in
    --no-report) FETCH_REPORT=0 ;;
    *)
      echo "[$(date -Is)] ERROR: unknown argument: $arg" >&2
      exit 1
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

OVERTURE_REPO="${OVERTURE_REPO:-Ale007XD/best-places-bot}"
OVERTURE_TAG="${OVERTURE_TAG:-overture-latest}"
OVERTURE_DATA_DIR="${OVERTURE_DATA_DIR:-$REPO_ROOT/bot/data}"
OVERTURE_MIN_ROWS="${OVERTURE_MIN_ROWS:-1000}"
OVERTURE_URL="${OVERTURE_URL:-https://github.com/${OVERTURE_REPO}/releases/download/${OVERTURE_TAG}/overture_places.db.gz}"
OVERTURE_REPORT_URL="${OVERTURE_REPORT_URL:-https://github.com/${OVERTURE_REPO}/releases/download/${OVERTURE_TAG}/overture_report.json}"

TARGET_DB="$OVERTURE_DATA_DIR/overture_places.db"
TARGET_REPORT="$OVERTURE_DATA_DIR/overture_report.json"

# Временные файлы в той же ФС, что и TARGET_DB — гарантирует атомарный mv.
TMP_GZ="$OVERTURE_DATA_DIR/.overture_places.db.gz.tmp.$$"
TMP_DB="$OVERTURE_DATA_DIR/.overture_places.db.tmp.$$"
TMP_REPORT="$OVERTURE_DATA_DIR/.overture_report.json.tmp.$$"

T_START=$SECONDS

cleanup() {
  rm -f "$TMP_GZ" "$TMP_DB" "$TMP_REPORT"
}
trap cleanup EXIT

log() {
  echo "[$(date -Is)] $*"
}

CURL_FLAGS=(-fSL --retry 3 --retry-delay 5 --connect-timeout 15)
if [ -t 1 ]; then
  CURL_FLAGS+=(-#)
else
  CURL_FLAGS+=(-sS)
fi
if [ -n "${GITHUB_TOKEN:-}" ]; then
  CURL_FLAGS+=(-H "Authorization: Bearer ${GITHUB_TOKEN}")
fi

mkdir -p "$OVERTURE_DATA_DIR"

log "Downloading Overture DB from $OVERTURE_URL..."
curl "${CURL_FLAGS[@]}" "$OVERTURE_URL" -o "$TMP_GZ"

log "Decompressing archive..."
gzip -dc "$TMP_GZ" > "$TMP_DB"

log "Validating SQLite integrity and schema (min rows: $OVERTURE_MIN_ROWS)..."
if command -v sqlite3 >/dev/null 2>&1; then
  check_out="$(sqlite3 -readonly "$TMP_DB" "PRAGMA quick_check;")"
  if [ "$check_out" != "ok" ]; then
    log "ERROR: PRAGMA quick_check failed: $check_out" >&2
    exit 1
  fi
  tables_out="$(sqlite3 -readonly "$TMP_DB" "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('places','meta') ORDER BY name;" | tr '\n' ' ' | xargs)"
  if [ "$tables_out" != "meta places" ]; then
    log "ERROR: required tables missing (found: ${tables_out:-none})" >&2
    exit 1
  fi
  row_count="$(sqlite3 -readonly "$TMP_DB" "SELECT COUNT(*) FROM places;")"
  db_release="$(sqlite3 -readonly "$TMP_DB" "SELECT value FROM meta WHERE key='release';" 2>/dev/null || true)"
  db_generated="$(sqlite3 -readonly "$TMP_DB" "SELECT value FROM meta WHERE key='generated_utc';" 2>/dev/null || true)"
elif command -v python3 >/dev/null 2>&1; then
  meta_out="$(python3 - "$TMP_DB" <<'PY'
import sqlite3, sys

path = sys.argv[1]
con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
try:
    check = con.execute("PRAGMA quick_check;").fetchall()
    if check != [("ok",)]:
        print(f"ERROR: PRAGMA quick_check failed: {check}", file=sys.stderr)
        sys.exit(1)
    tables = sorted(
        row[0]
        for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('places','meta');"
        ).fetchall()
    )
    if tables != ["meta", "places"]:
        print(f"ERROR: required tables missing (found: {' '.join(tables) or 'none'})", file=sys.stderr)
        sys.exit(1)
    count = con.execute("SELECT COUNT(*) FROM places;").fetchone()[0]
    meta = dict(
        con.execute(
            "SELECT key, value FROM meta WHERE key IN ('release', 'generated_utc');"
        ).fetchall()
    )
    print(f"{count}\t{meta.get('release', '')}\t{meta.get('generated_utc', '')}")
finally:
    con.close()
PY
)"
  IFS=$'\t' read -r row_count db_release db_generated <<< "$meta_out"
else
  log "ERROR: neither sqlite3 nor python3 is installed to validate the database" >&2
  exit 1
fi

if ! [[ "$row_count" =~ ^[0-9]+$ ]] || [ "$row_count" -lt "$OVERTURE_MIN_ROWS" ]; then
  log "ERROR: row count check failed (rows=${row_count:-invalid}, min=$OVERTURE_MIN_ROWS)" >&2
  exit 1
fi

chmod 0644 "$TMP_DB"
mv -f "$TMP_DB" "$TARGET_DB"

if [ "$FETCH_REPORT" -eq 1 ]; then
  if curl "${CURL_FLAGS[@]}" "$OVERTURE_REPORT_URL" -o "$TMP_REPORT" 2>/dev/null; then
    chmod 0644 "$TMP_REPORT"
    mv -f "$TMP_REPORT" "$TARGET_REPORT"
  else
    log "WARNING: failed to download report from $OVERTURE_REPORT_URL (database was still updated)" >&2
  fi
fi

db_size="$(du -h "$TARGET_DB" | cut -f1)"
elapsed=$((SECONDS - T_START))
log "OK: updated $TARGET_DB (size=$db_size, rows=$row_count, release=${db_release:-unknown}, generated_utc=${db_generated:-unknown}) in ${elapsed}s."

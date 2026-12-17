#!/usr/bin/env bash
# Еженедельная пересборка регионального зеркала Overpass (blue-green: простой ~2 с).
# Cron (воскресенье 04:00):
#   0 4 * * 0 root /srv/overpass/reinit.sh >> /var/log/overpass-reinit.log 2>&1
#
# Флаги:
#   --skip-download  пропустить скачивание, если raw-дамп уже лежит в /srv/overpass/data/
#
# Откат на предыдущую базу:
#   mv /srv/overpass/db /srv/overpass/db_bad && mv /srv/overpass/db_prev /srv/overpass/db \
#   && docker compose -f /srv/overpass/docker-compose.yml restart overpass

set -euo pipefail

SKIP_DOWNLOAD=0
for arg in "$@"; do
  case "$arg" in
    --skip-download) SKIP_DOWNLOAD=1 ;;
  esac
done

BASE_DIR="${OVERPASS_BASE_DIR:-/srv/overpass}"
DATA_DIR="$BASE_DIR/data"
COUNTRY="${OVERPASS_COUNTRY:-vietnam}"
PBF_HOST="download.geofabrik.de"
PBF_URL="https://${PBF_HOST}/asia/${COUNTRY}-latest.osm.pbf"
IMAGE="${OVERPASS_IMAGE:-wiktorn/overpass-api:latest}"
RAW_PBF="$DATA_DIR/${COUNTRY}-raw.osm.pbf"
POI_BZ2="$DATA_DIR/${COUNTRY}-poi.osm.bz2"
POI_TMP="$DATA_DIR/${COUNTRY}-poi.tmp.osm.bz2"
T_START=$SECONDS

step() {
  echo ""
  echo "============================================================"
  echo "[$(date -Is)] $1"
  echo "============================================================"
}

mkdir -p "$DATA_DIR" "$BASE_DIR/db"

# Интерактивный терминал → живые прогресс-бары; cron → чистые логи
if [ -t 1 ]; then
  WGET_FLAGS=(--show-progress --progress=bar:force:noscroll -q)
  OSMIUM_FLAGS=(--progress)
else
  WGET_FLAGS=(-q)
  OSMIUM_FLAGS=(--no-progress)
fi

if [ "$SKIP_DOWNLOAD" -eq 1 ] && [ -s "$RAW_PBF" ]; then
  step "[1/5] Skipping download (using existing $(du -h "$RAW_PBF" | cut -f1) raw dump)"
else
  step "[1/5] Downloading ${COUNTRY}-latest.osm.pbf..."
  wget "${WGET_FLAGS[@]}" "$PBF_URL" -O "${RAW_PBF}.tmp"
  mv "${RAW_PBF}.tmp" "$RAW_PBF"
  echo "Downloaded: $(du -h "$RAW_PBF" | cut -f1)"
fi

step "[2/5] Filtering POIs with osmium tags-filter -> .osm.bz2..."
osmium tags-filter "${OSMIUM_FLAGS[@]}" "$RAW_PBF" \
  nwr/amenity=restaurant,cafe,fast_food,bar,pub,biergarten,ice_cream,food_court,pharmacy,clinic,hospital,bureau_de_change,bank,atm,bicycle_rental,motorcycle_rental,car_rental \
  nwr/shop=bakery,coffee,tea,pastry,supermarket,convenience \
  nwr/tourism=information \
  --overwrite -o "$POI_TMP"

# Сохраняем копию предыдущего отфильтрованного дампа ДО перезаписи новым
if [ -f "$POI_BZ2" ]; then
  cp -f "$POI_BZ2" "$DATA_DIR/${COUNTRY}-poi-prev.osm.bz2"
fi
mv "$POI_TMP" "$POI_BZ2"
echo "Filtered POI dump: $(du -h "$POI_BZ2" | cut -f1) (raw was $(du -h "$RAW_PBF" | cut -f1))"

step "[3/5] Building new Overpass DB into db_next (live mirror stays up)..."
rm -rf "$BASE_DIR/db_next"
mkdir -p "$BASE_DIR/db_next"

docker run --rm \
  -v "$BASE_DIR/db_next:/db" \
  -v "$DATA_DIR:/data:ro" \
  -e OVERPASS_MODE=init \
  -e OVERPASS_META=no \
  -e OVERPASS_USE_AREAS=false \
  -e OVERPASS_MAX_TIMEOUT=300s \
  -e OVERPASS_SPACE=4294967296 \
  -e "OVERPASS_PLANET_URL=file:///data/${COUNTRY}-poi.osm.bz2" \
  -e OVERPASS_STOP_AFTER_INIT=true \
  "$IMAGE"

if [ ! -f "$BASE_DIR/db_next/init_done" ]; then
  echo "[$(date -Is)] ERROR: init_done not found in db_next — aborting swap" >&2
  exit 1
fi

step "[4/5] Swapping db -> db_prev, db_next -> db..."
rm -rf "$BASE_DIR/db_prev"
if [ -d "$BASE_DIR/db" ]; then
  mv "$BASE_DIR/db" "$BASE_DIR/db_prev"
fi
mv "$BASE_DIR/db_next" "$BASE_DIR/db"
echo "DB size: $(du -sh "$BASE_DIR/db" | cut -f1)"

step "[5/5] Restarting overpass container and waiting for /api/interpreter..."
docker compose -f "$BASE_DIR/docker-compose.yml" up -d --force-recreate overpass

READY=0
for i in $(seq 1 30); do
  if curl -fsS --max-time 4 -d 'data=[out:json][timeout:3][maxsize:33554432];node(1);out;' \
      http://127.0.0.1:8088/api/interpreter 2>/dev/null | grep -q "Overpass"; then
    echo "Overpass /api/interpreter is UP and answering queries! ($((i * 2))s)"
    READY=1
    break
  fi
  printf "."
  sleep 2
done
echo ""
if [ "$READY" -ne 1 ]; then
  echo "[$(date -Is)] WARNING: /api/interpreter did not answer within 60s — check docker logs best_places_overpass" >&2
fi

ELAPSED=$((SECONDS - T_START))
echo "[$(date -Is)] Done in $((ELAPSED / 60))m $((ELAPSED % 60))s. Previous DB kept at $BASE_DIR/db_prev."

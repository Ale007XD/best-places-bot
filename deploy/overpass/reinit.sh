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
COUNTRIES_RAW="${OVERPASS_COUNTRIES:-${OVERPASS_COUNTRY:-vietnam,thailand}}"
IFS=',' read -r -a COUNTRIES <<< "$COUNTRIES_RAW"
PBF_HOST="download.geofabrik.de"
IMAGE="${OVERPASS_IMAGE:-wiktorn/overpass-api:v0.7.62.11}"
POI_BZ2="$DATA_DIR/region-poi.osm.bz2"
POI_TMP="$DATA_DIR/region-poi.tmp.osm.bz2"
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

step "[1/5] Downloading Geofabrik dumps (${COUNTRIES_RAW})..."
RAW_FILES=()
for raw_c in "${COUNTRIES[@]}"; do
  c="$(echo "$raw_c" | xargs)"
  [ -z "$c" ] && continue
  raw_pbf="$DATA_DIR/${c}-raw.osm.pbf"
  pbf_url="https://${PBF_HOST}/asia/${c}-latest.osm.pbf"
  if [ "$SKIP_DOWNLOAD" -eq 1 ] && [ -s "$raw_pbf" ]; then
    echo "Skipping ${c} (using existing $(du -h "$raw_pbf" | cut -f1) raw dump)"
  else
    echo "Downloading ${c}-latest.osm.pbf..."
    wget "${WGET_FLAGS[@]}" "$pbf_url" -O "${raw_pbf}.tmp"
    expected_md5="$(wget -qO- "${pbf_url}.md5" | awk '{print $1}')"
    actual_md5="$(md5sum "${raw_pbf}.tmp" | awk '{print $1}')"
    if [ -z "$expected_md5" ] || [ "$expected_md5" != "$actual_md5" ]; then
      rm -f "${raw_pbf}.tmp"
      echo "[$(date -Is)] ERROR: MD5 mismatch for ${c} (expected=${expected_md5:-empty}, actual=${actual_md5})" >&2
      exit 1
    fi
    mv "${raw_pbf}.tmp" "$raw_pbf"
    echo "Downloaded ${c}: $(du -h "$raw_pbf" | cut -f1) (md5 ok)"
  fi
  RAW_FILES+=("$c:$raw_pbf")
done

if [ "${#RAW_FILES[@]}" -eq 0 ]; then
  echo "[$(date -Is)] ERROR: OVERPASS_COUNTRIES is empty" >&2
  exit 1
fi

step "[2/5] Filtering POIs with osmium tags-filter and merging -> .osm.bz2..."
FILTERED_PBF=()
for entry in "${RAW_FILES[@]}"; do
  c="${entry%%:*}"
  raw_pbf="${entry#*:}"
  part_pbf="$DATA_DIR/${c}-poi.osm.pbf"
  echo "Filtering ${c}..."
  osmium tags-filter "${OSMIUM_FLAGS[@]}" "$raw_pbf" \
    nwr/amenity=restaurant,cafe,fast_food,bar,pub,biergarten,ice_cream,food_court,pharmacy,clinic,hospital,bureau_de_change,bank,atm,bicycle_rental,motorcycle_rental,car_rental \
    nwr/shop=bakery,coffee,tea,pastry,supermarket,convenience \
    nwr/tourism=information \
    --overwrite -o "$part_pbf"
  echo "Filtered ${c}: $(du -h "$part_pbf" | cut -f1)"
  FILTERED_PBF+=("$part_pbf")
done

if [ "${#FILTERED_PBF[@]}" -eq 1 ]; then
  osmium cat "${OSMIUM_FLAGS[@]}" "${FILTERED_PBF[0]}" --overwrite -o "$POI_TMP"
else
  osmium merge "${OSMIUM_FLAGS[@]}" "${FILTERED_PBF[@]}" --overwrite -o "$POI_TMP"
fi

# Сохраняем копию предыдущего отфильтрованного дампа ДО перезаписи новым
if [ -f "$POI_BZ2" ]; then
  cp -f "$POI_BZ2" "$DATA_DIR/region-poi-prev.osm.bz2"
fi
mv "$POI_TMP" "$POI_BZ2"
echo "Combined POI dump: $(du -h "$POI_BZ2" | cut -f1)"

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
  -e "OVERPASS_PLANET_URL=file:///data/region-poi.osm.bz2" \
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

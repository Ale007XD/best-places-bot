#!/usr/bin/env bash
# Еженедельная пересборка регионального зеркала Overpass (blue-green: простой ~2 с).
# Cron (воскресенье 04:00):
#   0 4 * * 0 root /srv/overpass/reinit.sh >> /var/log/overpass-reinit.log 2>&1
#
# Откат на предыдущую базу:
#   mv /srv/overpass/db /srv/overpass/db_bad && mv /srv/overpass/db_prev /srv/overpass/db \
#   && docker compose -f /srv/overpass/docker-compose.yml restart overpass

set -euo pipefail

BASE_DIR="${OVERPASS_BASE_DIR:-/srv/overpass}"
DATA_DIR="$BASE_DIR/data"
COUNTRY="${OVERPASS_COUNTRY:-vietnam}"
PBF_HOST="download.geofabrik.de"
PBF_URL="https://${PBF_HOST}/asia/${COUNTRY}-latest.osm.pbf"
IMAGE="${OVERPASS_IMAGE:-wiktorn/overpass-api:latest}"

mkdir -p "$DATA_DIR" "$BASE_DIR/db"

echo "[$(date -Is)] Downloading ${COUNTRY}-latest.osm.pbf..."
wget -q "$PBF_URL" -O "$DATA_DIR/${COUNTRY}-raw.osm.pbf.tmp"
mv "$DATA_DIR/${COUNTRY}-raw.osm.pbf.tmp" "$DATA_DIR/${COUNTRY}-raw.osm.pbf"

echo "[$(date -Is)] Filtering POIs with osmium tags-filter..."
osmium tags-filter "$DATA_DIR/${COUNTRY}-raw.osm.pbf" \
  nwr/amenity=restaurant,cafe,fast_food,bar,pub,biergarten,ice_cream,food_court,pharmacy,clinic,hospital,bureau_de_change,bank,atm,bicycle_rental,motorcycle_rental,car_rental \
  nwr/shop=bakery,coffee,tea,pastry,supermarket,convenience \
  nwr/tourism=information \
  --overwrite -o "$DATA_DIR/${COUNTRY}-poi.osm.pbf.tmp"
# Сохраняем копию предыдущего отфильтрованного дампа ДО перезаписи новым
if [ -f "$DATA_DIR/${COUNTRY}-poi.osm.pbf" ]; then
  cp -f "$DATA_DIR/${COUNTRY}-poi.osm.pbf" "$DATA_DIR/${COUNTRY}-poi-prev.osm.pbf"
fi
mv "$DATA_DIR/${COUNTRY}-poi.osm.pbf.tmp" "$DATA_DIR/${COUNTRY}-poi.osm.pbf"

echo "[$(date -Is)] Building new Overpass DB into db_next (live mirror stays up)..."
rm -rf "$BASE_DIR/db_next"
mkdir -p "$BASE_DIR/db_next"

docker run --rm \
  -v "$BASE_DIR/db_next:/db" \
  -v "$DATA_DIR:/data:ro" \
  -e OVERPASS_MODE=init \
  -e OVERPASS_META=no \
  -e OVERPASS_USE_AREAS=false \
  -e OVERPASS_MAX_TIMEOUT=300 \
  -e OVERPASS_SPACE=536870912 \
  -e "OVERPASS_PLANET_URL=file:///data/${COUNTRY}-poi.osm.pbf" \
  -e OVERPASS_STOP_AFTER_INIT=true \
  "$IMAGE"

if [ ! -f "$BASE_DIR/db_next/init_done" ]; then
  echo "[$(date -Is)] ERROR: init_done not found in db_next — aborting swap" >&2
  exit 1
fi

echo "[$(date -Is)] Swapping db -> db_prev, db_next -> db..."
rm -rf "$BASE_DIR/db_prev"
if [ -d "$BASE_DIR/db" ]; then
  mv "$BASE_DIR/db" "$BASE_DIR/db_prev"
fi
mv "$BASE_DIR/db_next" "$BASE_DIR/db"

docker compose -f "$BASE_DIR/docker-compose.yml" up -d --force-recreate overpass
echo "[$(date -Is)] Done. Previous DB kept at $BASE_DIR/db_prev for rollback."

# Региональное зеркало Overpass (Спринт 1)

Лёгкое зеркало OpenStreetMap только с POI (еда, обменники, прокаты, аптеки) из дампов Geofabrik.
По умолчанию собирает **Вьетнам + Таиланд** (`OVERPASS_COUNTRIES=vietnam,thailand`, можно переопределить).
На VPS 2 vCPU / 2–4 ГБ RAM / 10 ГБ диска отвечает за < 300 мс (p95) при нулевом COGS.

## 1. Первичная установка на VPS

```bash
sudo apt-get update && sudo apt-get install -y osmium-tool wget curl
sudo mkdir -p /srv/overpass
sudo cp deploy/overpass/docker-compose.yml deploy/overpass/reinit.sh /srv/overpass/
sudo chmod +x /srv/overpass/reinit.sh

# Первая сборка базы (~5–10 минут на Вьетнам + Таиланд) + запуск контейнера
sudo /srv/overpass/reinit.sh
```

## 2. Проверка GO-критерия (`p95 < 300 мс`)

```bash
python3 deploy/overpass/bench.py http://127.0.0.1:8088/api/interpreter
```

## 3. Еженедельная пересборка (cron, blue-green без даунтайма)

```cron
0 4 * * 0 root /srv/overpass/reinit.sh >> /var/log/overpass-reinit.log 2>&1
```

Предыдущая база хранится в `/srv/overpass/db_prev`. Откат за 2 секунды:

```bash
sudo mv /srv/overpass/db /srv/overpass/db_bad && sudo mv /srv/overpass/db_prev /srv/overpass/db
sudo docker compose -f /srv/overpass/docker-compose.yml restart overpass
```

## 4. Подключение в `.env` бота

```env
BASE_PROVIDERS=overpass,geoapify,fsq
FSQ_PREMIUM_ENABLED=false
QUOTA_ENABLED=false
# Своё зеркало первым, публичные Overpass (без FOSSGIS overpass-api.de) — аварийный фолбэк:
OVERPASS_URL=http://best_places_overpass/api/interpreter,https://overpass.private.coffee/api/interpreter,https://maps.vk.com/osm/tools/overpass/api/interpreter
```

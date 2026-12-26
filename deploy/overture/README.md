# Провайдер Overture Places: развёртывание и требования к VPS

Локальная SQLite-база ~155 МБ (0,52 млн заведений Вьетнама+Таиланда, `confidence ≥ 0.7`),
собирается из ежемесячных релизов Overture Maps (S3 `overturemaps-us-west-2`, анонимно,
без ключей). Лицензия CDLA Permissive 2.0: хранить и кэшировать разрешено. Подробности —
`scripts/overture_sync.py` и раздел «Источники данных» в главном README.

## Первая сборка и обновление

### Вариант 1 (рекомендуемый для VPS): скачать готовую базу из релиза `overture-latest` (без DuckDB)

Workflow `.github/workflows/overture-sync.yml` ежемесячно (19-го числа в `04:00 UTC`) собирает и публикует готовый архив `overture_places.db.gz` и `overture_report.json` в rolling-релиз `overture-latest`. На сервере достаточно скачать его скриптом `deploy/overture/pull.sh` — он проверяет целостность SQLite (`PRAGMA quick_check`, наличие таблиц `places`/`meta`, порог строк `OVERTURE_MIN_ROWS`) и атомарно заменяет `bot/data/overture_places.db`:

```bash
chmod +x deploy/overture/pull.sh
./deploy/overture/pull.sh                # скачать, проверить и атомарно заменить БД
docker compose restart telegram-bot      # необязательно, но безопасно для проверки
```

Cron на хосте (на час позже сборки в CI):

```cron
# 19-го числа в 05:00 UTC: скачать свежий релиз overture-latest
0 5 19 * * cd /opt/best-places-bot && ./deploy/overture/pull.sh >> /var/log/overture_pull.log 2>&1
```

Поддерживаемые переменные: `OVERTURE_REPO`, `OVERTURE_TAG`, `OVERTURE_DATA_DIR`, `OVERTURE_MIN_ROWS`, `OVERTURE_URL`, `OVERTURE_REPORT_URL`, `GITHUB_TOKEN`; флаг `--no-report` пропускает загрузку `overture_report.json`.

### Вариант 2: собрать базу локально через DuckDB

```bash
pip install duckdb                       # единственная зависимость (httpfs ставится сам)
python -m scripts.overture_sync          # ~10 мин, ~14 ГБ трафика из S3 us-west-2
docker compose restart telegram-bot      # бот подхватит базу (провайдер включён по умолчанию)
```

Проверка после сборки или загрузки:

```bash
python -m scripts.test_overture         # тесты адаптера (без сети)
python -m scripts.overture_sync --report-only   # таблица полноты по городам
```

Релизы Overture выходят ~16 числа каждого месяца. Cron на хосте (не в контейнере —
у бота нет duckdb и не должно быть):

```cron
# 17 числа в 04:30 по серверу: свежий релиз, старую сырую выжимку не трогаем
30 4 17 * * cd /opt/best-places-bot && .venv/bin/python -m scripts.overture_sync --min-confidence 0.7 >> /var/log/overture_sync.log 2>&1
```

База заменяется атомарно (`os.replace` tmp-файла / `mv -f` в той же ФС), бот открывает соединение на каждый
запрос — рестарт не обязателен, но безопасен.

## Требования при сборке (раз в месяц, ~10 минут)

| Ресурс | Замер (4 ГБ песочница, 4 потока, us-west-2 → EU) |
| --- | --- |
| Время | 596 с ≈ 10 мин (сетевое чтение ~14 ГБ ≈ 23 МБ/с) |
| Память (пик RSS) | ~1,9 ГБ при `memory_limit=1536MB`; на 1–2 ГБ VPS: `--memory-limit 768MB --threads 2` (~15–20 мин) |
| Диск | +42 МБ сырой parquet-кэш (`.cache/`), +155 МБ база, +155 МБ tmp при пересборке |
| Трафик | ~14 ГБ/мес — вписывается в любой тариф с 1 ТБ+ |

## Требования в рантайме (24/7)

Адаптер — stdlib `sqlite3`, ro-соединение на запрос, индексы `(lat, lng)` и `(category)`.
Замер на реальной базе (288 запросов, 6 городов): медиана 1,0 мс, p95 5,3 мс, максимум
12,7 мс — на два порядка быстрее цели зеркала Overpass (`p95 < 300 мс`). Память — единицы
МБ (page cache ОС). Отдельного контейнера и настроек не нужно.

## Размеры VPS по сценариям

| Сценарий | vCPU / RAM / диск | Комментарий |
| --- | --- | --- |
| A. Бот + Redis + **Overture** (без зеркала Overpass) | 1 / 1 ГБ / 10 ГБ | Минимум; sync гонять с `--memory-limit 768MB --threads 2` или разово с лаптопа/CI и положить файл по scp |
| B. Бот + Redis + Overture + Geoapify/FSQ | 1 / 1 ГБ / 10 ГБ | То же; внешние API не добавляют нагрузки |
| C. V3-гибрид: бот + Redis + Overture + своё зеркало Overpass | 2 / 4 ГБ / 30–40 ГБ | Зеркало доминирует (wiktorn + дампы Geofabrik + osmium); Overture добавляет лишь ~160 МБ диска и 10 мин CPU раз в месяц |

Ориентиры цен (2026, проверять актуальные): Hetzner CX22/CAX11 2 vCPU / 4 ГБ / 40 ГБ —
~€4/мес (впритык для сценария C); Netcup VPS 200 G10 / Contabo — ~€4–6 за 3 vCPU / 8 ГБ
(запас под sync); минимальный вариант A закрывается любым ~€3–4 тарифом.

Локация: бот ходит в Telegram API и Redis локально — регион VPS на латентность выдачи
не влияет; S3 us-west-2 быстрее из ЕС/США, чем из Сингапура. Достаточно любой дешёвой
EU-локации, как и для текущего зеркала.

## Отчёт полноты по городам (декабрь 2026, conf ≥ 0.7 против OSM)

Полная таблица и JSON — в `bot/data/overture_report.json` (обновляется каждым sync).
Сводка: Overture ≥ OSM в 1,6–8,9 раза по всем городам проекта (Нячанг 2890 против 956,
Дананг 6156 против 1927, Пхукет 8652 против 3322, Бангкок 79 446 против ~8,9 тыс,
Хошимин 36 011 против ~5 тыс), адреса у 94–96% мест, названия у 100%.

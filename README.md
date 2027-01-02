# NearbyNinja

Локальные блюда городов Вьетнама и Таиланда — **что попробовать, как есть, что показать официанту и три ближайших места рядом**: открытые веб-гиды с браузерным **Web Finder** на [nearbyninja.top](https://nearbyninja.top) (без установки и без Telegram) и Telegram-бот [@NearbyNinjaBot](https://t.me/NearbyNinjaBot) (`RU` / `EN` / `中文`).

- **Гиды по 16 городам (91 выверенное блюдо с источниками, фразами для заказа и «не остро»):** [Русский](https://nearbyninja.top/ru/guide/index.html) · [English](https://nearbyninja.top/en/guide/index.html) · [中文](https://nearbyninja.top/zh/guide/index.html)
- **Отдельные гиды по 23 знаковым региональным блюдам (`RU`/`EN`/`中文`):**
  [Nem nướng Ninh Hòa](https://nearbyninja.top/en/dish/nem_nuong_nha_trang.html) · [Bánh xèo mực](https://nearbyninja.top/en/dish/banh_xeo_muc_nha_trang.html) · [Cao lầu](https://nearbyninja.top/en/dish/cao_lau_hoi_an.html) · [Bánh bao bánh vạc](https://nearbyninja.top/en/dish/banh_bao_banh_vac_hoi_an.html) · [Cơm gà Hội An](https://nearbyninja.top/en/dish/com_ga_hoi_an.html) · [Mì Quảng](https://nearbyninja.top/en/dish/mi_quang_da_nang.html) · [Bánh tráng cuốn thịt heo](https://nearbyninja.top/en/dish/banh_trang_cuon_thit_heo_da_nang.html) · [Bún chả cá Đà Nẵng](https://nearbyninja.top/en/dish/bun_cha_ca_da_nang.html) · [Bánh căn Phan Rang](https://nearbyninja.top/en/dish/banh_can_phan_rang.html) · [Chả cá Lã Vọng](https://nearbyninja.top/en/dish/cha_ca_la_vong_hanoi.html) · [Bún chả](https://nearbyninja.top/en/dish/bun_cha_hanoi.html) · [Bánh mì Sài Gòn](https://nearbyninja.top/en/dish/banh_mi_saigon.html) · [Cơm tấm](https://nearbyninja.top/en/dish/com_tam_saigon.html) · [Cơm hến](https://nearbyninja.top/en/dish/com_hen_hue.html) · [Bún bò Huế](https://nearbyninja.top/en/dish/bun_bo_hue.html) · [Bánh khoái](https://nearbyninja.top/en/dish/banh_khoai_hue.html) · [Bánh bèo Huế](https://nearbyninja.top/en/dish/banh_beo_hue.html) · [Bánh bột lọc Huế](https://nearbyninja.top/en/dish/banh_bot_loc_hue.html) · [Nem lụi Huế](https://nearbyninja.top/en/dish/nem_lui_hue.html) · [Khao Soi](https://nearbyninja.top/en/dish/khao_soi_chiang_mai.html) · [Mee Hokkien](https://nearbyninja.top/en/dish/mee_hokkien_phuket.html) · [Oh Aew](https://nearbyninja.top/en/dish/oh_aew_phuket.html) · [Gỏi cá trích](https://nearbyninja.top/en/dish/goi_ca_trich.html)
- **Для разработчиков и AI-агентов:** [`llms.txt`](https://nearbyninja.top/llms.txt) · [Public Read-Only OpenAPI 3.1](https://api.nearbyninja.top/openapi.json)
- **Сообщество:** [канал с новостями](https://t.me/NearbyNinjaBot_Support) · [чат](https://t.me/NearbyNinjaBot_support_chat)

**Как устроен диалог в боте:** геопозиция → экран параметров (радиус + категория + «Искать») → одно Rich-сообщение: сверху блок **«Что попробовать здесь»** (раскрывается в список локальных блюд с кнопками «Найти блюдо рядом» и «🗣️ Официанту»), ниже — **три ближайших заведения** со встроенными кнопками (🗺 карта · 📤 поделиться · 👍/👎 «был здесь» · 🚫 «закрыто»), партнёрские слоты и CPA-ссылки. Язык определяется автоматически (`ru` / `en` / `zh`), параметры запоминаются.

Стек: Python 3.11, aiogram 3.34+ (Bot API 10.3–10.5), FastAPI (Web API), httpx, Redis, pydantic-settings, Docker Compose, своё зеркало Overpass (`wiktorn/overpass-api`), локальная база Overture Places (`$0` COGS базового поиска).

---

## Быстрый запуск

```bash
cp .env.example .env      # заполнить BOT_TOKEN, GEOAPIFY_API_KEY (+ OVERPASS_URL / FSQ_API_KEY)
docker compose up -d --build
docker compose logs -f telegram-bot
```

Обязательная переменная — только `BOT_TOKEN`. Базовый поиск работает на бесплатном стеке (`$0` COGS) в порядке `BASE_PROVIDERS=overpass,overture,geoapify,fsq`:
- **Своё зеркало Overpass** (`deploy/overpass/`) или публичные зеркала (`OVERPASS_URL`);
- **Overture Places** (`deploy/overture/pull.sh` из rolling-релиза `overture-latest` без DuckDB либо локальная сборка `scripts/overture_sync.py` — ежемесячная выжимка ~0,52 млн заведений Вьетнама+Таиланда (conf ≥ 0,7) в SQLite ~155 МБ; без ключей и квот, лицензия CDLA Permissive 2.0);
- **Geoapify Free** (`GEOAPIFY_API_KEY` — 3000 кредитов/день, также используется для reverse-геокодинга региона);
- **Foursquare `base`-слой** (`FSQ_API_KEY` при `FSQ_PREMIUM_ENABLED=false` — бесплатный фолбэк без серверного кэша; платные рейтинги и фото включаются только при `FSQ_PREMIUM_ENABLED=true`).

Остальные переменные (CPA-маркеры, Stars, сайт, канал) опциональны — см. `.env.example`.

Проверка ключа Foursquare одной командой:

```bash
curl -s "https://places-api.foursquare.com/places/search?ll=10.7769,106.7009&radius=500&limit=1&fsq_category_ids=63be6904847c3692a84b9bb5" \
  -H "Authorization: Bearer $FSQ_API_KEY" -H "X-Places-Api-Version: 2025-06-17"
```

Команды бота: `/start`, `/me`, `/buy`, `/language`, `/paysupport`, `/terms`, `/deleteme`, `/feedback`.  
Админ (`ADMIN_ID`): `/admin` (интерактивная справка по всем админ-командам и серверному CLI + персональное `/` меню), `/offers` (реестр B2B-офферов, CPA-статистика и отчёты), `/cpa` (управление CPA-ссылками и смена партнёров на лету в Redis), `/layout` (`smart | rich | classic | compact`), `/money` (монетизация и лимиты), `/diag` (проверка сервисов), `/stats` (метрики и `p95`), `/refund <charge_id>`, `/closed` и `/unhide <place_id>`.

---

## Архитектура

```
bot/
├── main.py                 # Bot, Dispatcher, RedisStorage (TTL 6 ч), graceful shutdown
├── config.py               # pydantic-settings (.env)
├── diag.py                 # диагностика сервисов и данных (CLI и /diag)
├── assets/widget_paid.html # интерактивный HTML-виджет для sendWidget (Bot API 10.4)
├── data/
│   ├── specialties.json    # словарь «что попробовать здесь» (города VN/TH, verified-блюда)
│   ├── city_backlog.json   # очередь городов для ИИ-конвейера dictionary.yml
│   ├── expansion_cities.json # список городов для аудита экспансии (scripts/city_audit.py)
│   ├── source_rules.json   # правила проверки источников (min_sources, стоп-лист доменов)
│   ├── offers.json         # статический реестр B2B-офферов (слоты 1–2, top3, купоны)
│   ├── cpa.json            # справочник городов для CPA (Tripster, Klook, Airalo, GYG и др.)
│   ├── admin_commands.json # декларативный реестр админ-команд и CLI-шпаргалки
│   └── bot_profile.json    # меню команд и описания бота по языкам (применяются при старте)
├── handlers/
│   ├── user_handlers.py      # диалог, экран параметров, поиск, /feedback, /stats
│   ├── account_handlers.py   # /me, /buy, paywall, оплата Stars, /layout, /diag, /money, /refund, /closed, /unhide
│   ├── admin_handlers.py     # /admin [команда | cli] и inline-навигация ah:*
│   ├── community_handlers.py # отметки 👍/👎, widget_query, жалобы «🚫 Закрыто», купон за 👍
│   ├── offers_handlers.py    # /offers, /cpa (управление в Redis) и трекинг кликов ad:* / cpa:*
│   └── inline_handlers.py    # @бот в любом чате
├── services/
│   ├── admin_help.py       # справка /admin, валидатор admin_commands.json, персональное `/` меню
│   ├── cards.py            # Rich Messages (Bot API 10.3), HTML-виджет (10.4), classic/compact
│   ├── results_view.py     # единая view-модель выдачи (места, блюда, офферы, CPA)
│   ├── offers.py           # подбор B2B-слотов, валидация, Redis-счётчики без TTL
│   ├── reports.py          # еженедельные авто-отчёты партнёрам и сводка админу
│   ├── cpa.py              # UTM-ссылки Travelpayouts/GYG/Airalo и Redis-счётчики
│   ├── quota.py            # лимиты, серия (streak), бонусные поиски, Pro, рефералы
│   ├── products.py         # каталог товаров за Stars и их выдача
│   ├── community.py        # народные рейтинги 🥷 и жалобы «закрыто» (отдельно от OSM)
│   ├── specialties.py      # словарь специалитетов: валидатор, город по точке, карточка
│   ├── privacy.py          # удаление пользовательских данных (/deleteme)
│   ├── bot_profile.py      # применяет bot_profile.json через Bot API (команды, описания)
│   └── translator.py       # локализация (JSON)
├── keyboards/inline_keyboards.py
├── middlewares/            # i18n (язык, redis_conn в handlers), redis
├── utils/
│   ├── places_service.py   # оркестратор: провайдеры → чистка → дедуп → радиус → ранжирование
│   ├── overpass_api.py     # OSM Overpass (своё зеркало + публичные фолбэки по очереди)
│   ├── overture_api.py     # локальная SQLite-база Overture Places (VN+TH, без квот и ключей)
│   ├── geoapify_api.py     # базовый слой OSM + reverse-геокодинг региона точки
│   ├── foursquare_api.py   # Places API (бесплатный base-слой; premium — по флагу)
│   ├── mapbox_api.py       # аварийный фолбэк
│   ├── hours.py            # парсинг OSM opening_hours («открыто/закрыто/часы неизвестны»)
│   ├── querytools.py       # токены inline-запроса: радиус, категория; классификация kind
│   ├── attribution.py      # строки атрибуции по провайдеру (ODbL / Overture / Geoapify / FSQ)
│   ├── textfmt.py          # очистка и экранирование внешних строк
│   ├── textnorm.py         # fold(): «Phở» = «pho»; поиск написаний в названиях
│   ├── venue_filter.py     # отсев нецелевых заведений (спорт, отели, клиники, Swarm-мусор)
│   ├── http.py             # общий httpx-клиент
│   ├── geocoder.py         # точка из текста: координаты, ссылки карт, адрес (Nominatim)
│   ├── links.py            # ссылки «на карту» и «поделиться»
│   ├── geospatial.py       # расстояние / азимут / округление для показа
│   └── analytics.py        # Redis-метрики (TTL 90 дней) и p95 задержек провайдеров
├── web_api/                # публичный read-only HTTP API (FastAPI, /v1/*, OpenAPI 3.1)
│   ├── app.py              # create_app(redis_conn=None), маршруты и CORS
│   ├── schemas.py          # Pydantic v2 модели ответов и событий
│   ├── security.py         # доверенные прокси, IP, трёхрежимный rate limit, safe_https_url
│   ├── coverage.py         # динамическая зона покрытия по specialties.json
│   └── __main__.py         # запуск uvicorn без сырых query-логов (lat/lon не пишутся)
└── locales/{ru,en,zh}.json
deploy/
├── overpass/               # своё зеркало Overpass: docker-compose, blue-green reinit.sh, bench.py
└── overture/               # скрипт pull.sh (overture-latest) и инструкция развёртывания Overture Places
docs/sales/                 # прайс-лист B2B-слотов и шаблон отчёта партнёру
site/                       # лендинг RU/EN/ZH, AI-гайды с виджетом finder.{css,js}, llms.txt, Mini App лаунчер (GitHub Pages)
seo/                        # SEO-движок: generate, enhance, keywords, audit, rank (GSC/Яндекс API), report, indexnow (см. seo/README.md)
scripts/                    # smoke, test_*, overture_sync, merge_specialties, build_site, guide_post, audit_venue_tokens, city_audit
scripts/ai/                 # ИИ-конвейеры (Gemini API + OpenRouter): объявления, словарь, переводы
```

### Поиск

1. **Провайдер.** Один запрос обслуживается ОДНИМ провайдером (источники не смешиваются): первый
   по порядку, давший ≥ 3 *именованных* места, иначе тот, у кого мест больше; Mapbox —
   только если пусто у всех. Базовый поиск идёт по `BASE_PROVIDERS` (по умолчанию `overpass,overture,geoapify,fsq`).
   Платный (рейтинговый) поиск идёт в Foursquare первым только при `FSQ_PREMIUM_ENABLED=true`. Подробности — «Источники данных».
2. **Чистка до подсчёта провайдера** (чтобы мёртвые места не «засчитывались»):
   закрытые (`date_closed` у Foursquare; места, на которые пожаловались — см. «Закрытые места»),
   «битые пины» (≥ 2 места в одной точке с разными улицами; расхождение расстояния провайдера и
   расстояния по координатам > 150 м), нецелевые заведения (`venue_filter`: фитнес, отели,
   клиники и т. п. по названию и тегам OSM/категориям Geoapify; чекины и эмодзи-спам Foursquare;
   точки FSQ без адреса и рейтинга не засчитываются в порог «≥ 3 места» и ставятся в конец), а места, чей регион в адресе не совпадает с регионом точки
   поиска (Geoapify reverse), не удаляются, а уходят в конец выдачи.
3. **Часы работы (`bot/utils/hours.py`).** Если у точки OSM есть `opening_hours`, бот определяет статус
   (открыто/закрыто); если тег отсутствует — точка **никогда не скрывается**, показывается «часы неизвестны».
4. **Дедупликация.** То же имя — дубль, только если ближе 40 м; похожее имя («Тосты» /
   «Тосты, винное бистро») — ближе 45 м; до 120 м — только при той же улице или если у одного из
   мест адреса нет (разные известные улицы — разные заведения), ядро имени длиннее 3 символов.
   Слова-генерики (кафе, бар, quán, nhà hàng, ร้าน…) не считаются. Безымянные не склеиваются.
5. **Радиус.** На экране параметров 100 / 200 / 500 / 1000 м (по умолчанию 200). Если мест меньше
   трёх, радиус расширяется шагами 100 → 200 → 300 → 500 → 1000 по уже загруженным данным, без нового
   запроса; предел — полнота данных (OSM-«ведро» 600 м даёт до 500 м, бакет поиска блюда и Foursquare — 1000 м). В
   выдаче над местами появляется пометка о расширении. Если базовый провайдер (обычно Overpass) не
   набрал 3 именованных места в исходном радиусе и вынужден расширяться, дополнительно проверяется
   локальный Overture (~5 мс, `$0`) и выбирается он, если даёт результат ближе или полнее (без смешивания
   провайдеров). Если Telegram передал точность геопозиции (`horizontal_accuracy`) хуже радиуса, поиск
   стартует с ближайшего шага не меньше неё. У точки, выбранной на карте, точности нет.
6. **Ранжирование.** Среди мест с рейтингом: 0.7·рейтинг/5 − 0.03 за каждые 100 м расстояния
   (штраф абсолютный и не зависит от выбранного радиуса); безымянные — после именованных.
   Места с низким/отрицательным рейтингом (провайдерский `< 2.5`, народный `≤ 2.5`) не всплывают
   выше неоценённых — они уходят в конец очереди и добирают выдачу только в последнюю очередь,
   если мест меньше трёх. Если мест с нужным рейтингом меньше трёх, добираются лучшие из остальных (с пометкой).
   Расстояние в карточках округляется до 10 м.

### Хранение данных

- **FSM (Redis, ≤ 6 ч):** текущая и «домашняя» точка, радиус, точность геопозиции.
- **`user_lastloc:{id}` (≤ `LASTLOC_TTL_HOURS`):** последняя «моя» геопозиция — для inline на
  Desktop. **`user_prefs:{id}`:** радиус, порог рейтинга, категория.
- **`place:meta:*`:** название, координаты и адрес показанных мест — **только** из OSM/Geoapify/Overture
  (ODbL и CDLA Permissive 2.0 разрешают хранение, включая Rich-карточки);
  данные Foursquare и Mapbox не сохраняются, у них хранится лишь `place_id` в отметках
  (в старой базе очистка: `python -m bot.diag purge-meta [--apply]`).
- **Народные оценки и жалобы** (`place:votes:*`, `place:closed:*`) хранятся отдельно от кэша OSM
  (не создают производную базу ODbL). `place:closed:{place_id}`: id пользователя → вес жалобы,
  `CLOSED_TTL_DAYS`; индекс скрытых `closed:hidden` и дневной счётчик жалоб пользователя.
- **Кэши (Redis, `OSM_CACHE_TTL` — сутки):** `places:v5:*` — результаты OSM-провайдеров (ключ — хеш ячейки
  ~100 м, радиуса-«ведра», языка, провайдера и категории; у поиска блюда провайдер — `geoapify:deep`); `region:v1:*` — названия региона точки из
  Geoapify reverse (ключ — хеш ячейки ~110 м, без привязки к пользователю); `geo:v2:*` — результаты
  геокодера Nominatim по адресу из текста (ключ — хеш запроса, языка, окрестности ~11 км и `limit`;
  значение — до 3 кандидатов: координаты и подпись).
- **Реклама и CPA (Redis, без TTL):** `offers:dynamic` (офферы, добавленные через `/offers add`),
  `offers:overrides` (вкл/выкл поверх `offers.json`), `cpa:overrides` (живые ссылки и вкл/выкл CPA-сетей через `/cpa`),
  счётчики `ad:views:{id}`, `ad:clicks:{id}`, `ad:routes:{id}`, `ad:promo:{id}`, `cpa:views:{city}`,
  `cpa:clicks:{city}:{network}`, а также `coupon:sent:{uid}:{oid}` (TTL 24 ч — дедупликация купонов за `👍`).
- **Удаление по просьбе (`/deleteme`, `bot/services/privacy.py`):** «данные профиля» — настройки, последняя
  геопозиция, язык, отметки и жалобы, присутствие в дневной статистике; «всё, включая баланс» — дополнительно
  бонусные поиски, Pro, серия и реферальная связь (необратимо). Не удаляются: идемпотентные записи платежей
  (учёт и возвраты), дневные счётчики лимитов (кончаются сами; иначе «удалить и начать заново» сбрасывало бы
  лимиты) и сообщения `/feedback` (они лежат в переписке администратора в Telegram). Полное удаление вместе
  с этим — по запросу к администратору.
- Ответы Foursquare на сервере не кэшируются вообще.

---

## Монетизация и геймификация

Бот использует гибридную модель: **бесплатный поиск (`$0` COGS) + гиперлокальные B2B-слоты + CPA-партнёрки + Stars**.

> **Ограничение для РФ с 01.01.2027 (ч. 10.7 ст. 5 38-ФЗ):** внутри Telegram-бота B2B-слоты, CPA-ссылки, inline-закрепы и купоны за `👍` отключаются для языков из `BOT_ADS_DISABLED_LANGS` (по умолчанию `"ru"`). Веб-версия (`bot/web_api/`) этим ограничением не затрагивается. Подробности — [`docs/PRIVACY.md`](docs/PRIVACY.md).

### 1. Гиперлокальные B2B-слоты (`offers.json` + `/offers`)

Не зависят от покрытия OSM (обменники, прокаты, кафе, локальные сервисы в радиусе ≤ 3 км от точки поиска, с обязательной маркировкой `Реклама`):

- **Слот 1 «Партнёр рядом»** — компактная цитата под выдачей (`<hr/><blockquote>…<mark>промокод</mark><cite>Реклама</cite></blockquote>`) и 2 широкие кнопки (`🗺 Маршрут`, `💬 Написать`).
- **Слот 2 «Специалити-блок»** — рекомендация партнёра внутри свёрнутого блока «Что попробовать здесь» для конкретного блюда (`dish_ids`).
- **Слот 3 «Inline-закреп»** (`slot="inline"` или туристические категории `exchange/sim/transfer/rental`) — первый пункт inline-выдачи `@бота` с пометкой `Реклама`, маршрутом, контактом и учётом `ad:views`.
- **Спонсорская карточка в топ-3 (`slot="top3"`)** — закреплённый блок партнёра вверху Rich-карточки (не дублируется в Слоте 1).
- **Купон за голос `👍`** (`coupon_on_vote: true`) — после новой отметки «был здесь» бот присылает промокод ближайшего партнёра (не чаще 1 раза в сутки на пару пользователь+оффер).
- **Еженедельные авто-отчёты (`bot/services/reports.py`)** — считает недельные дельты и CTR по снапшотам `ad:snap:{id}` и шлёт отчёт партнёру (если задан `partner_chat_id`) и сводку админу. Включается флагом `PARTNER_REPORT_ENABLED=true` (день/час — `PARTNER_REPORT_WEEKDAY` / `PARTNER_REPORT_HOUR`), ручной запуск: `/offers report [id | send]`.

Управление без редеплоя (админ): `/offers` (список + просмотры/клики/маршруты/промо/CTR + CPA-сводка),
`/offers add <json>`, `/offers toggle <id>`, `/offers del <id>`, `/offers report [id | send]`. Прайс-лист и шаблон отчёта для партнёров — в `docs/sales/`.

### 2. Декларативный CPA-слой (`bot/data/cpa.json`, `bot/services/cpa.py`, `/cpa`)

Базовые сети, шаблоны URL, `tp_promo_id` и порядок вывода задаются декларативно в `bot/data/cpa.json` (схема `cpa/2`, без хардкода сетей в Python) для 10 городов ЮВА: **Airalo**, **GetTransfer**, **Yesim**, **Tiqets**, **GetYourGuide**, **Tripster**, **Klook**.

- **Управление на лету (Redis, без SSH и рестарта):** `/cpa` (статус сетей и клики), `/cpa set <net> <https://url> [подпись RU | EN]` (поддерживает и добавление нового партнёра, которого нет в `cpa.json`), `/cpa off <net>` / `/cpa on <net>`, `/cpa del <net>`.
- **Запасной слой в `.env`:** `CPA_SHORT_URLS` (`airalo=https://...,gettransfer=...` или JSON), а также маркеры `CPA_TRAVELPAYOUTS_MARKER`, `CPA_TRAVELPAYOUTS_TRS`, `CPA_GYG_PARTNER_ID`, `CPA_AIRALO_REF`, `CPA_KLOOK_AID`.
- Приоритет резолва: `Redis (/cpa)` → прямая партнёрка (`direct_env`) → `CPA_SHORT_URLS` → `cpa.json` → `tp.media/r`.
- Все клики идут через callback `cpa:<city>:<network>` → инкремент в Redis (`cpa:views:*`, `cpa:clicks:*`) → прямая ссылка (новая ссылка из `/cpa set` сразу работает и в уже отправленных сообщениях).

### 3. Telegram Stars (косметика), серия и рефералы

**По умолчанию paywall ВЫКЛЮЧЕН (`QUOTA_ENABLED=false`, `FSQ_PREMIUM_ENABLED=false`)** — поиск полностью бесплатный.
Команда `/buy` при этом открывает витрину **100%-маржинальной Stars-косметики** (заморозка серии + «Угостить кофе» + бейдж `🌟 Друг бота` в `/me`). Админ при необходимости управляет пейволлом на лету командой `/money`: `/money` — статус, `/money on` / `/money off`, `/money free N`, `/money exempt off`.

- **Stars (XTR):** косметика/поддержка (`STARS_PRICE_FREEZE`, `STARS_PRICE_TIP_COFFEE`, `STARS_PRICE_TIP_SUPPORTER`), а при включённом `FSQ_PREMIUM_ENABLED=true` и `/money on` — пакеты поисков с платными рейтингами/фото и Pro (потолок `PRO_DAILY_LIMIT`).
- **Серия (streak):** день засчитывается за успешный поиск; награды за 3/7/14/30 дней; заморозка спасает серию при одном пропущенном дне.
- **Рефералы:** `t.me/<bot>?start=ref_<id>` (в `/me` и на `/buy`). Оба получают `REFERRAL_BONUS` после первого успешного поиска приглашённого; потолок `REFERRAL_MAX_REWARDED`.
- **Платежи:** `pre_checkout_query` проверяет цену и владельца, `successful_payment` идемпотентен (`payment:{charge_id}`). Возврат: `/refund <charge_id>`.

---

## Выдача и режимы `/layout`

Переключает админ на лету командой `/layout smart | rich | classic | compact` (по умолчанию `smart`):

- **`smart` (по умолчанию):**
  - Базовая выдача → **Rich Message** (`sendRichMessage`, Bot API 10.3): шапка с категорией и радиусом, 3 компактные мини-карточки со встроенными кнопками прямо под каждым заведением (`🗺 Карта` · `📤` · `👍` · `👎` · `🚫`, микросостояния обновляются на месте), свёрнутый аккордеон «Что попробовать здесь» со встроенными кнопками-ссылками (`style="link"`), партнёрский блок (цитата + 2 кнопки) и CPA-ряд.
  - Платная выдача в ЛС (при `FSQ_PREMIUM_ENABLED=true`) → **HTML-виджет** (`sendWidget`, Bot API 10.4, `bot/assets/widget_paid.html`, сжатый `zlib` level 9): вкладки `1 · 2 · 3` в песочнице QuickJS без запросов к серверу и мгновенные оценки через `widget_query` + `editMessageWidgetData`; в группах и при ошибке виджета — автоматический фолбэк на Rich Message.
- **`rich`:** Rich Message для всей выдачи (включая платную — со слайдшоу фото и таблицей сравнения).
- **`classic`:** заголовок и отдельные фото-карточки по одному сообщению на место (бывший `cards`).
- **`compact`:** одно HTML-сообщение со сворачиваемыми цитатами (`<blockquote expandable>`).

**Защита вёрстки:** длинные названия обрезаются с «…», короткое локальное название блюда идёт в `<tg-button style="link">`, перевод — с переносом строки снаружи; из внешних строк вычищаются bidi-символы, нулевая ширина и переводы строк, всё экранируется под HTML. Если клиент не поддерживает Rich Message — срабатывает текстовый фолбэк (`render_text_fallback`).

## Источники данных, кэш и лицензии

- **Один запрос — один провайдер.** Места разных источников в одной выдаче не смешиваются:
  правила Foursquare запрещают серверный кэш и интеграцию с материалом под share-alike (ODbL,
  то есть OSM).
- **Порядок базового поиска** — `BASE_PROVIDERS` (по умолчанию `overpass,overture,geoapify,fsq`):
  первый провайдер, давший ≥ 3 именованных места, иначе тот, у кого мест больше.
- **Foursquare (`FSQ_PREMIUM_ENABLED=false`):** бесплатный `base`-слой используется как живой фолбэк без серверного кэша (в Redis хранятся только `place_id` в отметках 👍/👎). Платные поля (`rating`/`photos`) запрашиваются только при `FSQ_PREMIUM_ENABLED=true`.
- **Overture Places** (`bot/utils/overture_api.py`) — локальная SQLite-база (~155 МБ, 0,52 млн заведений
  VN+TH на декабрь 2026). Обновляется раз в месяц (после релиза Overture ~16 числа) двумя способами:
  на VPS — скачиванием готового rolling-релиза `overture-latest` скриптом `deploy/overture/pull.sh`
  (без DuckDB, с проверкой `PRAGMA quick_check` и атомарной заменой `mv -f`), либо локальной сборкой
  через `scripts/overture_sync.py` (анонимный S3, ~10 мин и ~14 ГБ трафика, `pip install duckdb`). Лицензия
  CDLA Permissive 2.0 разрешает хранение и кэш (включая `place:meta:*` и Rich-карточки) — работает тем же
  механизмом, что и OSM-провайдеры. Данные: название (100%), координаты, тип/подкатегория, адрес (94–96% мест
  Вьетнама+Таиланда), без рейтингов и часов. Нет файла базы — провайдер просто пропускается.
  Свежесть — до месяца; закрытие места до пересборки ловится жалобами пользователей.
  Замер производительности: медиана запроса ~1 мс, p95 ~5 мс — на два порядка быстрее цели
  зеркала Overpass (p95 < 300 мс).
- **Overpass / Geoapify (OSM)** кэшируются по ячейке ~100 м (`OSM_CACHE_TTL`, сутки): запрос
  идёт из центра ячейки с запасом радиуса («вёдра» 600 и 1100 м), расстояния считаются от
  точки пользователя. Категория фильтруется на стороне провайдера и входит в ключ кэша.
- **Атрибуция** добавляется в выдачу и inline по провайдеру: «© OpenStreetMap contributors», «Powered by Geoapify · © OpenStreetMap contributors», «© Overture Maps Foundation» или «Powered by Foursquare».

## Своё зеркало Overpass (`deploy/overpass/`)

Чтобы не зависеть от нестабильных публичных серверов Overpass (HTTP 504 в плотных городах), в репозитории готов комплект развёртывания своего регионального зеркала на VPS ($5–7/мес):
- `deploy/overpass/docker-compose.yml` — контейнер `wiktorn/overpass-api` (`OVERPASS_META=no`, `OVERPASS_USE_AREAS=false`, `OVERPASS_SPACE=512MB`).
- `deploy/overpass/reinit.sh` — еженедельный blue-green пересбор дампа Geofabrik с фильтрацией через `osmium tags-filter` (только еда/кафе/бары) без минутных диффов и даунтайма.
- `deploy/overpass/bench.py` — замер задержки по контрольным точкам (целевой критерий GO: `p95 < 300 мс`).
- Подробная инструкция: `deploy/overpass/README.md`.

Альтернатива без зеркала — провайдер **Overture** (см. «Источники данных»): тот же слой «места без
рейтингов», но из локальной базы. Если зеркало Overpass не поднимается, порядок
`BASE_PROVIDERS=overture,geoapify,fsq` полностью рабочий: Overture закрывает базовый поиск,
а часы работы и свежесть даёт Geoapify/жалобы пользователей.

## Диагностика внешних сервисов

`/diag` (админ) или `docker compose exec telegram-bot python -m bot.diag` проверяют Redis,
Telegram, Foursquare, **каждое зеркало Overpass** (слоты `/status` + реальный запрос) и
Nominatim, с временем ответа и причиной ошибки. `/diag premium` проверяет и платные поля
Foursquare (расходует 1 Premium-вызов).

Остальные команды работают только из консоли (`docker compose exec telegram-bot python -m bot.diag …`):
`raw [lat lon [radius]]` — сырой ответ Foursquare (координаты, расстояния, адрес, `closed=`),
`cats [lat lon]` — категории заведений рядом, `dish <город:блюдо | слово> [lat lon]` — что найдёт
«Найти блюдо» (совпадения по радиусам и написаниям), `purge-meta [--apply]` — чистка `place:meta:*`
от мест не из OSM/Geoapify/Overture (без `--apply` только считает), `flush-cache [--apply]` — безопасный сброс
только кэша поиска/UI (`places:v5:*`, `region:v1:*`, `geo:v2:*`, `ui:r:*`) без потери голосов, жалоб, офферов и CPA-счётчиков.

**Overpass-фолбэк.** Серверы в `OVERPASS_URL` (через запятую) пробуются строго по очереди; не ответивший
уходит на паузу на 90 с, поэтому один сбой не тормозит каждый поиск; если на паузе все — Overpass пропускается мгновенно.

## Inline-режим

`@бот` в любом чате показывает **3 ближайших** места (по расстоянию). Выдача inline — всегда
базовая (на каждый символ идёт запрос — тратить Premium-кредиты нельзя); поиск ограничен по
времени (если не успел — «⏳ Ищу места…», а кэш наполняется в фоне).

Точка поиска (по порядку): геопозиция inline-запроса → последняя «моя» геопозиция, присланная
боту в диалоге (`user_lastloc`, живёт `LASTLOC_TTL_HOURS` = 6 ч) → подсказка «отправьте боту
геопозицию». Координаты, ссылка Google Maps или адрес в тексте запроса задают точку явно.

Токены в запросе (порядок любой):

- радиус: `200м`, `1км`, `1.5km`, `r1000` — значение «прилипает» вверх к 100 / 200 / 500 / 1000 м
  (иначе кэш по точке дробится; потолок `INLINE_MAX_RADIUS` = 1000); без токена — радиус из
  настроек пользователя (`user_prefs`, только допустимые значения), иначе `INLINE_DEFAULT_RADIUS`
  (200);
- слово `рядом` / `near` — «вокруг моей точки», ни на что не влияет (его можно не писать);
- категория: `кафе`, `бар`, `ресторан` (и `cafe`, `pub`, `restaurant`…);
- остальное — фильтр по названию или адрес. Пример: `@бот кафе 1км`.

Кнопка над выдачей показывает текущий радиус и ведёт в бота (`/start inline_help`) за справкой
со списком команд. Внутри inline выбрать точку на карте нельзя: работают геопозиция Telegram,
координаты или ссылка Google Maps в тексте и последняя точка, присланная боту.

Настройка в @BotFather (писать именно ему, не боту): `/setinline` — включить, затем отдельным
сообщением текст подсказки в поле ввода (например `500м · кафе · адрес · координаты`) — и
`/setinlinegeo` (Enable — иначе Telegram не передаёт геопозицию в inline-запросах). По имеющимся
сведениям, геопозицию inline передают только мобильные клиенты после разрешения пользователя;
Desktop — нет, поэтому нужен фолбэк на последнюю присланную боту точку.

## Сайт, SEO и автоматизация

Главный контент-актив проекта — **[гиды по локальной кухне 16 городов Вьетнама и Таиланда](https://nearbyninja.top/ru/guide/index.html)** (91 проверенное блюдо с описаниями, подсказками «как есть» и источниками; у большинства блюд — лицензионные фото, на `RU` / `EN` / `中文`). Вместе с лендингом, юридическими страницами и Mini App лаунчером (`site/app/index.html`) сайт [nearbyninja.top](https://nearbyninja.top) **собирается из репозитория автоматически** и выкладывается на GitHub Pages; руками ничего не публикуется.
Лендинг открывается специалитетами: витрина выверенных блюд с фото и атрибуцией (список id — `site/config.json` → `featured_dishes`, фолбэк — первые блюда городов) и вторая кнопка в герое ведут к гидам; в JSON-LD лендинга уходит и `ItemList` витрины.

- **Источники:** тексты — `site/content/{ru,en,zh}.json` (структуры RU и EN должны совпадать, это
  проверяется; `zh` активируется файлом `zh.json`), настройки — `site/config.json` (имя бота, адрес сайта, ссылки на канал/чат/
  поддержку, `money_enabled`, раздел `seo`), текст раздела «Покупки» — из локалей бота (`terms_text`), гиды —
  из `bot/data/specialties.json` и AI-кэша `site/generated/guides/{ru,en,zh}/`. **В гиды попадают только блюда `verified: true` со ссылками
  на источники**.
- **Сборка и SEO-пост-обработка (`seo/`):** базовая сборка `python -m scripts.build_site --out _site --check`
  (внутренние ссылки, title/lang, плейсхолдеры) + `python -m seo enhance --site _site` (JSON-LD, полный
  `hreflang` с `x-default`, `zh`-страницы, `sitemap.xml` с `lastmod`, OG-карточка, теги Яндекс/Baidu) +
  `python -m seo audit --dir _site` + `python -m seo indexnow` (уведомление Яндекса и Bing). Позиции
  забираются через `python -m seo rank --gsc api|yandex` (Search Console API и API Яндекс.Вебмастера,
  подробности — в `seo/README.md`).
- **Выкладка:** `.github/workflows/pages.yml` — при изменении сайта, словаря или локалей на `main`.
  Один раз включить: Settings → Pages → Build and deployment → Source: **GitHub Actions**.
  Продакшен-домен — `https://nearbyninja.top` (для форков без домена — `https://<владелец>.github.io/<репозиторий>/`);
  пропишите его в `site/config.json` (`site_url`) и в `.env` бота (`SITE_URL`).
- **Бот и сайт:** `/terms` и `/paysupport` добавляют ссылки на страницы сайта (на языке пользователя,
  zh → en) и, если задан `SUPPORT_URL`, на поддержку. Кнопка сайта ведёт в `t.me/<бот>?start=site_<язык>`;
  переходы считаются в статистике (`site_ru`, `site_guide_en`, …).
- **Профиль бота — тоже из репозитория:** `bot/data/bot_profile.json` (команды и описания на
  ru/en/zh) применяется при каждом старте (`setMyCommands`, `setMyDescription`,
  `setMyShortDescription`), без ручной работы в @BotFather. Остаются только настройки, у которых нет метода
  Bot API: режим inline и подсказка в его поле (`/setinline`).
- **Зависимости обновляются сами:** `.github/dependabot.yml` (pip и GitHub Actions).
- Политика конфиденциальности (`/{lang}/privacy.html`) и отдельное согласие на геолокацию (`/{lang}/consent.html`) — черновики владельца проекта, не юридическая консультация; фактические потоки и хранилища данных зафиксированы в [`docs/PRIVACY.md`](docs/PRIVACY.md).

## ИИ-конвейеры (Gemini API + OpenRouter фолбэком)

Рутина вынесена в GitHub Actions; модель только готовит текст, решение остаётся за человеком там,
где ошибка дорого стоит. Клиент — `scripts/ai/llm.py`: поддерживает прямой **Google Gemini API**
(`GEMINI_API_KEY`, нативный JSON-режим `responseMimeType: application/json`, автоподбор свежих
Flash-моделей из `GET /v1beta/models` при пустом `GEMINI_MODELS`) и **OpenRouter**
(`OPENROUTER_API_KEY`, цепочка `:free`-моделей). Режим `LLM_PROVIDER=auto` (по умолчанию) использует
Gemini основным и автоматически переключается на OpenRouter при сбое или исчерпании квоты.

| Конвейер | Когда запускается | Что делает | Кто решает |
|---|---|---|---|
| `announce.yml` | выпуск релиза (Releases → Publish) или вручную | пишет объявление RU+EN по заметкам релиза и темам коммитов | **по умолчанию подтверждение**: черновик приходит админу в бот с кнопками «✅ Опубликовать» / «❌ Отклонить»; режим `auto` — сразу в канал |
| `guide-post.yml` | раз в неделю или вручную (`city`) | готовит пост в Telegram-канал про гайд города (ротация городов с гайдами RU+EN) | подтверждение админа в боте (тот же механизм, что у `announce.yml`) |
| `dictionary.yml` | вручную (`workflow_dispatch`) | добавляет в словарь следующий город из `bot/data/city_backlog.json` (`mode=city`) либо `venue_tokens` (`mode=tokens`); модель отдаёт `sources: []`, реальные ссылки подбираются детерминированным поиском и **проверяются скачиванием** с отсевом стоп-листа (`bot/data/source_rules.json`, нужно ≥ 3 независимых домена) | pull request с `verified: false`; `true` ставит человек |
| `translate.yml` | изменение `bot/locales/*.json` или вручную (`langs=vi,th`) | переводит недостающие строки; проверяет плейсхолдеры `{x}`, HTML-теги, длину | pull request; новый язык подключается в боте отдельно |
| `seo-generate.yml` | push `bot/data/specialties.json` в `main` или вручную (`workflow_dispatch`) | догенерирует недостающие AI-гайды городов в `site/generated/guides/` (при `force=true` перегенерирует выбранные) | pull request на вычитку; после мёржа `pages.yml` выкладывает сайт сам |
| `seo.yml` | push в `main` (сайт/контент) и по расписанию | аудит локальной сборки (критика роняет job) и живого сайта + артефакт отчёта (`$0` COGS) | автоматически |
| `overture-sync.yml` | 19-го числа каждого месяца или вручную | собирает локальную SQLite-базу Overture Places (VN+TH) и публикует `overture_places.db.gz` + `overture_report.json` в rolling-релиз `overture-latest` (на VPS скачивается через `deploy/overture/pull.sh`) | автоматически |
| `project-snapshot.yml` | по расписанию или вручную | формирует сводный снимок проекта для LLM | автоматически |

**Переключатель объявлений.** Переменная репозитория `ANNOUNCE_MODE`: `approval` (по умолчанию) или
`auto`; при ручном запуске — поле `mode`. Для `approval` у бота должны быть `ADMIN_ID`, а у бота в `.env` —
`CHANNEL_ID`; для публикации бот должен быть администратором канала с правом писать посты.

**Настройка один раз:** Settings → Secrets and variables → Actions:
секреты `GEMINI_API_KEY` (рекомендуется) и/или `OPENROUTER_API_KEY`, а также `BOT_TOKEN`; `ADMIN_ID`,
`CHANNEL_ID` (`@username` канала) и при необходимости `GEMINI_MODELS`, `OPENROUTER_MODELS`,
`LLM_PROVIDER` (`auto` | `gemini` | `openrouter`) — в Secrets или Variables;
переменная `ANNOUNCE_MODE`. Для PR: Settings → Actions → General → «Allow GitHub Actions to
create and approve pull requests». Pull request, созданный от `GITHUB_TOKEN`, сам не запускает CI —
откройте его и нажмите Re-run (или используйте PAT).

**Ограничения бесплатных тарифов:** OpenRouter `:free` ограничен 20 запросами/мин и 50/сутки
(1000 после пополнения от $10), а часть бесплатных endpoint'ов может логировать запросы.
Поэтому конвейеры: делают минимум запросов (одна попытка на модель, одна повторная при невалидном
ответе), при исчерпании лимита завершаются без ошибки и ждут следующего запуска, и отправляют
модели **только содержимое репозитория** (заметки релиза, словарь, строки локалей) — никаких данных
пользователей. Модель без выхода в интернет может выдумывать ссылки: поэтому источники словаря
проверяются скачиванием, а не принимаются на веру.

Защита workflow: данные из событий GitHub попадают в скрипты только через `env`, а не в `run:`
(тест `test_ai` падает при `${{ … }}` внутри `run:`); секреты и токены не пишутся в логи и ошибки.

## Закрытые места

Foursquare отдаёт `date_closed` (закрыто навсегда) — такие места отбрасываются сами, до выбора
провайдера. У OSM/Geoapify/Overture такого признака нет, поэтому под местом есть кнопка **«🚫 Закрыто»**:
одна жалоба на человека и место; до набора порога (1 жалоба) место получает бейдж **«⚠️ Похоже, закрыто»**
и понижается в выдаче, а после `CLOSED_REPORTS_THRESHOLD` (2) жалоб разных людей
скрывается из выдачи на `CLOSED_TTL_DAYS` (60) дней, потом возвращается (временно закрытое
откроется, постоянно закрытое получит жалобы заново). У админа достаточно одной жалобы. Жалоба
засчитывается как отметка в награде (`VOTE_REWARD_*`). Защита от накрутки: не больше `CLOSED_DAILY_LIMIT`
(20) новых жалоб в день от одного человека; админ видит скрытые места командой `/closed` и снимает
скрытие `/unhide <place_id>`.

## Что попробовать здесь

Бесплатная карточка по кнопке «🍜 Что попробовать здесь» под выдачей: блюда и напитки города,
в радиус которого попала точка поиска (без внешних запросов и квоты). Данные —
`bot/data/specialties.json`: города (центр + радиус) и блюда с названием на местном языке,
описанием, подсказкой «как есть», вариантами написания для поиска (`search_tokens`) и ссылками
`sources`. Блюда с `verified: false` пользователям не показываются; `verified: true` допустим
только со ссылкой в `sources`. Для просмотра черновика — `SPECIALTIES_SHOW_UNVERIFIED=true`
(непроверенные блюда помечаются бейджем `⏳ не подтверждено`).

```bash
BOT_TOKEN=x FSQ_API_KEY=x python -m scripts.test_specialties путь/к/словарю.json   # проверка схемы
BOT_TOKEN=x FSQ_API_KEY=x python -m scripts.merge_specialties review.json [--write] # влить ответ ИИ
```

Слияние никогда не меняет `verified` и не удаляет блюда: `removals` только перечисляются.
`additions` для города, который в словаре уже есть, работают как обновление блюд по `id`; поля
`verification` и `youtube_evidence` в словарь не попадают — `--evidence-out docs/specialties-evidence/<версия>.json`
кладёт их отдельно (доказательная база — сотни КБ, в образ Docker она не едет; в отчёте слияния
видно, сколько ссылок убрано и добавлено у каждого блюда).
Необязательные поля: `title_en` / `short_desc_en` / `how_to_eat_en` (без них en/zh показывают русский
текст), `venue_tokens` (см. «Найти блюдо») и `locality_type` — связь блюда с городом: `city_origin`
(родом отсюда), `city_specialty` (отличает город), `local_favorite` (любимое местное, не отсюда),
`regional` (региональное), `generic` (общенациональное). По нему карточка ставит местные блюда выше
общих, а при переполнении (`MAX_DISHES`) отбрасывает общие первыми; нет поля — как `city_specialty`.
Версия схемы остаётся `1.0`: поле необязательное, старые словари остаются корректными.

## Найти блюдо

Под карточкой «Что попробовать здесь» у каждого блюда есть кнопка «🔎 …»: она запускает поиск
заведений с этим блюдом вокруг текущей точки **в радиусе, выбранном пользователем**; если таких мест
меньше трёх, радиус расширяется (100 → 200 → 300 → 500 → 1000, но не дальше полноты данных
провайдера) и над выдачей показывается пометка. То же работает по тексту: если в чате написать
название блюда своего города (`pho bo`, `Bún chả`, `cơm tấm`), бот ищет его вокруг текущей точки; в
inline `@бот pho bo` фильтрует ближайшие места так же, без учёта диакритики (Phở = Pho).

Как это устроено и чем ограничено:

- Поиск идёт по **названию, категории (`primary_type`, `raw_categories` Overture/Geoapify) и OSM-тегу
  `cuisine`** (общий хелпер `textnorm.place_dish_text()` с заменой разделителей `_.;/,|` на пробелы —
  работает одинаково в основном поиске, inline, `bot.diag dish` и `scripts/audit_venue_tokens.py`);
  меню мы не знаем — в выдаче так и сказано. Критерий — узкие слова `venue_tokens` блюда (то, что
  встречается в названиях и тегах заведений: «pho», а не «pho bo»); если поля нет, берутся
  `search_tokens` — полнота при этом заметно ниже. Широкие `cuisine_tags` из словаря (`vietnamese`,
  `seafood`, `street_food`…) намеренно **не** используются в матчинге, чтобы не засорять выдачу. У всех
  подтверждённых блюд (`verified: true`) заполнен `venue_tokens` (сверка по живым вывескам и OSM `cuisine` —
  `scripts/audit_venue_tokens.py` и `bot.diag dish`). Латиница
  сравнивается целыми словами («pho» не найдёт «Phong Lan»), тайский — подстрокой.
- Это базовый слой: данные текущего провайдера (Geoapify/Overpass/Overture из кэша, FSQ живой), без платных
  рейтингов и без отдельных запросов под блюдо. Квота как у базового поиска, настройки
  пользователя (радиус, рейтинг, категория) поиск блюда не меняет.
- Закрытые места, «битые пины», дубли и чужие регионы чистятся так же, как в обычной выдаче.
- Диакритика различает слова: «Phố» (улица) не считается «Phở» (суп), а «Pho 10» и «Phở Hòa» —
  считаются (`textnorm.matches` со `spellings` блюда; тайский и прочие письма — подстрокой, как раньше).
  Цена: название с ошибочным знаком («Bún Chã») блюдом не засчитывается.
- Поиск блюда грузит Geoapify «глубоко»: `GEOAPIFY_DISH_LIMIT` мест (300 по умолчанию, макс. 500;
  стоит 1 кредит + 1 за каждые 20 мест, ~16 кредитов при 300), отдельный кэш `places:v5` (в ключе
  провайдер `geoapify:deep`). Обычный поиск по-прежнему берёт 100. Набор всё равно может упереться
  в лимит — тогда у выдачи `truncated=True`, а `diag dish` пишет «НАБОР ОБРЕЗАН». Проверка на живых
  данных: `python -m bot.diag dish hanoi:pho_bo_hanoi`, все блюда города — `python -m bot.diag dishes hanoi`,
  пакетная сверка `venue_tokens` по вывескам и OSM `cuisine` локального зеркала Overpass —
  `python -m scripts.audit_venue_tokens --country VN --overpass-url http://127.0.0.1:8088/api/interpreter`.
  Если обрезка остаётся частой — понадобится целевой запрос провайдеру по названию (у Geoapify есть
  параметр `name`; как он сопоставляет названия, не проверено).

## Категории

На экране параметров — ряд «Всё / Кафе / Рестораны / Бары» (запоминается в `user_prefs`).
Для Geoapify и Overpass категория фильтруется на стороне провайдера и входит в ключ кэша; у
Foursquare фильтр локальный — по названию категории (ru/en/zh/vi/th), поэтому он не тратит запросы.
Места с неопознанной категорией (пекарни без метки, отели и т. п.) показываются только в режиме «Всё».

---

## Произвольная точка поиска

Искать можно не только «рядом со мной». Где задать точку: 📎 → «Геопозиция» → выбрать любое
место на карте; или написать адрес/название места; или прислать координаты / ссылку Google Maps
(в т.ч. короткую `maps.app.goo.gl`); или переслать место (venue). Кнопка «🗺 Другая точка» на
экране параметров подсказывает варианты, «📍 Рядом со мной» возвращает назад.
«Домашняя» геопозиция при выборе временной точки не перезаписывается; в выдаче и на экране
параметров видно, где идёт поиск. Адреса ищутся через OpenStreetMap Nominatim (текст запроса
уходит на их сервер; `GEOCODER_ENABLED=false` отключает). Полноценный выбор точки внутри
Telegram-интерфейса без «скрепки» возможен только через Mini App — отдельный этап.

## Отметки «был здесь»

👍/👎 под карточкой. Один голос на пользователя и место (можно передумать). Для мест без
рейтинга провайдера в карточке показывается народный рейтинг `🥷 N% (голоса)`, а для ранжирования
используется сглаживание Лапласа `5·(👍+1)/(👍+👎+2)`. Чтобы дотянуть место до порога «4.0+», нужно не меньше трёх
одобрительных отметок подряд; отрицательные и нейтральные оценки `≤ 2.5` (`👎 ≥ 👍`, например `0👍 1👎` = `1.67`
или `1👍 1👎` = `2.50`) не всплывают выше неоценённых мест и уходят в конец выдачи. Награда: каждые
`VOTE_REWARD_EVERY` новых отметок — +1 бонусный поиск (не больше `VOTE_REWARD_DAILY_CAP` в день).

## Ссылки «на карту» и «поделиться»

В Google Maps URL нет радиуса или границ, а `/@lat,lon,zoom` задаёт лишь центр карты: если по
тексту ничего не нашлось рядом, Google ищет по всему миру и подсовывает тёзку (например, в
Китае). Поэтому у места с названием ссылка ищет по тексту «название, адрес, город» (город — из
адреса или поля `locality` провайдера) и центрируется на координатах; у безымянных мест и у
названий с иероглифами (главный источник тёзок) ссылка идёт по координатам — точный пин без
карточки Google. Place ID Google у нас нет. 📤 открывает выбор получателя с названием, адресом,
ссылкой на карту и реферальной ссылкой на бота.

## Метрики качества

`/stats` (админ) показывает: долю поисков с тремя местами, без рейтинга, с «добором», из кэша,
число обращений к API (прокси стоимости), сбои Foursquare, использование OSM-фолбэка, число
случаев «недоступно», долю поисков с рейтингами, среднее время ответа и **`p95` задержки по провайдерам**.
Статистика рекламных слотов и CPA — в `/offers`. Одинаковые параллельные запросы к OSM-провайдерам с
промахом кэша объединяются (один вызов API); Foursquare всегда живой, без объединения.

---

## Публичный Web API (`bot/web_api/`) и виджет Finder

На страницах городских гайдов (`/{lang}/guide/<city>.html`) работает интерактивный поиск блюд и заведений без регистрации и зависимости от Telegram (`site/static/finder.css` и `site/static/finder.js`): список до 3 заведений загружается сразу (List-First), а интерактивная карта MapLibre GL (`tiles.openfreemap.org`) подгружается лениво только по запросу пользователя (`$0` COGS: без платных API-ключей и квот на просмотры карты).

- **Сервис Compose (`web-api`):** запускается командой `python -m bot.web_api` (OpenAPI 3.1 доступен на `/openapi.json`), монтирует `./bot/data:/app/bot/data:ro`, использует **только внутренний `expose: ["8080"]`** (без публикации `ports:` наружу — подключайте `cloudflared` или локальный reverse-proxy).
- **Эндпоинты:** `GET /v1/health`, `GET /v1/cities?lang=`, `GET /v1/specialties`, `POST /v1/search` (и `GET /v1/search` для совместимости OpenAPI), `POST /v1/events` (включая агрегированные `pageview` от `site/static/kit.js`).
- **Изоляция провайдеров и Redis:** по умолчанию `WEB_API_PROVIDERS=overpass,overture`, `WEB_API_DEGRADED_PROVIDERS=overture,overpass` (`fsq` и `mapbox` заблокированы жёстко; `geoapify` исключается при отказе Redis). Счётчики, статистика поисков и просмотров (TTL 90 дней, отображается в `/stats` отдельным блоком «🌐 Веб-поиск») и rate limit (по эфемерному суточному HMAC-SHA256 от IP, сырой IP в Redis не пишется) пишутся строго в отдельные ключи `web:rl:*`, `web:stats:*`, `web:ad:served:*`, `web:cpa:served:*`, `web:ad:views:*`, `web:ad:clicks:*`, `web:cpa:views:*`, `web:cpa:clicks:*` (ключи бота не затрагиваются).
- **Настройки (`bot/config.py`, `.env.example`):** `WEB_API_HOST`, `WEB_API_PORT`, `WEB_API_CORS_ORIGINS`, `WEB_API_PROVIDERS`, `WEB_API_DEGRADED_PROVIDERS`, `WEB_API_RATE_LIMIT_PER_MIN`, `WEB_API_TRUSTED_PROXIES`, `WEB_API_REAL_IP_HEADER`, `WEB_API_COVERAGE_FACTOR`, `WEB_API_MIN_COVERAGE_KM`, `WEB_API_BOT_USERNAME`.
- **Приватность (см. [`docs/PRIVACY.md`](docs/PRIVACY.md)):** `uvicorn` работает с `access_log=False`, свой middleware логирует только метод, путь (без query string и координат), статус и длительность; `finder.js` запрашивает явное отдельное согласие (`/{lang}/consent.html`) до вызова геолокации, округляет координаты в браузере (~11 м) и шлёт `POST /v1/search` без координат в URL. Сторонние cookie-трекеры (Яндекс.Метрика и др.) и Google Fonts отключены; визиты считает обезличенный `site/static/kit.js`.
- **Обнаружение ИИ-краулерами:** при сборке сайта генерируется компактный `llms.txt` со ссылками на гайды, Telegram-бота и `{web_endpoint}/openapi.json`.

### Публикация `api.nearbyninja.top` через Cloudflare Tunnel (`docker-compose.override.yml`)

Чтобы туннель управлялся вместе с остальными контейнерами и автоматически поднимался после перезагрузки VPS и `docker compose up -d --build`:

1. Скопируйте шаблон override-файла (он уже в `.gitignore`):
   ```bash
   cp docker-compose.override.yml.example docker-compose.override.yml
   ```
2. Добавьте в `.env`:
   ```env
   WEB_API_TRUSTED_PROXIES=127.0.0.1/32,172.16.0.0/12
   WEB_API_REAL_IP_HEADER=CF-Connecting-IP
   CLOUDFLARED_TOKEN=eyJ...   # токен туннеля из Cloudflare Zero Trust (передаётся через env TUNNEL_TOKEN)
   ```
3. В **Cloudflare Zero Trust → Networks → Tunnels → Public Hostname** добавьте маршрут:
   - Hostname: `api.nearbyninja.top`
   - Service URL: `http://web-api:8080`
   - NS-серверы зоны `nearbyninja.top` должны быть делегированы на Cloudflare: запись `api` — **Proxied** (оранжевое облако), записи GitHub Pages (`@` A/AAAA, `www` CNAME) — **DNS only** (серое облако) либо режим SSL **Full (strict)**.
4. Примените и проверьте:
   ```bash
   docker compose up -d
   docker compose ps
   curl -i https://api.nearbyninja.top/v1/health
   ```

---

## Проверки

```bash
pip install -r requirements-dev.txt fakeredis==2.40.0
ruff check bot/ scripts/ seo/gsc.py seo/ywm.py seo/config.py seo/enhance.py
export BOT_TOKEN=1:x ADMIN_ID=1 FSQ_API_KEY=x
python -m scripts.smoke                    # нужен Redis на localhost:6379
python -m scripts.test_inline              # inline, радиусы, настройки (на fakeredis)
python -m scripts.test_providers           # провайдеры, кэш, чистка данных, расширение радиуса, жалобы
python -m scripts.test_dedup               # дедупликация
python -m scripts.test_specialties         # словарь и карточка «Что попробовать здесь»
python -m scripts.test_site                # сборка сайта, llms.txt, виджет Finder и идемпотентность seo enhance
python -m scripts.test_venue_filter        # отсев нецелевых заведений
python -m scripts.test_bot_profile         # профиль бота, ссылки в /terms и /paysupport
python -m scripts.test_ai                  # ИИ-конвейеры (без сети: заглушки)
python -m scripts.test_privacy             # /deleteme и удаление данных пользователя
python -m scripts.test_dish_matching       # матчинг блюд по названиям и диакритике
python -m scripts.test_dictionary          # валидация и слияние словаря специалитетов
python -m scripts.test_cards_ui            # Rich Messages, HTML-виджет, фолбэк и микросостояния
python -m scripts.test_offers              # B2B-слоты, CPA-ссылки, top3, купон за 👍, /offers
python -m scripts.test_community           # народный рейтинг %, «Похоже, закрыто», flush-cache
python -m scripts.test_sprint6             # Stars-косметика без paywall и аудит экспансии городов
python -m scripts.test_admin_help          # реестр админ-команд и персональное меню /admin
python -m scripts.test_venue_tokens_audit  # сверка venue_tokens по вывескам и OSM cuisine Overpass
python -m scripts.test_overture            # локальная SQLite-база Overture, умный выбор радиуса и хранение
python -m scripts.test_web_api             # публичный Web API, изоляция провайдеров, доверенные прокси, rate limit
python -m scripts.city_audit               # чек-лист готовности городов (--live — живой Overpass)
```

Те же шаги выполняет CI (`.github/workflows/ci.yml`).

## Известные ограничения

- Категории Foursquare: новый API принимает только 24-символьные ID (числовые вроде 13065 дают HTTP 400). Используется родитель «Dining and Drinking»; если и он отвергнут — запрос без фильтра и отбор по названию категории.
- Публичные зеркала Overpass нестабильны (часть недоступна с некоторых VPS): проверяйте `/diag`;
  для коммерческого трафика нужен свой или платный Overpass.
- Адреса Foursquare в провинциях Вьетнама могут быть записаны по старому административному
  делению (до реформы 2025); сверка региона лишь переставляет такие места в конец выдачи.
- Места из Foursquare и OSM — разные `place_id`: отметки и жалобы не переносятся между ними.
- `rating`/`stats` — расширенные поля Foursquare; их доступность зависит от тарифа ключа.

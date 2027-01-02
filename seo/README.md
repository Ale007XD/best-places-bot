# seo/ — SEO-движок NearbyNinja

Пакет расширяет сборку сайта (`scripts/build_site.py`) и живёт в духе проекта: **$0 COGS** —
LLM через ту же основу `scripts/ai/llm.py` (OpenRouter / Gemini free-тарифы), живые
автоподсказки Google, DuckDuckGo, Яндекса и Baidu вместо платных API, Search Console вместо
парсинга выдачи, счётчик Метрики и меты верификации как секреты CI. Без ключей движок не
падает — деградирует до шаблонов и офлайн-режима.

## Команды

```
python -m seo generate [--cities id …] [--langs ru,en,zh] [--force] [--dry-run]
python -m seo enhance  [--site _site] [--today [ISO-дата]]   # без значения — сегодня
python -m seo keywords [--refresh] [--out seo/keywords] [--min-score 30]
python -m seo audit    (--site URL | --dir _site) [--report файл.md]
python -m seo rank     --gsc экспорт.csv [--prev прошлый.csv] [--keywords seo/keywords]  # или --gsc api|yandex [--days 28]
python -m seo report   [--site URL | --dir _site] [--gsc экспорт.csv] [--out файл.md]
python -m seo indexnow --write-key --site _site | --submit [--dry-run]
```

## Модули

| Модуль         | Назначение |
|----------------|------------|
| `config.py`    | site/config.json + языки (zh активируется файлом `site/content/zh.json`) + города с verified-блюдами |
| `llm.py`       | обёртка над `scripts.ai.llm` (OpenAI-совместимый OpenRouter → Gemini fallback), None без ключей |
| `prompts.py`   | промпты гайдов (ru/en/zh) и перевода карточек блюд; в промптах только контент репозитория |
| `generated.py` | кэш AI-контента `site/generated/guides/<lang>/<city>.json` + строгая схема |
| `generate.py`  | генерация гайдов: LLM → шаблон → кэш; результат коммитится, деплой LLM не зовёт |
| `render.py`    | каркас страниц, совместимый с build_site (те же CSS-классы) + hreflang/OG/JSON-LD; hreflang/переключатель — только на реально существующие языковые версии страницы |
| `enhance.py`   | пост-обработка `_site`: JSON-LD, полный hreflang с x-default, zh-страницы, sitemap с lastmod, og-карточка, теги Яндекс/Baidu; город без zh-кэша живёт на ru/en |
| `engines.py`   | поисковики вне Google: верификация Яндекс.Вебмастера/Baidu, счётчик Метрики, meta keywords (zh), подсказки Яндекса/Baidu, push-URL в Baidu |
| `keywords.py`  | карта ключей: город × интент × язык + живые автоподсказки (Google/DDG/Яндекс/Baidu) + оценка приоритета 0–100 |
| `audit.py`     | 35+ проверок в 9 категориях; exit 1 при критике — для CI |
| `rank.py`      | позиции: разбор экспорта Search Console (RU/EN-шапки) + покрытие картой ключей; `--gsc api` — Search Analytics API напрямую (seo/gsc.py), `--gsc yandex` — API Яндекс.Вебмастера (seo/ywm.py); SerpAPI (Google/Яндекс/Baidu) опционально |
| `report.py`    | сводный Markdown: аудит + ключи + позиции + чек-лист |
| `indexnow.py`  | уведомление Яндекса и Bing об адресах сайта по протоколу IndexNow (`--write-key`, `--submit`) |

## Окружение

| Переменная           | Модули    | Смысл |
|----------------------|-----------|-------|
| `GEMINI_API_KEY`     | generate  | Google AI Studio: основной бесплатный LLM |
| `OPENROUTER_API_KEY` | generate  | OpenRouter (OpenAI-совместимый): запасной LLM |
| `LLM_PROVIDER`       | generate  | auto (по умолчанию) \| gemini \| openrouter |
| `GEMINI_MODELS`, `OPENROUTER_MODELS` | generate | цепочка моделей через запятую |
| `SEO_LANGS`          | все       | принудительный набор языков, напр. `ru,en` |
| `SERPAPI_KEY`        | rank      | прямой чек позиций (без ключа — режим GSC) |
| `GSC_SA_JSON`        | rank      | JSON-ключ сервисного аккаунта Google — путь к файлу или сам JSON (секрет CI): режим `--gsc api` без ручной выгрузки CSV (или site/config.json → seo.gsc_sa_file, только путь) |
| `YANDEX_WEBMASTER_TOKEN` | rank  | OAuth-токен Яндекса с правом webmaster:hostinfo: режим `--gsc yandex` (только окружение — секрет) |
| `YANDEX_WEBMASTER_HOST`  | rank  | host_id сайта в Вебмастере (`https:example.com:443`), если автоподбор по site_url не подходит (или seo.yandex_webmaster_host) |
| `GSC_OPENSSL_BIN`    | rank      | путь к openssl для подписи JWT (Windows; по умолчанию openssl из PATH) |
| `YANDEX_VERIFICATION`| enhance   | содержимое meta-тега из Яндекс.Вебмастера (подтверждение владения) |
| `YANDEX_METRICA_ID`  | —         | отключён (zero-cookie политика, см. `docs/PRIVACY.md`; вместо него — `kit.js` → `POST /v1/events`) |
| `BAIDU_VERIFICATION` | enhance   | содержимое meta baidu-site-verification (ziyan.baidu.com) |
| `BAIDU_PUSH_TOKEN`   | enhance   | токен Baidu push API — отправка URL после сборки (нужен сайт, доступный из КНР) |
| `INDEXNOW_KEY`       | indexnow  | публичный ключ протокола IndexNow (или `site/config.json` → `seo.indexnow_key`) |

Те же настройки без CI кладутся в `site/config.json` → раздел `"seo"`, плюс `head_metas` —
произвольные меты для любых других консолей (Sogou, 360 и т.п.). Окружение сильнее конфига.

Настройка `--gsc api` (rank, Google): в Google Cloud создать сервисный аккаунт и JSON-ключ
(`GSC_SA_JSON`: путь к файлу вне репозитория или сам JSON секретом CI), в Search Console добавить
e-mail аккаунта в пользователи ресурса с правом «Просмотр и анализ». Движок сам подпишет JWT
(RS256, openssl) и снимет снапшот `seo/reports/gsc-api-<дата>.csv` — формат ручного экспорта.
API не отдаёт анонимизированные (редкие) запросы: сумма показов меньше, чем в интерфейсе GSC.

Настройка `--gsc yandex` (rank, Яндекс): oauth.yandex.ru → приложение с правом
«Яндекс.Вебмастер: получение информации о сайте» → OAuth-токен (`YANDEX_WEBMASTER_TOKEN`, ~год).
Снапшот `seo/reports/ywm-api-<дата>.csv` (топ до 3000 запросов), отчёт `rank-yandex-<дата>.md`.
Для github.io Вебмастер считает статистику по хосту целиком (все проекты ale007xd.github.io) и
требует подтверждения на корне хоста — свой домен снимает оба ограничения.

В API-режиме без `--prev` динамика считается к прошлому снапшоту того же источника. Оба API
бесплатны — схема остаётся $0. `report --gsc api|yandex` работает так же, как rank.

Данные пользователей в SEO-конвейер не попадают: в промпты идут только тексты репозитория
(словарь блюд, контент сайта) — правило из `scripts/ai/llm.py`.

## Схема кэша `site/generated/guides/<lang>/<city>.json`

```json
{
  "city_id": "nha_trang", "lang": "zh", "generated_at": "2026-12-19",
  "intro": "2–3 предложения о еде в городе",
  "meta_title": "до 70 знаков", "meta_description": "до 170 знаков",
  "faq": [{"q": "…", "a": "…"}],
  "dishes_zh": {"bun_ca_nha_trang": {"title": "…", "desc": "…", "tip": "…"}}
}
```

`dishes_zh` — только для zh: в `bot/data/specialties.json` китайских полей нет и валидатор
их не примет, поэтому zh-тексты блюд живут здесь. Файлы кэша коммитятся: сборка и деплой
(GitHub Pages) не тратят квоту LLM.

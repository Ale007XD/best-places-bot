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
python -m seo rank     --gsc экспорт.csv [--prev прошлый.csv] [--keywords seo/keywords]
python -m seo report   [--site URL | --dir _site] [--gsc экспорт.csv] [--out файл.md]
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
| `rank.py`      | позиции: разбор экспорта Search Console (RU/EN-шапки) + покрытие картой ключей; SerpAPI (Google/Яндекс/Baidu) опционально |
| `report.py`    | сводный Markdown: аудит + ключи + позиции + чек-лист |

## Окружение

| Переменная           | Модули    | Смысл |
|----------------------|-----------|-------|
| `GEMINI_API_KEY`     | generate  | Google AI Studio: основной бесплатный LLM |
| `OPENROUTER_API_KEY` | generate  | OpenRouter (OpenAI-совместимый): запасной LLM |
| `LLM_PROVIDER`       | generate  | auto (по умолчанию) \| gemini \| openrouter |
| `GEMINI_MODELS`, `OPENROUTER_MODELS` | generate | цепочка моделей через запятую |
| `SEO_LANGS`          | все       | принудительный набор языков, напр. `ru,en` |
| `SERPAPI_KEY`        | rank      | прямой чек позиций (без ключа — режим GSC) |
| `YANDEX_VERIFICATION`| enhance   | содержимое meta-тега из Яндекс.Вебмастера (подтверждение владения) |
| `YANDEX_METRICA_ID`  | enhance   | номер счётчика Яндекс.Метрики (сниппет на все страницы, webvisor выкл) |
| `BAIDU_VERIFICATION` | enhance   | содержимое meta baidu-site-verification (ziyan.baidu.com) |
| `BAIDU_PUSH_TOKEN`   | enhance   | токен Baidu push API — отправка URL после сборки (нужен сайт, доступный из КНР) |

Те же настройки без CI кладутся в `site/config.json` → раздел `"seo"`, плюс `head_metas` —
произвольные меты для любых других консолей (Sogou, 360 и т.п.). Окружение сильнее конфига.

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

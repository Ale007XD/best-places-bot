# Автопостинг в соцсети (Волна 1, $0 COGS)

Модуль `scripts/social` генерирует **3-слайдовые JPEG-карусели (1080×1350, 4:5)** по проверенным блюдам из `bot/data/specialties.json` и публикует их через официальные бесплатные API: **Telegram**, **ВКонтакте**, **Threads** и **Instagram**.

В рантайм бота (`requirements.txt`) новые зависимости **не добавляются**: `scripts/social` работает на стандартной библиотеке Python (`urllib`) + `Pillow` (ставится только в CI и в `.github/workflows/social-post.yml`).

## Что внутри карусели

1. **Слайд 1 (обложка):** полноформатное фото блюда (из `site/static/featured/` или `image.url` Wikimedia Commons), плашка с городом/страной, название блюда, местное название и подпись автора по лицензии CC. Если фото недоступно — аккуратная запасная карточка в стиле `scripts/seo_og.py`.
2. **Слайд 2 (карточка-гид):** название в меню («Покажите в кафе»), краткое описание («Что это») и совет («Как есть»).
3. **Слайд 3 (CTA):** как за 1 тап найти 3 места рядом через `@NearbyNinjaBot`.

Все слайды сохраняются как baseline RGB JPEG (`< 8 МБ`) для полной совместимости с парсером Meta.

## Локальные команды

```bash
# Список подходящих блюд (с фото) и текущее блюдо по ротации
python -m scripts.social list --lang ru

# Собрать 3 слайда и _social/manifest.json (без сети, если фото есть локально)
python -m scripts.social render --dish hanoi:pho_bo_hanoi --lang ru --out _social --no-photo-fetch

# Сухой прогон публикации (ничего не отправляет)
python -m scripts.social publish --manifest _social/manifest.json --dry-run

# Безопасное превью: шлёт слайды и черновики текстов только админу в Telegram
TELEGRAM_BOT_TOKEN=... ADMIN_ID=... python -m scripts.social publish --manifest _social/manifest.json --mode preview

# Автоматическая публикация на настроенные площадки (незаполненные пропускаются)
python -m scripts.social publish --manifest _social/manifest.json --mode auto --targets telegram,vk,threads,instagram

# Продление долгосрочного токена Threads (раз в ~60 дней)
THREADS_ACCESS_TOKEN=... python -m scripts.social refresh-threads-token
```

## Настройка площадок (GitHub Secrets / Variables)

Workflow `.github/workflows/social-post.yml` запускается по понедельникам и четвергам в **06:00 UTC (13:00 по Хошимину)** на **английском (`en`)** по умолчанию; русский (`ru`) можно запускать вручную через *Actions → social-post → Run workflow → lang: ru*.

В раннере автоматически ставится `fonts-noto-core`, поэтому локальные названия блюд на **тайском, вьетнамском, ланкийском (сингальском и тамильском) и балийском** рендерятся без квадратов `□□`.

По умолчанию переменная `SOCIAL_POST_MODE` не задана, поэтому плановые запуски работают в режиме **`preview`** (слайды сохраняются в артефакт run и приходят в личку `ADMIN_ID` в Telegram). Чтобы включить реальный автопостинг по расписанию, добавьте Repository Variable:

- `SOCIAL_POST_MODE` = `auto`

### 1. Telegram
- `BOT_TOKEN` (секрет) — уже используется в `guide-post.yml`.
- `ADMIN_ID` (секрет или variable) — для режима `preview`.
- `CHANNEL_ID` (секрет или variable) — `@username` или `-100...` для режима `auto` (бот должен быть админом канала).

### 2. ВКонтакте (самый быстрый старт)
1. В сообществе ВК: *Управление → Работа с API → Ключи доступа → Создать ключ* (права: `wall`, `photos`).
2. Добавьте в GitHub Secrets:
   - `VK_GROUP_ID` — числовой ID сообщества (без минуса).
   - `VK_ACCESS_TOKEN` — токен сообщества.

### 3. Threads API (Meta)
1. Создайте приложение на `developers.facebook.com`, подключите продукт **Threads API**, выдайте разрешение `threads_content_publish` и пройдите App Review (для продакшн-доступа).
2. Получите долгосрочный токен (60 дней) и добавьте:
   - `THREADS_USER_ID` (variable или secret).
   - `THREADS_ACCESS_TOKEN` (secret).
3. Продлевать токен можно командой `python -m scripts.social refresh-threads-token --show-token`.

Ограничения API, которые учитывает скрипт:
- Лимит Threads: **500 символов** (эмодзи считаются по весу байтов UTF-8 — тексты автоматически подрезаются с сохранением ссылок и атрибуции CC).
- Не более **5 ссылок** в посте.
- `topic_tag` очищается от точек и амперсандов и ограничивается 50 знаками.

### 4. Instagram Graph API (Meta)
1. Переведите аккаунт Instagram в **Business / Creator** и привяжите его к **Facebook Page**.
2. В Meta Developer App подключите **Instagram Graph API** с правами `instagram_basic` и `instagram_content_publish`.
3. Добавьте:
   - `IG_USER_ID` (variable или secret).
   - `IG_ACCESS_TOKEN` (secret).
   - `IG_GRAPH_VERSION` (variable, по умолчанию `v22.0`).

В тексте Instagram ссылки не кликабельны, поэтому подпись ведёт на `@NearbyNinjaBot` и `nearbyninja.top` (без сырых query-хвостов).

## Бесплатный HTTPS-хостинг слайдов для Meta ($0)

Threads и Instagram не принимают бинарную загрузку JPEG — им нужен публичный HTTPS-адрес с заголовком `Content-Type: image/jpeg`.

Если `SOCIAL_MEDIA_BASE_URL` не задан, workflow `.github/workflows/social-post.yml` в режиме `auto` при наличии `IG_ACCESS_TOKEN` или `THREADS_ACCESS_TOKEN` автоматически выкладывает текущие слайды `_social/` в отдельный **single-commit orphan branch `social-media`** (основную ветку `main` не засоряет и историю не раздувает) и передаёт Meta ссылки вида:

```
https://raw.githubusercontent.com/<owner>/<repo>/social-media/<lang>/<city_id>/<dish_id>/slide_1.jpg
```

Перед отправкой в Meta скрипт выполняет `HEAD`-проверку каждого URL (`200 OK` + `image/jpeg`). При желании можно указать свой CDN/S3/R2 через `SOCIAL_MEDIA_BASE_URL`.

## Аналитика переходов

Ссылки на бота содержат метки формата `?start=soc_<площадка>_<город>`:
- `soc_tg_<city_id>` — Telegram
- `soc_vk_<city_id>` — ВКонтакте
- `soc_th_<city_id>` — Threads

В `bot/handlers/user_handlers.py` переходы с `soc_*` пишутся в дневной Redis-счётчик `stats:features:social:<YYYY-MM-DD>`.

## Атрибуция фото (Wikimedia Commons)

Если у блюда в `bot/data/specialties.json` заданы `image.author` и `image.license`, подпись вида `Фото: <author> (<license>)` автоматически добавляется и в нижний угол слайда 1, и в текст поста на всех площадках.

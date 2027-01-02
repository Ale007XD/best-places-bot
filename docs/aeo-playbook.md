# AEO Playbook NearbyNinja — Этапы 3 и 4 (внешняя видимость и бенчмарк)

Практическое руководство по росту видимости [`nearbyninja.top`](https://nearbyninja.top) и `@NearbyNinjaBot` в AI-поиске (ChatGPT Search, Perplexity, AI Overviews) и проверке результатов без платных сервисов (`$0 COGS`).

Связка с уже выполненными этапами:
- **Этап 1 (`8d8efaf`)**: фразы официанту на всех 48 гайдах, сквозная атрибуция `web_*` / `site_guide_{lang}_{city}` / `utm_source → cg|px|cl|gg|ya|bg|rd`, статистика `web:stats:dishes:*`, честный `dateModified` + `publisher`, `operatingSystem: ["Web", "Telegram"]`, `OAI-SearchBot` в `robots.txt`.
- **Этап 2 (`55431c0`)**: 15 самостоятельных страниц региональных блюд × 3 языка (`45` страниц `/{lang}/dish/{dish_id}.html`), двусторонняя перелинковка с городскими гидами, встроенный Web Finder, `## Dish Guides` в `llms.txt`.

---

## 1. Проверка доступности прод-сайта и API для `OAI-SearchBot`

Разрешение в `robots.txt` не гарантирует прохождение через CDN/WAF. Проверяйте живой прод одной командой (также запускается еженедельно в `.github/workflows/seo.yml`):

```bash
python -m seo aeo check-bots --report seo/reports/aeo-bots.md
```

Команда шлёт запросы с официальным `User-Agent: OAI-SearchBot/1.0` к:
- `https://nearbyninja.top/robots.txt`, `sitemap.xml`, `llms.txt`;
- городскому гиду (`/en/guide/nha_trang.html`) и пилотным страницам блюд (`/en/dish/nem_nuong_nha_trang.html`, `/ru/dish/cao_lau_hoi_an.html`);
- `https://api.nearbyninja.top/openapi.json` (если API закрыт Cloudflare WAF, здесь это сразу будет видно).

Что проверить вручную, если `api_openapi` вернул `403` или WAF-челлендж:
- в Cloudflare Security / Bot Fight Mode добавить allow-правило для опубликованных IP-диапазонов `OAI-SearchBot` (OpenAI docs: `developers.openai.com/api/docs/bots`) только на read-only эндпоинты `/openapi.json`, `/v1/cities`, `/v1/specialties`.

---

## 2. Протокол AEO-бенчмарка (`26` промптов × `3` прогона)

Набор контрольных промптов хранится в `seo/aeo_prompts.json`:
- **10 RU** информационных и сравнительных запросов (городские гиды + региональные блюда);
- **10 EN** информационных и сравнительных запросов;
- **6 RU/EN** продуктовых/инструментальных запросов (проверяют именно **Recommendation** сервиса).

### Порядок запуска (раз в 3–4 недели или после волны индексации)

```bash
# 1. Вывести промпты списком для быстрого копирования
python -m seo aeo list --lang en
python -m seo aeo list --lang ru

# 2. Создать чистый CSV-шаблон на 26 × 3 = 78 прогонов
python -m seo aeo init-run --runs 3 --engine chatgpt --out seo/reports/aeo-run-2027-01-15.csv

# 3. После заполнения колонок citation/mention/recommendation (0 или 1) посчитать отчёт и дельту
python -m seo aeo score seo/reports/aeo-run-2027-01-15.csv \
  --prev seo/reports/aeo-run-2026-12-29.csv \
  --out seo/reports/aeo-report-2027-01-15.md
```

### Условия чистого замера
1. Использовать **Temporary Chat / Unpersonalized** (память выключена, без custom instructions).
2. Фиксировать в `notes` страну/IP (локальный поиск ChatGPT зависит от геопозиции).
3. Раздельно отмечать 3 бинарные метрики (`0` или `1`):
   - **`citation`**: ссылка `nearbyninja.top` появилась в источниках (Sources);
   - **`mention`**: название NearbyNinja упомянуто в тексте ответа;
   - **`recommendation`**: NearbyNinja явно рекомендован как инструмент/гид/бот.
4. Отдельно смотреть живые переходы в боте и Web API в Redis:

```bash
# Переходы с сайта и из AI-источников (site_cg_*, site_cg_dish_*, site_guide_*)
redis-cli HGETALL stats:features:site:2027-01-15
# Переходы из Web Finder (web_nha_trang, web_cg_nha_trang...)
redis-cli HGETALL stats:features:web:2027-01-15
# Топ блюд в Web Finder за день
redis-cli HGETALL web:stats:dishes:2027-01-15
```

---

## 3. Внешняя видимость (Этап 3): как растить **Recommendation**

Свой сайт даёт **Citation** (факты о блюдах). **Recommendation** («попробуй NearbyNinja») появляется, когда сервис упоминается на сторонних **индексируемых веб-площадках**, которым доверяют Google, Bing и ChatGPT Search.

> Телеграм-чаты ЮВА уже разобраны в `docs/sales/outreach-sea-chats.md` — они дают живых пользователей, но закрытые чаты почти не индексируются веб-поиском. Ниже — именно **веб-индексируемые** площадки.

### Правила публикаций (без спама и накруток)
- Не создавать фейковые отзывы и не публиковать голые рекламные ссылки.
- **Сначала полностью ответить на вопрос в самом посте/комментарии** (состав, отличие блюд, фраза официанту) — и только в конце, если уместно, дать ссылку на конкретную страницу блюда или открытый гид.
- Ссылаться на **конкретный URL блюда** (`/en/dish/cao_lau_hoi_an.html`, `/ru/dish/nem_nuong_nha_trang.html`), а не только на главную.

### Приоритетные веб-площадки

| Площадка | Язык | Что публиковать | Зачем для AEO |
|---|---|---|---|
| **Reddit** (`r/VietNam`, `r/Vietnam_Tourism`, `r/ThailandTourism`, `r/ChiangMai`, `r/phuket`, `r/solotravel`) | EN | Полезные шпаргалки по региональной кухне + точечные ответы на вопросы «what to eat / how to order / Cao Lau vs Mi Quang» | Один из самых цитируемых источников ChatGPT Search |
| **Habr / vc.ru** | RU | Технический/продуктовый кейс: «Как сделать мультиязычный гид по 90 локальным блюдам ЮВА + Web Finder + Telegram-бот с `$0` COGS на Overpass/Overture» | Сильный авторитетный домен в Google и Яндексе, индексируется на годы |
| **Форум Винского / туристические форумы** | RU | Полезные ответы в ветках про еду в Нячанге, Дананге, Хойане, Фукуоке, Чиангмае и Пхукете | Высоко ранжируется по RU-запросам путешественников |
| **GitHub Awesome-списки и открытые каталоги** | EN | Фактическое описание открытого словаря `specialties.json` + Read-Only OpenAPI 3.1 + веб-гида (только в релевантных списках travel/food/open-data/telegram) | Усиливает бренд-сигнал и доверие к проекту |
| **Публичный Telegram-канал проекта** (`@NearbyNinjaBot_Support`) | RU/EN | Еженедельный разбор 1 блюда из пилота с ссылкой на `nearbyninja.top/{lang}/dish/{id}.html` | Яндекс индексирует публичные посты Telegram, плюс регулярные переходы |

---

## 4. Готовые неспамные заготовки для веб-площадок

### Заготовка 1 — Reddit EN (`r/VietNam` / `r/Vietnam_Tourism`: сравнение блюд Центрального Вьетнама)

> **Quick field guide to Central Vietnam's 3 signature noodle bowls (Cao Lau vs Mi Quang vs Bun Bo Hue) — plus how to order "not spicy"**
>
> Travelers passing through Hue, Da Nang, and Hoi An often see these three everywhere and mix them up:
>
> - **Cao lầu (Hoi An):** Thick, chewy lye-treated rice noodles with char siu-style five-spice pork, herbs, crispy fried dough squares, and only a couple spoonfuls of rich dark broth at the bottom. Toss everything before eating.
> - **Mì Quảng (Da Nang / Quang Nam):** Wide, soft turmeric-tinted flat rice noodles with shrimp/pork or chicken, roasted peanuts, a shallow ladle of savory broth, and a toasted black-sesame rice cracker you crumble right into the bowl.
> - **Bún bò Huế (Hue):** Round rice noodles in a fragrant lemongrass + strained fermented shrimp paste (*mắm ruốc*) + chili oil (*ớt chưng*) clear broth (*nước trong*) with beef shank and pork hock (the heavy red annatto-oil version is Saigon/overseas style). In Hue signs just say *bún bò* — and say *"không huyết"* if you want to skip blood cubes.
>
> Handy order phrases:
> - `Cho tôi 1 phần Cao lầu, cảm ơn!` (1 portion of Cao Lau, thank you)
> - `Không cay` (not spicy)
>
> *(If useful, I keep source-checked breakdowns, signage spellings, and a free browser map finder for these in an open guide I'm building: `https://nearbyninja.top/en/dish/cao_lau_hoi_an.html` — no app or signup needed.)*

### Заготовка 2 — Reddit EN (`r/phuket` / `r/ThailandTourism`: Старый город Пхукета)

> **Two Phuket Old Town Hokkien specialties worth seeking out beyond Pad Thai**
>
> - **Mee Hokkien (หมี่ฮกเกี้ยน):** Thick yellow egg noodles wok-fried over high heat in a savory pork-and-prawn-shell gravy with seafood and greens. Order *sai khai* (with a soft-poached egg) and break the runny yolk directly into the noodles. Mild by default.
> - **Oh Aew (โอ้เอ๋ว):** Clear jelly made from fig seeds and banana starch under shaved ice with sweet syrup and red beans (naturally vegan). Rare outside Phuket and great in afternoon heat.
>
> Order phrase: `ขอ หมี่ฮกเกี้ยน 1 ที่ ขอบคุณครับ/ค่ะ` (`ไม่เผ็ด` = not spicy).
>
> *(Full notes + nearby browser lookup for Phuket Town: `https://nearbyninja.top/en/dish/mee_hokkien_phuket.html` and `https://nearbyninja.top/en/dish/oh_aew_phuket.html`.)*

### Заготовка 3 — Короткий комментарий на форуме / Reddit (когда спрашивают про инструмент)

> If you don't want to scroll through dozens of Google Maps reviews, I built a small free open-source tool (**NearbyNinja**) specifically for local food in 16 cities across Vietnam & Thailand: it explains regional dishes, shows a local-language waiter order phrase (with "not spicy"), and finds 3 nearby spots directly in your browser (`https://nearbyninja.top/en/guide/index.html`) or in Telegram (`@NearbyNinjaBot`).

---

## 5. Ритм работы на ближайшие 6 недель

- **Неделя 1:** Прогнать `python -m seo aeo check-bots` после деплоя Этапа 2; зафиксировать базовый замер (`baseline`) в `seo/reports/aeo-run-YYYY-MM-DD.csv` (26 × 3).
- **Недели 2–3:** 2 полезных поста на Reddit (EN) + 1 разбор на Habr/vc.ru (RU) + еженедельные посты в канал по пилотным блюдам.
- **Неделя 4:** Экспорт Google Search Console + `python -m seo rank --gsc ...` + проверка переходов `site_*` / `web_*` / `web:stats:dishes:*` в Redis.
- **Недели 5–6:** Повторный прогон AEO-бенчмарка (`python -m seo aeo score ... --prev ...`). По результатам решить: расширять ли страницы блюд со 2-й волны (оставшиеся 12 из 27 региональных блюд с фото).

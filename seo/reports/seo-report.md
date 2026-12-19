# SEO-отчёт NearbyNinja — 2026-12-19
Цель: `_site` · Языки: ru, en, zh · Городов с гайдами: 7

## 1. Аудит
🔴 критично: **0** · 🟠 предупреждений: 0 · 🔵 инфо: 4 · ✅ пройдено: 35 проверок

### Инфо
- thin-content: мало текста: ~71 слов (порог 80) (`ru/guide/index.html`)
- yandex: нет meta yandex-verification — добавить сайт в Яндекс.Вебмастер, задать секрет YANDEX_VERIFICATION (docs/seo.md, раздел 8)
- yandex-metrica: нет счётчика Яндекс.Метрики (секрет YANDEX_METRICA_ID) — Вебмастер не видит поведение на сайте
- baidu: нет meta baidu-site-verification — нужна учётка Baidu (материковый номер); github.io для КНР недоступен, см. docs/seo.md

## 2. Карта ключей (топ-20 по приоритету)

| Ключ | Яз. | Оценка | Страница-цель |
|---|---|---:|---|
| what to try in Phan Rang - Thap Cham | en | 56 | en/guide/phan_rang.html |
| what to try in Ho Chi Minh City | en | 55 | en/guide/ho_chi_minh.html |
| what to try in Bangkok | en | 53 | en/guide/bangkok.html |
| where to eat in Phan Rang - Thap Cham | en | 52 | en/guide/phan_rang.html |
| что попробовать в Бангкоке | ru | 52 | ru/guide/bangkok.html |
| что попробовать в Далате | ru | 52 | ru/guide/da_lat.html |
| что попробовать в Дананге | ru | 52 | ru/guide/da_nang.html |
| что попробовать в Нячанге | ru | 52 | ru/guide/nha_trang.html |
| что попробовать в Фанранге | ru | 52 | ru/guide/phan_rang.html |
| что попробовать в Ханое | ru | 52 | ru/guide/hanoi.html |
| что попробовать в Хошимине | ru | 52 | ru/guide/ho_chi_minh.html |
| what to try in Da Lat | en | 51 | en/guide/da_lat.html |
| what to try in Da Nang | en | 51 | en/guide/da_nang.html |
| what to try in Nha Trang | en | 51 | en/guide/nha_trang.html |
| where to eat in Ho Chi Minh City | en | 51 | en/guide/ho_chi_minh.html |
| what to try in Hanoi | en | 50 | en/guide/hanoi.html |
| best food in Phan Rang - Thap Cham | en | 49 | en/guide/phan_rang.html |
| where to eat in Bangkok | en | 49 | en/guide/bangkok.html |
| где поесть в Бангкоке | ru | 48 | ru/guide/bangkok.html |
| где поесть в Далате | ru | 48 | ru/guide/da_lat.html |

Всего в карте: 159 ключей (`seo/keywords/`). Обновление: `python -m seo keywords --refresh`.

## 3. Позиции

Экспорт Search Console не подан (`--gsc файл.csv`). Пока сайта нет в GSC —
добавьте сайт в [search.google.com/search-console](https://search.google.com/search-console),
подтвердите права (GitHub Pages подтверждается HTML-файлом) и отправьте sitemap.xml.

---

## Чек-лист ручных шагов (каждую неделю, 30 минут)

1. **Google Search Console**: добавить сайт `site_url`, отправить sitemap.xml (появятся новые
   zh-страницы), смотреть «Страницы → не проиндексировано» после первого краулинга.
2. **Bing Webmaster Tools**: импорт из GSC (кнопка) — русский трафик из Bing заметен; cn.bing.com
   работает в Китае без ICP — это бесплатный мост к китайскоязычной аудитории.
3. **Экспорт GSC** (`Performance → Top queries`, 3 месяца) в `seo/reports/` и
   `python -m seo rank --gsc <файл>` — карта ключей наполнится позициями.
4. **Перелинковка**: новые гайды из city-launch-checklist → `bot/data/specialties.json`
   (verified=true), `python -m seo generate --langs ru,en,zh` — страница и hreflang появятся сами.
5. **Социальные сигналы**: гайды с og.png — постить в профиль проекта и профиль бота;
   Reddit/городские чаты по правилам площадок.
6. **Яндекс.Вебмастер + Метрика** (ru-трафик живёт в Яндексе): добавить сайт → способ подтверждения
   «мета-тег» → значение в секрет YANDEX_VERIFICATION; создать счётчик (метрика.yandex.ru) →
   YANDEX_METRICA_ID; sitemap.xml отправить и там. enhance вставит теги при следующем деплое.
7. **Baidu (zh)**: обвес уже в движке (verification/keywords/подсказки/push), но github.io
   недоступен из материка — полностью заработает с сайтом, доступным из КНР (docs/seo.md §8).

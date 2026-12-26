# Правила изоляции тестов при расширении городов и данных

Этот документ фиксирует правила для `scripts/test_*.py`, чтобы добавление новых городов в `bot/data/*.json` не роняло CI-смоки.

## Повторявшиеся инциденты

| Дата / коммит | Файл | Что произошло |
|---|---|---|
| `2026-12-22` (`7c3a9db`) | `scripts/test_ai.py` | Тест «добавление нового города» использовал реальный `pattaya`. Как только Паттайю добавили в `bot/data/specialties.json`, проверки `assert "pattaya" not in base["cities"]` упали; заменено на `test_city_th`. |
| `2026-12-24` (`ca359a5`) | `scripts/test_dictionary.py` | Жёсткий лимит на весь файл `IMAGE_DICT_LIMIT = 150_000` упал при добавлении Хюэ (файл перевалил за 150 КБ), хотя схема и содержимое были корректны. Временное поднятие до `250_000` снова упёрлось бы в потолок через несколько городов (`200.5 КБ` на 15 городах). |
| `2026-12-26` (`step0_krabi_backlog_cpa`) | `scripts/test_offers.py` | Тест автофолбэка из `specialties.json` для «города, которого нет в `cpa.json`» использовал реальный `koh_samui`. Как только `koh_samui` добавили в `bot/data/cpa.json`, тест получил `city_name == "Ко Самуи"` вместо замоканного `"Самуи"`. |
| `2026-12-26` (`36d77b8`, `add_krabi_city`) | `scripts/test_dictionary.py` | В новые 6 записей `krabi/*` в `docs/specialties-evidence/v1_2a.json` не добавили поле `verification`, и CI упал на `assert all(e.get("verification") is not None ...)`. Причина: при проверке без `aiogram`/`redis` в VM скрипт `test_dictionary.py` не был прочитан целиком и ассерт на `verification` был пропущен. |

## Обязательные правила

1. **Синтетические ID и координаты для негативных/фолбэк-сценариев.**
   В тестах на «новый город», «город отсутствует в таблице», «автофолбэк при отсутствии в конфиге» используйте только синтетические ID с префиксом `test_*` (например, `test_city_th`, `test_autofallback_th`) и нейтральные координаты в океане `(0.0, 0.0)` / `(0.1, 0.1)`. Запрещено использовать ID или координаты реальных и запланированных городов (включая очередь в `bot/data/city_backlog.json`).

2. **Бюджет размера — на сущность, а не статический потолок на растущий файл.**
   Для растущих реестров вроде `bot/data/specialties.json` контролируйте удельный размер (`size / len(dishes) <= MAX_BYTES_PER_DISH`) плюс высокий общий предохранитель (`MAX_DICT_BYTES`). Так тест продолжает ловить утечку тяжёлых полей (например, `youtube_evidence`), но не падает от нормального роста числа городов.

3. **Изоляция от живых `bot/data/*.json` для ассертов «отсутствует в конфиге».**
   Если тест проверяет поведение при отсутствии записи в живом справочнике (`cpa.json`, `specialties.json`, `offers.json`), либо подменяйте загрузчик (мок), либо используйте гарантированно несуществующий ключ `test_*`.

4. **Обязательный локальный прогон перед пушем правок в `bot/data/*.json` и `docs/specialties-evidence/*.json`.**
   | Изменённый файл | Команды проверки (`BOT_TOKEN=0:test FSQ_API_KEY=test`) |
   |---|---|
   | `bot/data/cpa.json`, `bot/data/offers.json` | `python -m scripts.test_offers` |
   | `bot/data/specialties.json` | `python -m scripts.test_specialties`, `python -m scripts.test_dictionary`, `python -m scripts.test_dish_matching`, `python -m scripts.test_site`, `python -m scripts.test_offers` |
   | `docs/specialties-evidence/*.json` | `python -m scripts.test_dictionary` |
   | `bot/data/city_backlog.json` | `python -m scripts.test_ai` |
   | `bot/data/source_rules.json` | `python -m scripts.test_dictionary`, `python -m scripts.test_ai` |
   | `bot/data/expansion_cities.json` | `python -m scripts.test_sprint6` |
   | `bot/data/bot_profile.json` | `python -m scripts.test_bot_profile` |

5. **Схема `docs/specialties-evidence/v1_2a.json` и полная сверка с тестами.**
   Каждая новая запись в `docs/specialties-evidence/v1_2a.json` обязана копировать каноническую схему существующих записей и включать `status`, `note`, `locality_type` и непустой объект `verification` (например, `{"decision": "confirmed"}`). Если в окружении агента нет зависимостей (`aiogram`/`redis`/`fakeredis`) для прямого запуска `scripts/test_*.py`, агент обязан прочитать соответствующий файл теста целиком и воспроизвести **каждый** его `assert` в Python до генерации `.patch`.

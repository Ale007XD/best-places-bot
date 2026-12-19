"""SEO-движок NearbyNinja: контент гайдов из данных словаря, техническая оптимизация сборки сайта,
подбор ключей, аудит и мониторинг позиций. Всё в духе проекта: $0 COGS — бесплатные источники
(LLM через scripts/ai/llm.py: OpenRouter/Gemini free-тарифы, автоподсказки Google/DuckDuckGo);
без ключей модули деградируют до шаблонов и офлайн-режима, а не падают.

Команды (CLI):

    python -m seo generate [--cities id ...] [--langs ru,en,zh]   # AI-гайды → site/generated/
    python -m seo enhance [--site _site] [--today]               # пост-обработка сборки сайта
    python -m seo keywords [--refresh] [--out seo/keywords]       # семантика по городам
    python -m seo audit [--site URL | --dir _site]                # SEO-аудит 30+ проверок
    python -m seo rank --gsc файл.csv                              # позиции/клики из Search Console
    python -m seo report [--site URL]                               # сводный отчёт

Генерация контента выполняется локально (или в CI с секретами) и коммитится в site/generated/;
сборка сайта (scripts/build_site.py) и enhance ключей не требуют — деплой остаётся бесплатным.
"""

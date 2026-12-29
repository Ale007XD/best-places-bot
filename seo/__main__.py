"""Точка входа: python -m seo <команда> [аргументы]."""

import sys

from seo import aeo, audit, enhance, generate, indexnow, keywords, rank, report

_USAGE = """SEO-движок NearbyNinja

Команды:
  generate   AI-генерация гайдов и страниц блюд → site/generated/
  enhance    пост-обработка сборки сайта (JSON-LD, hreflang, zh, dish pages, sitemap)
  keywords   карта ключей по городам и языкам
  audit      SEO-аудит сайта или локальной сборки
  aeo        проверка OAI-SearchBot и AEO-бенчмарк (check-bots, list, init-run, score)
  rank       позиции из Search Console / SerpAPI
  report     сводный отчёт по всем модулям
  indexnow   уведомить Яндекс и Bing об адресах сайта (IndexNow)

Подробности: python -m seo <команда> --help. Документация: seo/README.md.
"""
_COMMANDS = {
    "generate": generate,
    "enhance": enhance,
    "keywords": keywords,
    "audit": audit,
    "aeo": aeo,
    "rank": rank,
    "report": report,
    "indexnow": indexnow,
}


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(_USAGE)
        return 0
    cmd, rest = sys.argv[1], sys.argv[2:]
    mod = _COMMANDS.get(cmd)
    if mod is None:
        print(f"неизвестная команда: {cmd}\n")
        print(_USAGE)
        return 2
    return mod.main(rest)


if __name__ == "__main__":
    raise SystemExit(main())

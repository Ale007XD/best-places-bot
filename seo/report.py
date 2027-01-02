"""Сводный отчёт: python -m seo report [--site URL | --dir _site] [--gsc файл.csv] [--out файл.md].

Собирает всё в один датируемый Markdown: аудит сайта, карта ключей (топ-20 по приоритету),
позиции из Search Console (если есть экспорт) и краткий чек-лист продвижения — что делать руками,
пока движок работает. Готов для артефакта CI и для чтения человеком.
"""

import argparse
import logging
from datetime import date
from pathlib import Path

from seo import audit as audit_mod
from seo import keywords as kw_mod
from seo import rank as rank_mod
from seo.config import Config
from seo.config import load as load_config

logger = logging.getLogger(__name__)

CHECKLIST = """## Чек-лист ручных шагов (каждую неделю, 30 минут)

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
6. **Яндекс.Вебмастер** (ru-трафик живёт в Яндексе): добавить сайт → способ подтверждения
   «мета-тег» → значение в секрет YANDEX_VERIFICATION; sitemap.xml отправить и там.
   Яндекс.Метрика намеренно отключена (`docs/PRIVACY.md`) — визиты считает обезличенный `kit.js`.
7. **Baidu (zh)**: обвес уже в движке (verification/keywords/подсказки/push), но github.io
   недоступен из материка — полностью заработает с сайтом, доступным из КНР (docs/seo.md §8).
"""


def build_md(cfg: Config, r: audit_mod.Report, kws: list[kw_mod.Keyword], gsc_md: str | None, target: str) -> str:
    now = date.today().isoformat()
    c = r.counts
    top = kws[:20]
    lines = [
        f"# SEO-отчёт NearbyNinja — {now}",
        f"Цель: `{target}` · Языки: {', '.join(cfg.langs)} · Городов с гайдами: {len(cfg.cities)}",
        "",
        "## 1. Аудит",
        f"🔴 критично: **{c[audit_mod.CRITICAL]}** · 🟠 предупреждений: {c[audit_mod.WARN]} · "
        f"🔵 инфо: {c[audit_mod.INFO]} · ✅ пройдено: {r.ok_count} проверок",
        "",
    ]
    sev_titles = (
        (audit_mod.CRITICAL, "Критично — исправить до деплоя"),
        (audit_mod.WARN, "Предупреждения"),
        (audit_mod.INFO, "Инфо"),
    )
    for sev, title in sev_titles:
        rows = [i for i in r.items if i.severity == sev]
        if not rows:
            continue
        lines.append(f"### {title}")
        for i in rows[:25]:
            lines.append(f"- {i.check}: {i.message}" + (f" (`{i.page}`)" if i.page else ""))
        lines.append("")
    lines += [
        "## 2. Карта ключей (топ-20 по приоритету)",
        "",
        "| Ключ | Яз. | Оценка | Страница-цель |",
        "|---|---|---:|---|",
    ]
    for k in top:
        lines.append(f"| {k.phrase[:46]} | {k.lang} | {k.score} | {k.page} |")
    lines += [
        "",
        f"Всего в карте: {len(kws)} ключей (`seo/keywords/`). Обновление: `python -m seo keywords --refresh`.",
        "",
    ]
    if gsc_md:
        lines += [
            "## 3. Позиции (Search Console)",
            "",
            gsc_md.split("# Позиции и Search Console", 1)[-1].lstrip(" -*#\n"),
        ]
    else:
        lines += [
            "## 3. Позиции",
            "",
            "Экспорт Search Console не подан (`--gsc файл.csv`). Пока сайта нет в GSC —",
            "добавьте сайт в [search.google.com/search-console](https://search.google.com/search-console),",
            "подтвердите права (GitHub Pages подтверждается HTML-файлом) и отправьте sitemap.xml.",
            "",
        ]
    lines += ["---", "", CHECKLIST]
    return "\n".join(lines)


def run(cfg: Config, *, site_url: str | None, site_dir: str | None, gsc: Path | None, out: Path | None) -> str:
    rep = audit_mod.run(cfg, site_url=site_url, site_dir=site_dir, report_path=None)
    kws = kw_mod.run(
        cfg, Path("seo/keywords"), refresh=False, min_score=0, save=False
    )  # только в память: живую карту не трогаем
    gsc_md = None
    if gsc:
        gsc_md = rank_mod.run(cfg, gsc, None, Path("seo/keywords"), None)
    target = site_dir or site_url or cfg.site_url
    md = build_md(cfg, rep, kws, gsc_md, target)
    out = out or Path("seo/reports") / f"seo-report-{date.today().isoformat()}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(md, encoding="utf-8")
    print(md[:2000])
    print(f"…\nполный отчёт: {out}")
    return md


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    src = parser.add_mutually_exclusive_group()
    src.add_argument("--site", help="URL живого сайта")
    src.add_argument("--dir", help="локальная сборка")
    parser.add_argument(
        "--gsc", default=None, help="CSV-экспорт Search Console или api/yandex — забрать по API (как в rank)"
    )
    parser.add_argument("--out", default=None, help="куда сохранить отчёт")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # логи httpx — шум для CLI
    run(
        load_config(),
        site_url=args.site,
        site_dir=args.dir,
        gsc=Path(args.gsc) if args.gsc else None,
        out=Path(args.out) if args.out else None,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

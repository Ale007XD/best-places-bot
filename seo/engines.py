"""Поисковики вне Google: Яндекс и китайские (Baidu, Sogou, 360). Часть движка для «на месте».

Что здесь (всё $0: без платных подписок, ключи — из кабинетов вебмастеров):

  • Верификация владения: <meta name="yandex-verification"> (Яндекс.Вебмастер) и
    <meta name="baidu-site-verification"> (ziyan.baidu.com) — enhance вставляет на все
    страницы, включая корневой редирект (Вебмастер проверяет именно введённый URL).
  • Произвольные меты через site/config.json → seo.head_metas: [{name, content}, …] —
    для Sogou/360/Shenma и любых других консолей, где своё имя тега.
  • Счётчик Яндекс.Метрики: официальный асинхронный сниппет, webvisor выключен по умолчанию
    (приватность пользователей — политика проекта), только счётчик посещений и карты кликов.
  • meta keywords на zh-страницах: Baidu их читает (Google и Яндекс официально игнорируют —
    на ru/en не ставим, чтобы не мусорить); фразы берутся из карты ключей, иначе синтез
    по интентам города.
  • Baidu push API: после сборки пушит URL из sitemap в Baidu (нужен токен из консоли).

Источник настроек — site/config.json → раздел "seo" + переменные окружения (секреты CI):

    "seo": {
      "yandex_verification": "…",  "yandex_metrica_id": "12345678",
      "baidu_verification": "…",    "baidu_push_token": "…",
      "head_metas": [{"name": "sogou_site_verification", "content": "…"}]
    }

Ограничения честно: github.io недоступен из материкового Китая, поэтому Baiduspider не
гарантированно доедет до сайта — подробности и план действий в docs/seo.md, раздел 8.
"""

import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from seo.config import ROOT, Config
from seo.render import esc

logger = logging.getLogger(__name__)

# Формат подсказок у всех трёх одинаковый: ["запрос", ["подсказка", …], …] — единый парсер
def parse_suggest(data: Any) -> list[str]:
    if isinstance(data, list) and len(data) > 1 and isinstance(data[1], list):
        return [s for s in data[1] if isinstance(s, str)][:10]
    return []


def suggest_yandex(http: httpx.Client, query: str) -> list[str]:
    """Живые подсказки Яндекса (ru-семантика): suggest-ff.cgi — открытый endpoint, без ключа."""
    try:
        r = http.get(
            "https://suggest.yandex.net/suggest-ff.cgi",
            params={"part": query, "uil": "ru"},
            timeout=10,
        )
        r.raise_for_status()
        return parse_suggest(json.loads(r.text))
    except (httpx.HTTPError, ValueError, IndexError):
        return []


def suggest_baidu(http: httpx.Client, query: str) -> list[str]:
    """Живые подсказки Baidu (zh-семантика): /su?…action=opensearch — JSON; отдаётся в GBK,
    httpx декодирует по content-type. Может не отвечать для некоторых сетей — тогда []."""
    try:
        r = http.get(
            "https://suggestion.baidu.com/su",
            params={"wd": query, "action": "opensearch"},
            timeout=10,
        )
        r.raise_for_status()
        return parse_suggest(json.loads(r.text))
    except (httpx.HTTPError, ValueError, IndexError):
        return []


@dataclass(frozen=True)
class EngineMeta:
    """Настройки поисковиков: из site/config.json (seo.*) поверх переменных окружения."""

    yandex_verification: str = ""
    yandex_metrica_id: str = ""
    baidu_verification: str = ""
    baidu_push_token: str = ""
    head_metas: tuple[dict[str, str], ...] = field(default_factory=tuple)

    @property
    def configured(self) -> bool:
        return bool(
            self.yandex_verification or self.yandex_metrica_id or self.baidu_verification or self.head_metas
        )


def load(cfg: Config) -> EngineMeta:
    """site/config.json → seo.* + секреты окружения (окружение сильнее — CI-секреты поверх)."""
    section: dict[str, Any] = {}
    try:
        section = json.loads((ROOT / "site" / "config.json").read_text(encoding="utf-8")).get("seo", {})
    except (ValueError, OSError):
        section = {}

    def pick(key: str, env: str) -> str:
        return os.environ.get(env, "").strip() or str(section.get(key, "") or "").strip()

    extra = tuple(
        {"name": str(m.get("name", "")).strip(), "content": str(m.get("content", "")).strip()}
        for m in section.get("head_metas", [])
        if isinstance(m, dict) and str(m.get("name", "")).strip()
    )
    return EngineMeta(
        yandex_verification=pick("yandex_verification", "YANDEX_VERIFICATION"),
        yandex_metrica_id=pick("yandex_metrica_id", "YANDEX_METRICA_ID"),
        baidu_verification=pick("baidu_verification", "BAIDU_VERIFICATION"),
        baidu_push_token=pick("baidu_push_token", "BAIDU_PUSH_TOKEN"),
        head_metas=extra,
    )


def head_tags(meta: EngineMeta) -> list[tuple[str, str]]:
    """(маркер идемпотентности, html-тег) для <head>. Маркер — имя мета-тега."""
    rows: list[tuple[str, str]] = []
    if meta.yandex_verification:
        rows.append(
            ("yandex-verification", f'<meta name="yandex-verification" content="{esc(meta.yandex_verification)}">')
        )
    if meta.baidu_verification:
        rows.append(
            ("baidu-site-verification", f'<meta name="baidu-site-verification" content="{esc(meta.baidu_verification)}">')
        )
    for m in meta.head_metas:
        rows.append((m["name"], f'<meta name="{esc(m["name"])}" content="{esc(m["content"])}">'))
    return rows


# Официальный сниппет Метрики: плоская строка с плейсхолдером __ID__ — без f-строки,
# иначе фигурные скобки JS приходится экранировать по одной (уже ловили этот баг).
_METRICA_JS = (
    '<script>(function(m,e,t,r,i,k,a){m[i]=m[i]||function(){(m[i].a=m[i].a||[]).push(arguments)};'
    'm[i].l=1*new Date();for(var j=0;j<document.scripts.length;j++){if(document.scripts[j].src===r){return;}}'
    'k=e.createElement(t),a=e.getElementsByTagName(t)[0],k.async=1,k.src=r,a.parentNode.insertBefore(k,a)})'
    '(window,document,"script","https://mc.yandex.ru/metrika/tag.js","ym");'
    'ym(__ID__,"init",{clickmap:true,trackLinks:true,accurateTrackBounce:true,webvisor:false});</script>'
    '<noscript><div><img src="https://mc.yandex.ru/watch/__ID__" style="position:absolute; left:-9999px;" alt=""></div></noscript>'
)


def metrica_block(meta: EngineMeta) -> str:
    """Сниппет Метрики + noscript-пиксель. webvisor выключен: бот собирает минимум
    данных о пользователях — счётчик не должен собирать больше сайта."""
    if not meta.yandex_metrica_id:
        return ""
    return _METRICA_JS.replace("__ID__", esc(meta.yandex_metrica_id))


_ZH_FALLBACK_BOT = ["Telegram美食机器人", "找附近美食", "附近餐厅推荐", "查找附近咖啡馆", "Telegram bot 推荐"]


def _kw_from_map(lang: str, page: str, keywords_dir: Path) -> list[str]:
    """Фразы для страницы из карты ключей (seo/keywords/<lang>.json), топ по оценке."""
    p = keywords_dir / f"{lang}.json"
    if not p.is_file():
        return []
    try:
        rows = json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return []
    seen: set[str] = set()
    out: list[str] = []
    for row in rows:  # карта уже отсортирована по score
        phrase = str(row.get("phrase", "")).strip()
        if row.get("page") == page and phrase and phrase not in seen:
            seen.add(phrase)
            out.append(phrase)
        if len(out) >= 8:
            break
    return out


def meta_keywords(cfg: Config, lang: str, page: str, keywords_dir: Path | None = None) -> str:
    """meta keywords для zh-страниц (Baidu читает; Google/Яндекс игнорируют). Карта ключей
    или синтез по городу. Юридические страницы — пусто: не поисковые цели."""
    if lang != "zh" or page.endswith(("terms.html", "privacy.html")):
        return ""
    keywords_dir = keywords_dir or ROOT / "seo" / "keywords"
    phrases = _kw_from_map(lang, page, keywords_dir)
    if len(phrases) < 3:
        parts = page.split("/")
        synth: list[str] = []
        if len(parts) == 2:  # zh-лендинг
            synth = list(_ZH_FALLBACK_BOT)
        elif page.endswith("guide/index.html"):
            synth = [c.name_zh for c in cfg.cities[:8]] + ["越南美食指南", "美食攻略"]
        else:
            m = re.match(r"zh/guide/([a-z0-9_]+)\.html$", page)
            if m:
                city = next((c for c in cfg.cities if c.id == m.group(1)), None)
                if city:
                    synth = [f"{city.name_zh}美食", f"{city.name_zh}必吃", f"{city.name_zh}小吃", f"{city.name_zh}餐厅推荐", city.name_zh]
            else:
                dm = re.match(r"zh/dish/([a-z0-9_]+)\.html$", page)
                if dm:
                    did = dm.group(1)
                    for city in cfg.cities:
                        dish = next((d for d in city.dishes if d.get("id") == did), None)
                        if dish:
                            local = str(dish.get("title_local") or dish.get("title_ascii") or did)
                            synth = [
                                local,
                                f"{city.name_zh}{local}",
                                f"{city.name_zh}特色美食",
                                f"{city.name_zh}必吃",
                                f"{city.name_zh}美食攻略",
                            ]
                            break
        for s in synth:
            if s not in phrases:
                phrases.append(s)
    return ", ".join(dict.fromkeys(phrases))[:300]


def push_baidu(meta: EngineMeta, cfg: Config, site: Path, sitemap_xml: str) -> bool:
    """Пуш собранных URL в Baidu (индексация быстрее краула). Нужны токен консоли
    ziyan.baidu.com и сайт, доступный из КНР; иначе тихо пропускается — не ошибка."""
    if not meta.baidu_push_token:
        logger.info("baidu push: BAIDU_PUSH_TOKEN не задан — пропуск (см. docs/seo.md §8)")
        return False
    urls = re.findall(r"<loc>([^<]+)</loc>", sitemap_xml)
    if not urls:
        return False
    host = cfg.site_url.split("//", 1)[-1]
    try:
        with httpx.Client(timeout=20) as http:
            r = http.post(
                f"http://data.zz.baidu.com/urls?site={host}&token={meta.baidu_push_token}",
                content="\n".join(urls),
                headers={"Content-Type": "text/plain"},
            )
            data = r.json()
    except (httpx.HTTPError, ValueError):
        logger.warning("baidu push: endpoint не ответил — сайт может быть недоступен для КНР")
        return False
    # успех: {"remain": 499, "success": 29}; ошибка: {"error": 400, "message": "…"}
    if r.status_code == 200 and data.get("success") and not data.get("error"):
        logger.info("baidu push: отправлено %d URL (квота на сегодня: %s)", len(urls), data.get("remain"))
        return True
    logger.warning("baidu push: ответ %s %s", r.status_code, data)
    return False

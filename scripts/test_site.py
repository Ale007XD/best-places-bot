"""Тесты сборки сайта (scripts/build_site.py): страницы, ссылки, гиды только из вычитанного."""

import copy
import re
import tempfile
from pathlib import Path

from bot.services import specialties
from scripts import build_site as bs


def _pages(out: Path) -> set[str]:
    return {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}


def main() -> None:
    cfg = bs.load_config()
    assert bs.check_content() == [], bs.check_content()
    assert bs._shape({"a": [1, {"b": 2}]}) == {"a": [{}.get("x"), {"b": None}]}  # структура без текстов

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "_site"

        # 1. базовая сборка: без вычитанных блюд → гидов на сайте нет (изолируемся от реального
        # specialties.json, чтобы вычитка новых городов не ломала тест).
        # Ссылки сообщества очищены: тест не зависит от того, что владелец вписал в site/config.json
        unverified = copy.deepcopy(specialties.load())
        for c in unverified["cities"].values():
            for d in c["specialties"]:
                d["verified"] = False
        real_load = specialties.load
        specialties.load = lambda: unverified
        try:
            plain = {**cfg, "channel_url": "", "chat_url": "", "support_url": ""}
            files = bs.build(out, plain)
        finally:
            specialties.load = real_load
        got = _pages(out)
        assert {"index.html", "404.html", "robots.txt", "sitemap.xml", ".nojekyll", "static/style.css",
                "ru/index.html", "en/index.html", "ru/terms.html", "en/terms.html",
                "ru/privacy.html", "en/privacy.html"} <= got, got
        assert not any("/guide/" in f for f in files), files
        assert bs.check(out) == [], bs.check(out)
        app = (out / "app/index.html").read_text(encoding="utf-8")
        assert f"https://t.me/{cfg['bot_username']}?start=" in app and "__BOT_USERNAME__" not in app
        ru = (out / "ru/index.html").read_text(encoding="utf-8")
        en = (out / "en/index.html").read_text(encoding="utf-8")
        assert "guide" not in ru and "Что попробовать здесь" not in ru  # непроверенное не рекламируем
        assert f"https://t.me/{cfg['bot_username']}?start=site_ru" in ru
        assert f"https://t.me/{cfg['bot_username']}?start=site_en" in en
        assert "@@" not in ru and f"@{cfg['bot_username']}" in ru
        assert 'lang="ru"' in ru and 'hreflang="en"' in ru and 'rel="canonical"' in ru
        assert "Powered by Foursquare" in ru and "© OpenStreetMap contributors" in en
        assert "community" not in ru  # ссылок на канал/чат/поддержку нет → блока нет

        # лендинг построен вокруг болей пользователя и их закрытия, а не вокруг техники
        content = {lang: bs.load_content(lang) for lang in ("ru", "en")}
        for lang, page_html in (("ru", ru), ("en", en)):
            main_text = page_html[page_html.index("<main"):page_html.index("</main>")]
            for item in content[lang]["pains"]["items"]:
                if item.get("id") != "guides":
                    assert bs.esc(item["pain"]) in main_text and bs.esc(item["fix"].replace("{bot}", cfg["bot_username"])) in main_text
            jargon = ("Foursquare", "Geoapify", "OpenStreetMap", "Overpass", "Mapbox", "inline", "API", "Redis", "FSM")
            jargon += ("кэш", "провайдер", "радиус") if lang == "ru" else ("cache", "provider", "radius")
            assert not [w for w in jargon if w.lower() in main_text.lower()], (lang, [w for w in jargon if w.lower() in main_text.lower()])
            assert main_text.index('id="pains"') < main_text.index('id="how"') < main_text.index('id="faq"')
        assert not re.search(r'(?:href|src)="/', ru), "абсолютные пути сломают сайт под /<repo>/"

        # 2. условия берут текст «Покупки» из локали бота (один источник правды)
        from bot.services.translator import get_string

        for lang in ("ru", "en"):
            terms = (out / f"{lang}/terms.html").read_text(encoding="utf-8")
            assert get_string("terms_text", lang=lang).split(".")[0] in terms, lang
            priv = (out / f"{lang}/privacy.html").read_text(encoding="utf-8")
            assert cfg["policy_date"] in priv and "Mapbox" in priv and "/feedback" in priv

        # 3. sitemap: все страницы, кроме 404 и служебного редиректа в корне
        sitemap = (out / "sitemap.xml").read_text(encoding="utf-8")
        locs = set(re.findall(r"<loc>[^<]*/([^<]*)</loc>", sitemap))
        html_pages = {p for p in got if p.endswith(".html") and p not in ("404.html", "index.html")}
        assert {p.rsplit("/", 1)[-1] for p in html_pages} == locs

        # 4. корневой редирект по языку и запасной вариант без JS
        root = (out / "index.html").read_text(encoding="utf-8")
        assert "navigator" in root and "<noscript>" in root and 'href="ru/index.html"' in root

        # 5. экранирование конфигурации и блок сообщества, когда ссылки заданы
        evil = {**cfg, "brand": "<b>x</b>", "channel_url": "https://t.me/c", "support_url": "https://t.me/s"}
        bs.build(out, evil)
        page = (out / "en/index.html").read_text(encoding="utf-8")
        assert "<b>x</b>" not in page and "&lt;b&gt;x&lt;/b&gt;" in page
        assert 'id="community"' in page and "https://t.me/c" in page and "https://t.me/s" in page
        assert bs.check(out) == []

        # 6. гиды: на сайт попадают только вычитанные блюда (verified=true + источники)
        data = copy.deepcopy(specialties.load())
        for c in data["cities"].values():
            for d in c["specialties"]:
                d["verified"] = False
        city = data["cities"]["hanoi"]
        city["specialties"][0].update(verified=True, sources=["https://example.org/a", "https://example.org/b"])
        city["specialties"][0]["title_en"] = "Beef pho"
        hidden_title = city["specialties"][1]["title_local"]  # не вычитано — на сайте быть не должно
        real_load = specialties.load
        def fake_load():
            return data

        specialties.load = fake_load
        try:
            files = bs.build(out)
            assert "ru/guide/hanoi.html" in files and "en/guide/hanoi.html" in files and "ru/guide/index.html" in files
            assert not any(f.endswith("/guide/hoi_an.html") for f in files)
            guide = (out / "ru/guide/hanoi.html").read_text(encoding="utf-8")
            assert city["specialties"][0]["title_local"] in guide and hidden_title not in guide
            assert 'class="order-phrase"' in guide and "Cho tôi 1 phần" in guide and "Không cay" in guide
            assert "https://example.org/a" in guide and 'rel="nofollow noopener"' in guide
            assert "site_guide_ru_hanoi" in guide
            en_guide = (out / "en/guide/hanoi.html").read_text(encoding="utf-8")
            assert "Beef pho" in en_guide and "Ханой" not in en_guide and "Hanoi" in en_guide
            assert 'class="order-phrase"' in en_guide and "Cho tôi 1 phần" in en_guide and "Show to the waiter" in en_guide
            assert "site_guide_en_hanoi" in en_guide
            robots = (out / "robots.txt").read_text(encoding="utf-8")
            assert "User-agent: OAI-SearchBot\nAllow: /" in robots and "Sitemap:" in robots
            assert bs._shape(bs.load_content("zh")) == bs._shape(bs.load_content("en"))
            ru_index = (out / "ru/index.html").read_text(encoding="utf-8")
            assert "Что попробовать здесь" in ru_index and "guide/index.html" in ru_index  # теперь есть что рекламировать
            assert bs.check(out) == [], bs.check(out)
        finally:
            specialties.load = real_load

        # 7. проверка ловит битые ссылки и плейсхолдеры
        (out / "ru/index.html").write_text('<html lang="ru"><title>t</title><a href="nope.html">x</a>{bot}', encoding="utf-8")
        problems = bs.check(out)
        assert any("битая ссылка nope.html" in p for p in problems) and any("плейсхолдер" in p for p in problems)

        # 8. Web Finder + llms.txt + двойной seo enhance (синтетический город test_city_xx)
        import json
        import shutil
        import subprocess

        from seo import audit as seo_audit
        from seo import config as seo_config
        from seo import enhance as seo_enhance
        from seo import generated as seo_generated

        synth_city = {
            "name_ru": "Тест Град",
            "name_en": "Test Town",
            "country_code": "XX",
            "center": {"lat": 0.0, "lon": 0.0},
            "radius_km": 20,
            "specialties": [
                {
                    "id": "test_soup_xx",
                    "title_ru": "Тестовый суп",
                    "title_en": "Test Soup",
                    "title_local": "Test Soup",
                    "title_ascii": "test soup",
                    "short_desc": "Подробное описание синтетического супа для проверки генерации гайда и виджета поиска на странице.",
                    "short_desc_en": "Detailed synthetic soup description used to test city guide rendering and the interactive finder widget.",
                    "how_to_eat": "Подавать горячим в рамках автоматического теста без привязки к реальным городам.",
                    "how_to_eat_en": "Serve hot in this automated test fixture without real city references.",
                    "search_tokens": ["test soup"],
                    "venue_tokens": ["test soup"],
                    "cuisine_tags": ["test_food"],
                    "verified": True,
                    "sources": ["https://example.org/test-soup"],
                }
            ],
        }
        synth_dict = {"schema_version": "1.0", "cities": {"test_city_xx": synth_city}}
        fake_gen_dir = Path(tmp) / "generated"
        for lg, intro, meta_t, meta_d in (
            (
                "ru",
                "Тестовый город с синтетическим блюдом для проверки интеграции веб-поиска и SEO-аудита.",
                "Тест Град: что попробовать — NearbyNinja",
                "Синтетический гид по городу Тест Град с проверкой веб-поиска, ссылок и SEO-разметки для локальных блюд.",
            ),
            (
                "en",
                "Synthetic city with a test dish for verifying web finder integration and SEO output.",
                "Test Town: what to try — NearbyNinja",
                "Synthetic city guide for Test Town verifying web finder buttons, relative assets and structured SEO metadata.",
            ),
            (
                "zh",
                "这是一个用于验证网页查找器和 SEO 增强流程的合成测试城市指南页面。",
                "测试城美食指南",
                "测试城合成美食指南页面，用于验证交互式附近搜索按钮、相对路径资源和双次运行幂等性。",
            ),
        ):
            payload = {
                "city_id": "test_city_xx",
                "lang": lg,
                "generated_at": "2026-12-27",
                "intro": intro,
                "meta_title": meta_t,
                "meta_description": meta_d,
                "faq": [{"q": "Test?", "a": "Yes."}],
            }
            if lg == "zh":
                payload["dishes_zh"] = {
                    "test_soup_xx": {
                        "title": "测试汤",
                        "desc": "用于自动化测试的合成汤品描述内容。",
                        "tip": "趁热食用。",
                    }
                }
            p = fake_gen_dir / "guides" / lg / "test_city_xx.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

        site_out = Path(tmp) / "_site_finder"
        saved_load = specialties.load
        saved_gen_dir = seo_generated.GENERATED_DIR
        saved_enh_gen_dir = seo_enhance.GENERATED_DIR
        try:
            specialties.load = lambda: synth_dict
            seo_generated.GENERATED_DIR = fake_gen_dir
            seo_enhance.GENERATED_DIR = fake_gen_dir
            test_cfg = {**cfg, "web_endpoint": "https://api.example.org"}
            bs.build(site_out, test_cfg)
            assert bs.check(site_out) == [], bs.check(site_out)
            llms = (site_out / "llms.txt").read_text(encoding="utf-8")
            assert "https://api.example.org/openapi.json" in llms and "test_city_xx" in llms
            assert "Web Finder" in llms and f"{cfg['site_url'].rstrip('/')}/en/index.html" in llms
            for lg in ("ru", "en"):
                landing_html = (site_out / f"{lg}/index.html").read_text(encoding="utf-8")
                assert "finder.css" not in landing_html and "finder.js" not in landing_html
                guide_html = (site_out / f"{lg}/guide/test_city_xx.html").read_text(encoding="utf-8")
                assert "../../static/finder.css" in guide_html
                assert '<script src="../../static/finder.js" defer></script>' in guide_html
                assert 'data-city="test_city_xx"' in guide_html
                assert 'data-city-lat="0.0"' in guide_html and 'data-city-lon="0.0"' in guide_html
                assert 'data-endpoint="https://api.example.org"' in guide_html
                assert 'class="btn btn-secondary dish-find"' in guide_html
                assert 'class="btn btn-secondary city-find"' in guide_html

            seo_cfg = seo_config.Config(
                brand=cfg["brand"],
                bot_username=cfg["bot_username"],
                site_url=cfg["site_url"],
                repo_url=cfg["repo_url"],
                web_endpoint="https://api.example.org",
                langs=("ru", "en", "zh"),
                cities=(
                    seo_config.City(
                        id="test_city_xx",
                        name_ru="Тест Град",
                        name_en="Test Town",
                        country_code="XX",
                        dishes=synth_city["specialties"],
                        center_lat=0.0,
                        center_lon=0.0,
                        radius_km=20.0,
                    ),
                ),
            )
            assert seo_enhance._ORDER_TEMPLATES == specialties._ORDER_TEMPLATES
            assert seo_enhance._DEFAULT_ORDER_TEMPLATE == specialties._DEFAULT_ORDER_TEMPLATE
            seo_enhance.run(seo_cfg, site_out, today="2026-12-27")
            first_pass = {
                lg: (site_out / f"{lg}/guide/test_city_xx.html").read_text(encoding="utf-8")
                for lg in ("ru", "en", "zh")
            }
            seo_enhance.run(seo_cfg, site_out, today="2026-12-27")
            for lg in ("ru", "en", "zh"):
                second_html = (site_out / f"{lg}/guide/test_city_xx.html").read_text(encoding="utf-8")
                assert second_html == first_pass[lg], f"seo enhance not idempotent for {lg}"
                assert second_html.count("static/finder.css") == 1
                assert second_html.count("static/finder.js") == 1
                assert 'class="btn btn-secondary dish-find"' in second_html
                assert 'data-endpoint="https://api.example.org"' in second_html
                assert 'class="order-phrase"' in second_html and "1 Test Soup, please!" in second_html
                assert f"site_guide_{lg}_test_city_xx" in second_html
                ld_blocks = [
                    json.loads(b)
                    for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', second_html)
                ]
                article = next(b for b in ld_blocks if b.get("@type") == "Article")
                assert article.get("dateModified") == "2026-12-27", article
                assert article.get("publisher", {}).get("name") == cfg["brand"], article
            for lg in ("ru", "en", "zh"):
                land_html = (site_out / f"{lg}/index.html").read_text(encoding="utf-8")
                ld_blocks = [
                    json.loads(b)
                    for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', land_html)
                ]
                sw = next(b for b in ld_blocks if b.get("@type") == "SoftwareApplication")
                assert sw.get("operatingSystem") == ["Web", "Telegram"], sw
                assert sw.get("url") == cfg["site_url"].rstrip("/") + "/", sw
            assert (site_out / "llms.txt").read_text(encoding="utf-8") == llms

            report = seo_audit.audit_dir(seo_cfg, site_out)
            assert report.counts[seo_audit.CRITICAL] == 0, [i.line for i in report.items if i.severity == seo_audit.CRITICAL]
            assert (site_out / "static/finder.css").stat().st_size < 60 * 1024
        finally:
            specialties.load = saved_load
            seo_generated.GENERATED_DIR = saved_gen_dir
            seo_enhance.GENERATED_DIR = saved_enh_gen_dir

        # Проверка finder.js: синтаксис и инварианты безопасности
        finder_js_path = bs.SRC / "static" / "finder.js"
        finder_src = finder_js_path.read_text(encoding="utf-8")
        assert "innerHTML" not in finder_src
        assert "safeHttpsUrl" in finder_src and "AbortController" in finder_src
        assert "withSourceTag" in finder_src and "utm_source" in finder_src
        assert "ru:" in finder_src and "en:" in finder_src and "zh:" in finder_src
        if shutil.which("node"):
            assert subprocess.run(["node", "--check", str(finder_js_path)], check=False).returncode == 0

    print("site ok")


if __name__ == "__main__":
    main()

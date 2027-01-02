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
        assert {
            "index.html",
            "404.html",
            "robots.txt",
            "sitemap.xml",
            ".nojekyll",
            "static/style.css",
            "ru/index.html",
            "en/index.html",
            "ru/terms.html",
            "en/terms.html",
            "ru/privacy.html",
            "en/privacy.html",
            "ru/consent.html",
            "en/consent.html",
        } <= got, got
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
            main_text = page_html[page_html.index("<main") : page_html.index("</main>")]
            for item in content[lang]["pains"]["items"]:
                if item.get("id") != "guides":
                    assert (
                        bs.esc(item["pain"]) in main_text
                        and bs.esc(item["fix"].replace("{bot}", cfg["bot_username"])) in main_text
                    )
            jargon = ("Foursquare", "Geoapify", "OpenStreetMap", "Overpass", "Mapbox", "inline", "API", "Redis", "FSM")
            jargon += ("кэш", "провайдер", "радиус") if lang == "ru" else ("cache", "provider", "radius")
            assert not [w for w in jargon if w.lower() in main_text.lower()], (
                lang,
                [w for w in jargon if w.lower() in main_text.lower()],
            )
            assert main_text.index('id="pains"') < main_text.index('id="how"') < main_text.index('id="faq"')
        assert not re.search(r'(?:href|src)="/', ru), "абсолютные пути сломают сайт под /<repo>/"

        # 2. условия берут текст «Покупки» из локали бота (один источник правды)
        from bot.services.translator import get_string

        for lang in ("ru", "en"):
            terms = (out / f"{lang}/terms.html").read_text(encoding="utf-8")
            assert get_string("terms_text", lang=lang).split(".")[0] in terms, lang
            priv = (out / f"{lang}/privacy.html").read_text(encoding="utf-8")
            assert cfg["policy_date"] in priv and "Mapbox" in priv and "/feedback" in priv
            consent = (out / f"{lang}/consent.html").read_text(encoding="utf-8")
            assert cfg["policy_date"] in consent, lang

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
            assert (
                'class="order-phrase"' in en_guide and "Cho tôi 1 phần" in en_guide and "Show to the waiter" in en_guide
            )
            assert "site_guide_en_hanoi" in en_guide
            robots = (out / "robots.txt").read_text(encoding="utf-8")
            assert "User-agent: OAI-SearchBot\nAllow: /" in robots and "Sitemap:" in robots
            assert bs._shape(bs.load_content("zh")) == bs._shape(bs.load_content("en"))
            ru_index = (out / "ru/index.html").read_text(encoding="utf-8")
            assert (
                "Что попробовать здесь" in ru_index and "guide/index.html" in ru_index
            )  # теперь есть что рекламировать
            assert bs.check(out) == [], bs.check(out)
        finally:
            specialties.load = real_load

        # 7. проверка ловит битые ссылки и плейсхолдеры
        (out / "ru/index.html").write_text(
            '<html lang="ru"><title>t</title><a href="nope.html">x</a>{bot}', encoding="utf-8"
        )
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
                assert 'data-privacy-url="../privacy.html"' in guide_html
                assert 'data-consent-url="../consent.html"' in guide_html
                assert f'data-consent-version="{cfg["policy_date"]}"' in guide_html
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
                assert 'data-privacy-url="../privacy.html"' in second_html
                assert 'data-consent-url="../consent.html"' in second_html
                assert f'data-consent-version="{cfg["policy_date"]}"' in second_html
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
                    json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', land_html)
                ]
                sw = next(b for b in ld_blocks if b.get("@type") == "SoftwareApplication")
                assert sw.get("operatingSystem") == ["Web", "Telegram"], sw
                assert sw.get("url") == cfg["site_url"].rstrip("/") + "/", sw
            assert (site_out / "llms.txt").read_text(encoding="utf-8") == llms

            report = seo_audit.audit_dir(seo_cfg, site_out)
            assert report.counts[seo_audit.CRITICAL] == 0, [
                i.line for i in report.items if i.severity == seo_audit.CRITICAL
            ]
            assert (site_out / "static/finder.css").stat().st_size < 60 * 1024
        finally:
            specialties.load = saved_load
            seo_generated.GENERATED_DIR = saved_gen_dir
            seo_enhance.GENERATED_DIR = saved_enh_gen_dir

        # Проверка finder.js и kit.js: синтаксис, инварианты безопасности и белый список ключей storage
        finder_js_path = bs.SRC / "static" / "finder.js"
        kit_js_path = bs.SRC / "static" / "kit.js"
        finder_src = finder_js_path.read_text(encoding="utf-8")
        kit_src = kit_js_path.read_text(encoding="utf-8")
        assert "innerHTML" not in finder_src and "innerHTML" not in kit_src
        assert "safeHttpsUrl" in finder_src and "AbortController" in finder_src
        assert "withSourceTag" in finder_src and "utm_source" in finder_src and "site_dish_" in finder_src
        assert "ru:" in finder_src and "en:" in finder_src and "zh:" in finder_src
        assert 'method: "POST"' in finder_src and "roundCoord" in finder_src and "10000" in finder_src
        assert "nn-geo-consent" in finder_src and "clearGeoConsent" in finder_src

        def _strip_js_comments(src: str) -> str:
            no_block = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
            return re.sub(r"(?m)^\s*//.*$", "", no_block)

        kit_code = _strip_js_comments(kit_src)
        finder_code = _strip_js_comments(finder_src)
        for name, code in (("kit.js", kit_code), ("finder.js", finder_code)):
            for forbidden_api in ("document.cookie", "indexedDB"):
                assert forbidden_api not in code, (name, forbidden_api)
            assert "localStorage[" not in code and "sessionStorage[" not in code, name

        assert "sessionStorage" not in kit_code
        kit_ls_keys = set(re.findall(r'localStorage\.(?:getItem|setItem|removeItem)\("([^"]*)"', kit_code))
        assert kit_ls_keys == {"nn_notrack"}, kit_ls_keys
        assert len(re.findall(r"localStorage", kit_code)) == len(
            re.findall(r'localStorage\.(?:getItem|setItem)\("nn_notrack"', kit_code)
        )

        assert 'PREFS_KEY = "nn_finder_prefs"' in finder_code
        assert 'CONSENT_KEY = "nn_geo_consent"' in finder_code
        assert 'SOURCE_KEY = "nn_ref_src"' in finder_code
        finder_ls_args = set(re.findall(r"localStorage\.(?:getItem|setItem|removeItem)\(\s*([^,\)\s]+)", finder_code))
        assert finder_ls_args == {"PREFS_KEY", "CONSENT_KEY"}, finder_ls_args
        finder_ss_args = set(re.findall(r"sessionStorage\.(?:getItem|setItem|removeItem)\(\s*([^,\)\s]+)", finder_code))
        assert finder_ss_args == {"SOURCE_KEY"}, finder_ss_args
        if shutil.which("node"):
            assert subprocess.run(["node", "--check", str(finder_js_path)], check=False).returncode == 0
            assert subprocess.run(["node", "--check", str(kit_js_path)], check=False).returncode == 0

        # 9. Самостоятельные страницы блюд (/{lang}/dish/{dish_id}.html): генерация, перелинковка,
        # Web Finder, JSON-LD (без Recipe), llms.txt и идемпотентность на синтетическом блюде test_soup_xx
        dish_site_out = Path(tmp) / "_site_dish"
        for lg, dname, h1, mt, md, body_txt in (
            (
                "ru",
                "Тестовый суп",
                "Тестовый суп в Тест Граде — что это и как есть",
                "Тестовый суп в Тест Граде: что это и как его есть",
                "Подробный гид по синтетическому Тестовому супу в Тест Граде: состав, региональное происхождение, подача и как заказать.",
                "Подробный проверенный текст о синтетическом блюде Тестовый суп в городе Тест Град с описанием состава, способа подачи, регионального происхождения, отличий от похожих блюд и практических советов для путешественников на месте. "
                * 4,
            ),
            (
                "en",
                "Test Soup",
                "Test Soup in Test Town: what it is and how to eat it",
                "Test Soup in Test Town: what it is & how to eat it",
                "Complete synthetic guide to Test Soup in Test Town: ingredients, regional origin, local serving tips and how to order it nearby.",
                "Detailed verified guide to synthetic Test Soup in Test Town covering regional origin, broth ingredients, serving garnishes, local eating etiquette, differences from similar dishes, and practical ordering tips for travelers exploring local food. "
                * 4,
            ),
            (
                "zh",
                "测试汤",
                "测试城测试汤：特色食材与地道吃法",
                "测试城测试汤：是什么及地道吃法指南",
                "测试城招牌合成美食测试汤全指南：详细介绍食材搭配、地方起源、地道吃法、相似菜品区别与当地点菜短语。",
                "这是一段用于自动化测试的完整中文菜品介绍，包含测试城测试汤的地方起源、主要食材搭配、地道食用步骤、与相似菜品的区别以及旅行者在当地点菜和识别招牌的实用建议，确保页面内容充实并满足质量审计标准。"
                * 3,
            ),
        ):
            dp = fake_gen_dir / "dishes" / lg / "test_soup_xx.json"
            dp.parent.mkdir(parents=True, exist_ok=True)
            dp.write_text(
                json.dumps(
                    {
                        "dish_id": "test_soup_xx",
                        "city_id": "test_city_xx",
                        "lang": lg,
                        "generated_at": "2026-12-29",
                        "dish_name": dname,
                        "h1": h1,
                        "meta_title": mt,
                        "meta_description": md,
                        "summary": body_txt,
                        "origin": body_txt,
                        "ingredients": body_txt,
                        "how_to_eat": body_txt,
                        "comparison": body_txt,
                        "faq": [{"q": "Q1?", "a": "A1."}, {"q": "Q2?", "a": "A2."}],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        try:
            specialties.load = lambda: synth_dict
            seo_generated.GENERATED_DIR = fake_gen_dir
            seo_enhance.GENERATED_DIR = fake_gen_dir
            bs.build(dish_site_out, {**cfg, "web_endpoint": "https://api.example.org"})
            st1 = seo_enhance.run(seo_cfg, dish_site_out, today="2026-12-29")
            assert st1["dishes"] == 3, st1
            first_dish = {
                lg: (dish_site_out / f"{lg}/dish/test_soup_xx.html").read_text(encoding="utf-8")
                for lg in ("ru", "en", "zh")
            }
            first_llms = (dish_site_out / "llms.txt").read_text(encoding="utf-8")
            seo_enhance.run(seo_cfg, dish_site_out, today="2026-12-29")
            assert (dish_site_out / "llms.txt").read_text(encoding="utf-8") == first_llms
            assert "## Dish Guides" in first_llms and "/en/dish/test_soup_xx.html" in first_llms
            assert bs.check(dish_site_out) == [], bs.check(dish_site_out)
            sm = (dish_site_out / "sitemap.xml").read_text(encoding="utf-8")
            for lg in ("ru", "en", "zh"):
                d_html = (dish_site_out / f"{lg}/dish/test_soup_xx.html").read_text(encoding="utf-8")
                assert d_html == first_dish[lg], f"dish page not idempotent for {lg}"
                assert 'class="btn dish-find"' in d_html and 'data-dish="test_soup_xx"' in d_html
                assert 'class="order-phrase"' in d_html and "1 Test Soup, please!" in d_html
                assert f"site_dish_{lg}_test_city_xx" in d_html
                assert "../guide/test_city_xx.html" in d_html
                assert f"/{lg}/dish/test_soup_xx.html" in sm
                g_html = (dish_site_out / f"{lg}/guide/test_city_xx.html").read_text(encoding="utf-8")
                assert "../dish/test_soup_xx.html" in g_html
                ld_blocks = [
                    json.loads(b) for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', d_html)
                ]
                ld_types = {b.get("@type") for b in ld_blocks}
                assert {"BreadcrumbList", "Article", "FAQPage"} <= ld_types, ld_types
                assert "Recipe" not in ld_types, ld_types
            rep = seo_audit.audit_dir(seo_cfg, dish_site_out)
            assert rep.counts[seo_audit.CRITICAL] == 0, [i.line for i in rep.items if i.severity == seo_audit.CRITICAL]
            dish_warns = [
                i.line for i in rep.items if "/dish/" in i.page and i.severity in (seo_audit.CRITICAL, seo_audit.WARN)
            ]
            assert not dish_warns, dish_warns
        finally:
            specialties.load = saved_load
            seo_generated.GENERATED_DIR = saved_gen_dir
            seo_enhance.GENERATED_DIR = saved_enh_gen_dir

        # Проверка валидности всех закоммиченных кэшей блюд в site/generated/dishes/
        dishes_root = seo_generated.GENERATED_DIR / "dishes"
        if dishes_root.is_dir():
            for p in sorted(dishes_root.rglob("*.json")):
                errs = seo_generated.validate_dish(json.loads(p.read_text(encoding="utf-8")))
                assert not errs, f"{p}: {errs}"

        # 10. AEO-бенчмарк и проверка OAI-SearchBot (seo/aeo.py + seo/aeo_prompts.json)
        import csv
        from types import SimpleNamespace

        from seo import aeo as seo_aeo

        real_spec = specialties.load()["cities"]
        known_map = {cid: {d["id"] for d in c["specialties"]} for cid, c in real_spec.items()}
        prompts_data = seo_aeo.load_prompts()
        assert seo_aeo.validate_prompts(prompts_data, known_map) == []
        cats = {p["category"] for p in prompts_data["prompts"]}
        assert {"informational", "comparison", "product_tool"} <= cats, cats
        assert len(prompts_data["prompts"]) >= 20

        run1 = Path(tmp) / "aeo_run1.csv"
        run2 = Path(tmp) / "aeo_run2.csv"
        n_rows = seo_aeo.init_run_csv(run1, runs=2, engine="chatgpt")
        assert n_rows == len(prompts_data["prompts"]) * 2
        with run1.open("r", encoding="utf-8", newline="") as f:
            r1_rows = list(csv.DictReader(f))
        r1_rows[0].update(
            citation="1", mention="0", recommendation="0", cited_url="https://nearbyninja.top/ru/guide/nha_trang.html"
        )
        r1_rows[1].update(citation="1", mention="0", recommendation="0")
        r1_rows[2].update(citation="0", mention="0", recommendation="0")
        with run1.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(seo_aeo.CSV_FIELDS))
            w.writeheader()
            w.writerows(r1_rows)

        seo_aeo.init_run_csv(run2, runs=1, engine="chatgpt")
        with run2.open("r", encoding="utf-8", newline="") as f:
            r2_rows = list(csv.DictReader(f))
        r2_rows[0].update(citation="1", mention="1", recommendation="1")
        r2_rows[1].update(citation="1", mention="0", recommendation="0")
        with run2.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(seo_aeo.CSV_FIELDS))
            w.writeheader()
            w.writerows(r2_rows)

        s1, md1 = seo_aeo.score_csv(run1)
        assert s1["completed"] == 3 and len(s1["cited_no_mention"]) == 1 and len(s1["zero_visibility"]) == 1, s1
        assert "Цитируют, но не упоминают бренд" in md1
        s2, md2 = seo_aeo.score_csv(run2, prev_path=run1)
        assert s2["completed"] == 2 and s2["overall"]["citation"] == 100.0 and "Динамика vs прошлый" in md2, md2

        class _FakeClient:
            def __init__(self, responses):
                self.responses = responses

            def get(self, url):
                code, hdrs, text = self.responses[url]
                return SimpleNamespace(status_code=code, headers=hdrs, text=text)

        base = "https://example.org"
        api = "https://api.example.org"
        ok_client = _FakeClient(
            {
                f"{base}/robots.txt": (
                    200,
                    {},
                    "User-agent: OAI-SearchBot\nAllow: /\nSitemap: https://example.org/sitemap.xml",
                ),
                f"{base}/sitemap.xml": (
                    200,
                    {},
                    "<urlset><url><loc>https://example.org/en/dish/x.html</loc></url></urlset>",
                ),
                f"{base}/llms.txt": (200, {}, "Web Finder\n\n## Dish Guides\n- x"),
                f"{base}/en/guide/nha_trang.html": (200, {}, '<p class="order-phrase"></p>"dateModified":"2026-12-29"'),
                f"{base}/en/dish/nem_nuong_nha_trang.html": (
                    200,
                    {},
                    '<p class="order-phrase"></p>dish-find dateModified',
                ),
                f"{base}/ru/dish/cao_lau_hoi_an.html": (200, {}, '<p class="order-phrase"></p>dish-find FAQPage'),
                f"{api}/openapi.json": (200, {}, '{"openapi":"3.1.0","paths":{"/v1/search":{}}}'),
            }
        )
        ok_res = seo_aeo.check_bots(base, api, client=ok_client)
        assert all(r.ok for r in ok_res), ok_res
        assert "OAI-SearchBot Readiness" in seo_aeo.format_bot_report(ok_res, base, api)

        waf_client = _FakeClient(
            {
                **ok_client.responses,
                f"{api}/openapi.json": (200, {"cf-mitigated": "challenge"}, "Just a moment..."),
                f"{base}/robots.txt": (403, {}, "Forbidden"),
            }
        )
        waf_res = {r.name: r for r in seo_aeo.check_bots(base, api, client=waf_client)}
        assert not waf_res["api_openapi"].ok and "WAF" in waf_res["api_openapi"].detail
        assert not waf_res["robots.txt"].ok and waf_res["robots.txt"].status == 403

        # 11. Канонический EN-корень (/), чистый sitemap, дедуп OG, переключатель zh, отключение Метрики, kit.js, consent.html и IndexNow
        import os
        from datetime import date as _date

        from seo import engines as seo_engines
        from seo import indexnow as seo_indexnow

        root_site = Path(tmp) / "_site_root"
        saved_env = os.environ.get("YANDEX_METRICA_ID")
        try:
            specialties.load = lambda: synth_dict
            seo_generated.GENERATED_DIR = fake_gen_dir
            seo_enhance.GENERATED_DIR = fake_gen_dir
            os.environ["YANDEX_METRICA_ID"] = "115511240"
            meta = seo_engines.load(seo_cfg)
            assert meta.yandex_metrica_id == "", meta
            assert seo_engines.metrica_block(meta) == ""
            bs.build(root_site, {**cfg, "web_endpoint": "https://api.example.org"})
            seo_enhance.run(seo_cfg, root_site, today="2026-12-31")
            snap_targets = (
                "index.html",
                "en/index.html",
                "ru/index.html",
                "zh/index.html",
                "ru/terms.html",
                "ru/consent.html",
                "en/consent.html",
                "zh/consent.html",
                "en/guide/index.html",
                "en/dish/test_soup_xx.html",
            )
            pass1 = {p: (root_site / p).read_text(encoding="utf-8") for p in snap_targets}
            seo_enhance.run(seo_cfg, root_site, today="2026-12-31")
            for p in snap_targets:
                assert (root_site / p).read_text(encoding="utf-8") == pass1[p], f"not idempotent: {p}"

            root_html = pass1["index.html"]
            assert 'http-equiv="refresh"' not in root_html.lower()
            assert "location.replace" not in root_html
            assert f'<link rel="canonical" href="{cfg["site_url"].rstrip("/")}/">' in root_html
            assert f'<link rel="alternate" hreflang="x-default" href="{cfg["site_url"].rstrip("/")}/">' in root_html
            assert '<meta property="og:locale" content="en_US">' in root_html
            assert 'og:locale:alternate" content="en_US"' not in root_html
            assert '"@type": "SoftwareApplication"' in root_html
            assert 'href="ru/index.html"' in root_html and 'href="zh/index.html"' in root_html

            forbidden_hosts = (
                "mc.yandex",
                "metrika",
                "google-analytics.com",
                "googletagmanager",
                "fonts.googleapis",
                "fonts.gstatic",
            )
            for html_path in sorted(root_site.rglob("*.html")):
                rel_p = html_path.relative_to(root_site).as_posix()
                text = html_path.read_text(encoding="utf-8")
                low = text.lower()
                for host in forbidden_hosts:
                    assert host not in low, (rel_p, host)
                if rel_p not in ("404.html", "app/index.html"):
                    assert "privacy.html" in text and "consent.html" in text, rel_p
                    assert "static/kit.js" in text, rel_p
                    assert not re.search(r'src="/static/kit\.js', text), rel_p

            for lg in ("ru", "en", "zh"):
                assert cfg["policy_date"] in pass1[f"{lg}/consent.html"], lg

            en_alias = pass1["en/index.html"]
            assert f'<link rel="canonical" href="{cfg["site_url"].rstrip("/")}/">' in en_alias
            for lg in ("ru", "zh"):
                assert (
                    f'<link rel="alternate" hreflang="en" href="{cfg["site_url"].rstrip("/")}/">'
                    in pass1[f"{lg}/index.html"]
                )
                assert (
                    f'<link rel="alternate" hreflang="x-default" href="{cfg["site_url"].rstrip("/")}/">'
                    in pass1[f"{lg}/index.html"]
                )

            ru_terms = pass1["ru/terms.html"]
            assert ru_terms.count('property="og:type"') == 1
            assert ru_terms.count('property="og:title"') == 1
            sw_match = re.search(r'<span class="lang">(.*?)</span>', ru_terms, re.DOTALL)
            assert sw_match and "中文" in sw_match.group(1), sw_match

            en_gidx = pass1["en/guide/index.html"]
            assert "../dish/test_soup_xx.html" in en_gidx

            sm_root = (root_site / "sitemap.xml").read_text(encoding="utf-8")
            site_base = cfg["site_url"].rstrip("/")
            assert f"<loc>{site_base}/</loc>" in sm_root
            assert "/en/index.html</loc>" not in sm_root
            assert (
                "terms.html</loc>" not in sm_root
                and "privacy.html</loc>" not in sm_root
                and "consent.html</loc>" not in sm_root
            )
            assert f"<loc>{site_base}/ru/index.html</loc>" in sm_root
            assert f"<loc>{site_base}/zh/index.html</loc>" in sm_root

            sample_sm = (
                f'<?xml version="1.0" encoding="UTF-8"?>'
                f"<urlset>"
                f"<url><loc>{site_base}/</loc><lastmod>2026-12-30</lastmod></url>"
                f"<url><loc>{site_base}/ru/index.html</loc><lastmod>2026-12-20</lastmod></url>"
                f"</urlset>"
            )
            assert seo_indexnow.sitemap_urls(sample_sm, seo_cfg) == [f"{site_base}/", f"{site_base}/ru/index.html"]
            assert seo_indexnow.sitemap_urls(sample_sm, seo_cfg, since_days=2, today=_date(2026, 12, 31)) == [
                f"{site_base}/"
            ]

            rep_root = seo_audit.audit_dir(seo_cfg, root_site)
            assert rep_root.counts[seo_audit.CRITICAL] == 0, [
                i.line for i in rep_root.items if i.severity == seo_audit.CRITICAL
            ]
            other_warns = [
                i.line
                for i in rep_root.items
                if i.severity == seo_audit.WARN and not (i.check == "thin-content" and "test_city_xx.html" in i.page)
            ]
            assert not other_warns, other_warns
        finally:
            specialties.load = saved_load
            seo_generated.GENERATED_DIR = saved_gen_dir
            seo_enhance.GENERATED_DIR = saved_enh_gen_dir
            if saved_env is None:
                os.environ.pop("YANDEX_METRICA_ID", None)
            else:
                os.environ["YANDEX_METRICA_ID"] = saved_env

    print("site ok")


if __name__ == "__main__":
    main()

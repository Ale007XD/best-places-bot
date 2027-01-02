"""Офлайн-тесты автопостинга в соцсети (scripts/social).

Сеть, aiogram и redis не требуются: используются синтетические test_*-фикстуры,
Pillow и подменяемый HTTP-транспорт.
"""

from __future__ import annotations

import json
import re
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

from PIL import Image

from scripts.social import __main__ as cli
from scripts.social import cards, content, publishers
from scripts.social.http import Response
from seo.config import City, Config

_SOC_START_RE = re.compile(r"^soc_[a-z0-9_]{1,40}$")


def _sample_config() -> Config:
    city_a = City(
        id="test_city_vn",
        name_ru="Тестоград",
        name_en="Testville",
        country_code="VN",
        dishes=[
            {
                "id": "test_dish_alpha",
                "title_ru": "Суп Тестовый с травами & лаймом <острый>",
                "title_en": "Test Herb Soup & Lime <spicy>",
                "title_local": "Phở thử nghiệm đặc biệt",
                "title_ascii": "pho thu nghiem dac biet",
                "short_desc": "Ароматный бульон с рисовой лапшой, зеленью и хрустящим луком. " * 6,
                "short_desc_en": "Fragrant broth with rice noodles, herbs and crispy shallots. " * 6,
                "how_to_eat": "Добавьте лайм, чили и свежие ростки прямо перед подачей. " * 4,
                "how_to_eat_en": "Add lime, chili and fresh sprouts right before eating. " * 4,
                "cuisine_tags": ["vietnamese", "noodle", "soup"],
                "verified": True,
                "image": {
                    "url": "https://example.org/test_dish_alpha.jpg",
                    "author": "TestAuthor",
                    "license": "CC BY-SA 4.0",
                    "source_url": "https://commons.wikimedia.org/wiki/File:Test.jpg",
                },
            },
            {
                "id": "test_dish_no_img",
                "title_ru": "Блюдо без фото",
                "title_en": "No Photo Dish",
                "title_local": "Món không ảnh",
                "short_desc": "Описание блюда без изображения.",
                "how_to_eat": "Есть горячим.",
                "cuisine_tags": ["local"],
                "verified": True,
            },
        ],
    )
    city_b = City(
        id="test_city_th",
        name_ru="Тестпукет",
        name_en="Testphuket",
        country_code="TH",
        dishes=[
            {
                "id": "test_dish_beta",
                "title_ru": "Лапша Тестовая",
                "title_en": "Test Noodles",
                "title_local": "หมี่ทดสอบ",
                "short_desc": "Жареная яичная лапша с морепродуктами и соусом.",
                "how_to_eat": "Перемешайте с яйцом пашот и добавьте лайм.",
                "cuisine_tags": ["thai", "seafood"],
                "verified": True,
                "image": {
                    "url": "https://example.org/test_dish_beta.jpg",
                    "author": "AuthorB",
                    "license": "CC BY 4.0",
                },
            },
        ],
    )
    return Config(
        brand="NearbyNinja",
        bot_username="NearbyNinjaBot",
        site_url="https://nearbyninja.top",
        repo_url="https://github.com/Ale007XD/best-places-bot",
        langs=("ru", "en"),
        cities=(city_a, city_b),
    )


def _fake_photo(color: tuple[int, int, int] = (180, 90, 40)) -> Image.Image:
    img = Image.new("RGB", (1200, 800), color)
    for x in range(0, 1200, 40):
        for y in range(0, 800, 40):
            if (x // 40 + y // 40) % 2 == 0:
                img.paste((color[0], min(255, color[1] + 50), color[2]), (x, y, x + 20, y + 20))
    return img


def test_content_and_limits() -> None:
    cfg = _sample_config()
    pool_img = content.eligible_dishes(cfg, require_image=True)
    assert [(c.id, d["id"]) for c, d in pool_img] == [
        ("test_city_th", "test_dish_beta"),
        ("test_city_vn", "test_dish_alpha"),
    ]
    pool_all = content.eligible_dishes(cfg, require_image=False)
    assert len(pool_all) == 3

    # Ротация по дате и interval_days.
    d0 = date(2026, 12, 1)
    d1 = date(2026, 12, 4)
    p0 = content.pick_dish(cfg, today=d0, interval_days=3)
    p1 = content.pick_dish(cfg, today=d1, interval_days=3)
    assert (p0[0].id, p0[1]["id"]) != (p1[0].id, p1[1]["id"])

    # Явный выбор блюда работает даже без image.url.
    c_no, d_no = content.pick_dish(cfg, dish_ref="test_city_vn:test_dish_no_img")
    assert c_no.id == "test_city_vn" and d_no["id"] == "test_dish_no_img"

    # Несуществующий город/блюдо.
    for kwargs in (
        {"dish_ref": "test_missing:nope"},
        {"city_id": "test_missing"},
    ):
        try:
            content.pick_dish(cfg, **kwargs)
            raise AssertionError(f"expected SocialError for {kwargs}")
        except content.SocialError:
            pass

    # Проверка взвешенной длины Threads (эмодзи дороже 1 знака).
    assert content.threads_weighted_len("abc") == 3
    assert content.threads_weighted_len("🍜") == 4
    assert content.sanitize_topic_tag("Еда. в Ханое & рядом" * 4) == ("Еда в Ханое рядом" * 4)[:50].strip()
    assert "." not in content.sanitize_topic_tag("a.b&c")
    assert "&" not in content.sanitize_topic_tag("a.b&c")

    # Проверка обоих языков на длинных описаниях со спецсимволами HTML.
    city, dish = content.pick_dish(cfg, dish_ref="test_city_vn:test_dish_alpha")
    for lang in ("ru", "en"):
        bundle = content.build_bundle(cfg, city, dish, lang=lang, featured_dir=Path("/nonexistent"))
        assert content.threads_weighted_len(bundle.threads_text) <= content.THREADS_MAX_WEIGHT, (
            lang,
            content.threads_weighted_len(bundle.threads_text),
        )
        assert content.count_links(bundle.threads_text) <= content.THREADS_MAX_LINKS
        assert bundle.guide_url in bundle.threads_text
        assert "TestAuthor" in bundle.threads_text and "CC BY-SA 4.0" in bundle.threads_text
        assert len(bundle.instagram_caption) <= content.IG_MAX_CAPTION
        assert "@NearbyNinjaBot" in bundle.instagram_caption
        assert len(bundle.vk_text) <= content.VK_MAX_TEXT
        assert len(bundle.telegram_html) <= content.TG_MAX_CAPTION
        assert "<острый>" not in bundle.telegram_html and "<spicy>" not in bundle.telegram_html
        assert "&lt;" in bundle.telegram_html and "&amp;" in bundle.telegram_html
        assert len(bundle.alt_texts) == 3 and all(len(a) <= content.ALT_MAX_LEN for a in bundle.alt_texts)

        # Все deep-link метки соответствуют фильтру user_handlers.py.
        for plat in ("th", "vk", "tg"):
            url = content.bot_start_url(cfg.bot_username, plat, city.id)
            payload = url.split("?start=", 1)[1]
            assert _SOC_START_RE.fullmatch(payload), payload

        # Сериализация в manifest и обратно.
        assert content.PostBundle.from_dict(bundle.to_dict()) == bundle


def test_card_rendering() -> None:
    cfg = _sample_config()
    city, dish = content.pick_dish(cfg, dish_ref="test_city_vn:test_dish_alpha")
    with tempfile.TemporaryDirectory() as tmp:
        for lang in ("ru", "en"):
            bundle = content.build_bundle(cfg, city, dish, lang=lang, featured_dir=Path("/nonexistent"))
            # С фото.
            out_photo = Path(tmp) / f"{lang}_photo"
            paths = cards.render_carousel(bundle, out_photo, photo_image=_fake_photo())
            assert [p.name for p in paths] == ["slide_1.jpg", "slide_2.jpg", "slide_3.jpg"]
            for p in paths:
                assert 0 < p.stat().st_size < cards.MAX_JPEG_BYTES
                with Image.open(p) as im:
                    assert im.format == "JPEG"
                    assert im.mode == "RGB"
                    assert im.size == (cards.CARD_W, cards.CARD_H)
                    extrema = im.getextrema()
                    assert any(hi > lo for lo, hi in extrema), p

            # Без фото (fallback на сетку).
            out_fb = Path(tmp) / f"{lang}_fallback"
            fb_paths = cards.render_carousel(bundle, out_fb, photo_image=None, fetch_photo=False)
            assert len(fb_paths) == 3
            with Image.open(fb_paths[0]) as im:
                assert im.size == (cards.CARD_W, cards.CARD_H) and im.format == "JPEG"

        # Определение письменности и рендер тайского, вьетнамского, ланкийского (сингальский/тамильский) и балийского.
        assert cards.detect_script("ต้มยำกุ้งน้ำข้น") == "thai"
        assert cards.detect_script("කොත්තු රොටි") == "sinhala"
        assert cards.detect_script("கொத்து ரொட்டி") == "tamil"
        assert cards.detect_script("ᬩᬩᬶᬕᬸᬮᬶᬂ") == "balinese"
        assert cards.detect_script("Phở bò") == "default"
        assert cards.detect_script("Babi Guling") == "default"

        script_cases = [
            ("test_lk_si", "LK", "Sri Lanka", "කොත්තු රොටි"),
            ("test_lk_ta", "LK", "Sri Lanka", "கொத்து ரொட்டி"),
            ("test_id_ba", "ID", "Indonesia", "ᬩᬩᬶᬕᬸᬮᬶᬂ"),
            ("test_th", "TH", "Thailand", "ต้มยำกุ้งน้ำข้น"),
            ("test_vn", "VN", "Vietnam", "Phở bò đặc biệt"),
        ]
        for cid, cc, expected_country, local_name in script_cases:
            c_sc = City(
                id=cid,
                name_ru=cid,
                name_en=cid,
                country_code=cc,
                dishes=[
                    {
                        "id": f"{cid}_dish",
                        "title_ru": "Тестовое блюдо",
                        "title_en": "Test Local Dish With A Fairly Long Descriptive Name",
                        "title_local": local_name,
                        "short_desc": "Описание.",
                        "short_desc_en": "Short description.",
                        "how_to_eat": "Есть тёплым.",
                        "how_to_eat_en": "Eat warm.",
                        "verified": True,
                    }
                ],
            )
            b_sc = content.build_bundle(cfg, c_sc, c_sc.dishes[0], lang="en", featured_dir=Path("/nonexistent"))
            assert b_sc.country_name == expected_country
            out_sc = Path(tmp) / cid
            sc_paths = cards.render_carousel(b_sc, out_sc, photo_image=None, fetch_photo=False)
            assert len(sc_paths) == 3
            with Image.open(sc_paths[1]) as im:
                assert im.size == (cards.CARD_W, cards.CARD_H) and im.format == "JPEG"


def test_publishers_and_secrets() -> None:
    cfg = _sample_config()
    city, dish = content.pick_dish(cfg, dish_ref="test_city_vn:test_dish_alpha")
    bundle = content.build_bundle(cfg, city, dish, lang="ru", featured_dir=Path("/nonexistent"))
    media_urls = [f"https://example.org/social/slide_{i}.jpg" for i in (1, 2, 3)]

    def ok_json(payload: dict[str, Any], status: int = 200) -> Response:
        return Response(status, json.dumps(payload).encode("utf-8"), {"content-type": "application/json"})

    # check_public_media_urls: ok / 404 / wrong content-type
    publishers.check_public_media_urls(
        media_urls,
        transport=lambda m, u, **_kw: Response(200, b"", {"content-type": "image/jpeg"}),
    )
    for bad_resp in (
        Response(404, b"", {"content-type": "image/jpeg"}),
        Response(200, b"", {"content-type": "image/png"}),
    ):
        try:
            publishers.check_public_media_urls(media_urls[:1], transport=lambda m, u, _r=bad_resp, **_kw: _r)
            raise AssertionError("expected SocialPublishError")
        except publishers.SocialPublishError:
            pass

    # Threads: 3 child + parent + poll (IN_PROGRESS -> FINISHED) + publish
    th_calls: list[tuple[str, str, dict[str, Any]]] = []
    th_poll_n = 0
    th_secret = "TH_SUPER_SECRET_TOKEN"

    def th_transport(method: str, url: str, *, params=None, data=None, **_kw) -> Response:
        nonlocal th_poll_n
        th_calls.append((method, url, data or params or {}))
        if method == "POST" and url.endswith("/threads"):
            if (data or {}).get("is_carousel_item") == "true":
                return ok_json({"id": f"child_{len(th_calls)}"})
            return ok_json({"id": "parent_th_1"})
        if method == "GET" and url.endswith("/parent_th_1"):
            th_poll_n += 1
            return ok_json({"status": "IN_PROGRESS" if th_poll_n == 1 else "FINISHED"})
        if method == "POST" and url.endswith("/threads_publish"):
            return ok_json({"id": "pub_th_99"})
        if method == "GET" and "refresh_access_token" in url:
            return ok_json({"access_token": "NEW_TH_TOKEN", "token_type": "bearer", "expires_in": 5184000})
        raise AssertionError(f"unexpected Threads call: {method} {url}")

    sleeps: list[float] = []
    res_th = publishers.publish_threads(
        bundle,
        media_urls,
        user_id="12345",
        access_token=th_secret,
        transport=th_transport,
        sleep=sleeps.append,
    )
    assert res_th.status == "published" and res_th.post_id == "pub_th_99"
    assert th_poll_n == 2 and len(sleeps) == 3  # 2 паузы между 3 child + 1 пауза в poll
    refreshed = publishers.refresh_threads_token(th_secret, transport=th_transport)
    assert refreshed["access_token"] == "NEW_TH_TOKEN"

    # Секрет Threads не должен утекать в ошибке.
    try:
        publishers.publish_threads(
            bundle,
            media_urls[:1],
            user_id="12345",
            access_token=th_secret,
            transport=lambda *a, **kw: ok_json({"error": {"message": f"bad token {th_secret}", "code": 190}}, 400),
            sleep=lambda _s: None,
        )
        raise AssertionError("expected SocialPublishError")
    except publishers.SocialPublishError as exc:
        assert th_secret not in str(exc) and "[REDACTED]" in str(exc)

    # Instagram: non-HTTPS rejected + full carousel flow + secret redaction
    ig_secret = "IG_SUPER_SECRET_TOKEN"
    try:
        publishers.publish_instagram(
            bundle,
            ["http://insecure.example.org/1.jpg"],
            user_id="67890",
            access_token=ig_secret,
            transport=lambda *a, **kw: ok_json({}),
            sleep=lambda _s: None,
        )
        raise AssertionError("expected SocialPublishError for http://")
    except publishers.SocialPublishError:
        pass

    ig_calls: list[tuple[str, str]] = []

    def ig_transport(method: str, url: str, *, params=None, data=None, **_kw) -> Response:
        ig_calls.append((method, url))
        if method == "POST" and url.endswith("/media"):
            if (data or {}).get("is_carousel_item") == "true":
                return ok_json({"id": f"ig_c_{len(ig_calls)}"})
            return ok_json({"id": "ig_parent"})
        if method == "GET" and url.endswith("/ig_parent"):
            return ok_json({"status_code": "FINISHED"})
        if method == "POST" and url.endswith("/media_publish"):
            return ok_json({"id": "ig_pub_42"})
        raise AssertionError(f"unexpected IG call: {method} {url}")

    res_ig = publishers.publish_instagram(
        bundle,
        media_urls,
        user_id="67890",
        access_token=ig_secret,
        transport=ig_transport,
        sleep=lambda _s: None,
    )
    assert res_ig.status == "published" and res_ig.post_id == "ig_pub_42"

    # VK & Telegram работают с реальными временными JPEG.
    with tempfile.TemporaryDirectory() as tmp:
        slide_paths = cards.render_carousel(bundle, Path(tmp), photo_image=_fake_photo())

        # VK
        vk_secret = "VK_SUPER_SECRET_TOKEN"
        vk_posted: dict[str, Any] = {}
        vk_uploads = 0

        def vk_transport(method: str, url: str, *, data=None, files=None, **_kw) -> Response:
            nonlocal vk_uploads
            if url.endswith("photos.getWallUploadServer"):
                return ok_json({"response": {"upload_url": "https://pu.vk.com/upload"}})
            if url == "https://pu.vk.com/upload":
                assert files and "photo" in files
                vk_uploads += 1
                return ok_json({"server": 1, "photo": f'[{{"n":{vk_uploads}}}]', "hash": "abc"})
            if url.endswith("photos.saveWallPhoto"):
                return ok_json({"response": [{"owner_id": -999, "id": 100 + vk_uploads}]})
            if url.endswith("wall.post"):
                vk_posted.update(data or {})
                return ok_json({"response": {"post_id": 777}})
            raise AssertionError(f"unexpected VK call: {method} {url}")

        res_vk = publishers.publish_vk(
            bundle,
            slide_paths,
            group_id="999",
            access_token=vk_secret,
            transport=vk_transport,
        )
        assert res_vk.status == "published" and res_vk.post_id == "777"
        assert vk_uploads == 3
        assert vk_posted["owner_id"] == -999 and vk_posted["from_group"] == 1
        assert "photo-999_101" in vk_posted["attachments"] and bundle.vk_link in vk_posted["attachments"]

        try:
            publishers.publish_vk(
                bundle,
                slide_paths[:1],
                group_id="999",
                access_token=vk_secret,
                transport=lambda *a, **kw: ok_json({"error": {"error_code": 5, "error_msg": f"auth {vk_secret}"}}),
            )
            raise AssertionError("expected SocialPublishError")
        except publishers.SocialPublishError as exc:
            assert vk_secret not in str(exc) and "[REDACTED]" in str(exc)

        # Telegram preview (sendMediaGroup + sendMessage) и auto (только sendMediaGroup)
        tg_secret = "999999:TG_SECRET_TOKEN"
        tg_calls: list[str] = []

        def tg_transport(method: str, url: str, *, data=None, json_body=None, files=None, **_kw) -> Response:
            tg_calls.append(url.rsplit("/", 1)[-1])
            if url.endswith("/sendMediaGroup"):
                media = json.loads((data or {})["media"])
                assert len(media) == 3 and media[0]["parse_mode"] == "HTML"
                assert files and len(files) == 3
                return ok_json({"ok": True, "result": [{"message_id": 501}]})
            if url.endswith("/sendMessage"):
                assert "THREADS" in (json_body or {})["text"]
                return ok_json({"ok": True, "result": {"message_id": 502}})
            raise AssertionError(f"unexpected TG call: {url}")

        res_prev = publishers.publish_telegram(
            bundle,
            slide_paths,
            bot_token=tg_secret,
            chat_id="123",
            mode="preview",
            transport=tg_transport,
        )
        assert res_prev.status == "preview_sent" and res_prev.post_id == "501"
        assert tg_calls == ["sendMediaGroup", "sendMessage"]

        tg_calls.clear()
        res_auto = publishers.publish_telegram(
            bundle,
            slide_paths,
            bot_token=tg_secret,
            chat_id="@chan",
            mode="auto",
            transport=tg_transport,
        )
        assert res_auto.status == "published" and tg_calls == ["sendMediaGroup"]

        try:
            publishers.publish_telegram(
                bundle,
                slide_paths[:1],
                bot_token=tg_secret,
                chat_id="123",
                transport=lambda *a, **kw: ok_json({"ok": False, "description": f"err {tg_secret}"}, 400),
            )
            raise AssertionError("expected SocialPublishError")
        except publishers.SocialPublishError as exc:
            assert tg_secret not in str(exc) and "[REDACTED]" in str(exc)


def test_cli_flow() -> None:
    cfg = _sample_config()
    with tempfile.TemporaryDirectory() as tmp:
        out_dir = Path(tmp) / "social"
        assert cli.main(["list", "--lang", "ru"], cfg=cfg, env={}) == 0
        rc = cli.main(
            [
                "render",
                "--dish",
                "test_city_vn:test_dish_alpha",
                "--lang",
                "ru",
                "--out",
                str(out_dir),
                "--no-photo-fetch",
            ],
            cfg=cfg,
            env={},
        )
        assert rc == 0
        manifest = out_dir / "manifest.json"
        assert manifest.is_file()

        # dry-run
        assert cli.main(["publish", "--manifest", str(manifest), "--dry-run"], cfg=cfg, env={}) == 0

        # preview: внешние сети НИКОГДА не вызываются, даже если их токены переданы.
        called_urls: list[str] = []

        def guard_transport(method: str, url: str, **_kw) -> Response:
            called_urls.append(url)
            if url.endswith("/sendMediaGroup"):
                return Response(200, json.dumps({"ok": True, "result": [{"message_id": 1}]}).encode(), {})
            if url.endswith("/sendMessage"):
                return Response(200, json.dumps({"ok": True, "result": {"message_id": 2}}).encode(), {})
            raise AssertionError(f"external network called in preview mode: {url}")

        rc_prev = cli.main(
            ["publish", "--manifest", str(manifest), "--mode", "preview"],
            cfg=cfg,
            transport=guard_transport,
            env={
                "TELEGRAM_BOT_TOKEN": "1:t",
                "ADMIN_ID": "42",
                "VK_GROUP_ID": "10",
                "VK_ACCESS_TOKEN": "vk_t",
                "THREADS_USER_ID": "20",
                "THREADS_ACCESS_TOKEN": "th_t",
                "IG_USER_ID": "30",
                "IG_ACCESS_TOKEN": "ig_t",
            },
        )
        assert rc_prev == 0
        assert len(called_urls) == 2 and all("api.telegram.org" in u for u in called_urls)

        # auto без кредов: мягкий skip -> exit 0; с --strict -> exit 1.
        assert (
            cli.main(["publish", "--manifest", str(manifest), "--mode", "auto", "--targets", "vk"], cfg=cfg, env={})
            == 0
        )
        assert (
            cli.main(
                ["publish", "--manifest", str(manifest), "--mode", "auto", "--targets", "vk", "--strict"],
                cfg=cfg,
                env={},
            )
            == 1
        )


def main() -> None:
    test_content_and_limits()
    test_card_rendering()
    test_publishers_and_secrets()
    test_cli_flow()
    print("social ok")


if __name__ == "__main__":
    main()

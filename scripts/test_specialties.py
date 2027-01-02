"""Тесты словаря специалитетов и карточки «Что попробовать здесь».

Запуск: BOT_TOKEN=x FSQ_API_KEY=x python -m scripts.test_specialties [путь/к/словарю.json]
С путём — только проверка структуры файла (удобно для вычитки словаря).
"""

import copy
import json
import sys
from pathlib import Path

from bot.keyboards import inline_keyboards as kb
from bot.services import specialties as sp
from scripts.merge_specialties import merge

HCMC = (10.78, 106.70)
PHAN_RANG = (11.5778, 108.9945)


def main() -> None:
    if len(sys.argv) > 1:
        data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
        errs = sp.validate(data)
        print("\n".join(errs) or "словарь корректен")
        sys.exit(1 if errs else 0)

    data = sp.load()
    assert sp.validate(data) == [], sp.validate(data)
    assert {"ho_chi_minh", "hanoi", "phan_rang", "bangkok"} <= set(data["cities"])

    # 1. определение города по точке (возвращается копия с id)
    assert sp.detect_city(*PHAN_RANG)["id"] == "phan_rang"
    assert sp.detect_city(*HCMC)["id"] == "ho_chi_minh"
    assert sp.detect_city(13.75, 100.50)["id"] == "bangkok"
    assert sp.detect_city(15.88, 108.33)["id"] == "hoi_an"  # Хойан теперь в таблице
    assert sp.detect_city(11.94, 108.46)["id"] == "da_lat"
    assert sp.detect_city(0.0, 0.0) is None  # океан: точки гарантированно нет в таблице городов
    assert "id" not in data["cities"]["phan_rang"]  # исходный словарь не изменяется

    # 2. непроверенные блюда скрыты по умолчанию
    hcmc = sp.detect_city(*HCMC)
    unver = copy.deepcopy(hcmc)
    for d in unver["specialties"]:
        d["verified"] = False
    assert sp.visible_dishes(unver, show_unverified=False) == []
    assert sp.render("ru", unver, show_unverified=False) is None
    assert sp.has_dishes(*HCMC) is bool(sp.visible_dishes(hcmc, show_unverified=False))

    # 3. карточка: языки, лимит сообщения, формат блюда
    for lang in ("ru", "en", "zh"):
        for cid in data["cities"]:
            text = sp.render(lang, {**data["cities"][cid], "id": cid}, show_unverified=True)
            assert text and len(text) <= 4096, (lang, cid, len(text or ""))
    ru = sp.render("ru", hcmc, show_unverified=True)
    assert "<b>Cơm tấm</b> — Ком Там" in ru and "Хошимин" in ru and "💡" in ru, ru
    en = sp.render("en", hcmc, show_unverified=True)
    assert "Ho Chi Minh City" in en  # английских описаний в словаре пока нет → русские как запас
    th = sp.render("en", sp.detect_city(13.75, 100.50), show_unverified=True)
    assert "<b>ผัดกะเพรา</b>" in th, th

    # 4. экранирование HTML из словаря и английские поля, когда они есть
    evil = copy.deepcopy(hcmc)
    evil["specialties"][0]["title_local"] = "A <script> & B"
    out = sp.render("ru", evil, show_unverified=True)
    assert "<script>" not in out and "&lt;script&gt;" in out
    tr = copy.deepcopy(hcmc)
    tr["specialties"][0].update(title_en="Broken rice", short_desc_en="Broken rice with pork chop.")
    assert "Broken rice with pork chop." in sp.render("en", tr, show_unverified=True)
    assert sp.validate({**data, "cities": {"x": {**data["cities"]["hanoi"]}}}) == []

    # 5. валидатор ловит типичные ошибки
    def errs_of(mutate) -> list[str]:
        bad = copy.deepcopy(data)
        mutate(bad)
        return sp.validate(bad)

    def first(d):
        return d["cities"]["hanoi"]["specialties"][0]

    def unsourced(d):  # блюдо без ссылок (как до проверки источников): verified=true для него недопустим
        dish = d["cities"]["chiang_mai"]["specialties"][-1]
        dish.pop("sources", None)
        return dish

    assert "sources" not in unsourced(copy.deepcopy(data))
    assert any("sources" in e for e in errs_of(lambda d: unsourced(d).update(verified=True)))
    assert not any("sources" in e for e in errs_of(lambda d: first(d).update(verified=True)))  # ссылки есть
    for en_key in ("title_en", "short_desc_en", "how_to_eat_en"):
        assert any(
            en_key in e for e in errs_of(lambda d, k=en_key: (first(d).update(verified=True), first(d).pop(k, None)))
        ), en_key
    assert (
        errs_of(
            lambda d: (
                first(d).update(verified=False),
                [first(d).pop(k, None) for k in ("title_en", "short_desc_en", "how_to_eat_en")],
            )
        )
        == []
    )
    assert any("лишние ключи" in e for e in errs_of(lambda d: first(d).update(lol=1)))
    assert any("нет полей" in e for e in errs_of(lambda d: first(d).pop("how_to_eat")))
    assert any("дубль" in e for e in errs_of(lambda d: d["cities"]["hanoi"]["specialties"].append(dict(first(d)))))
    assert any("search_tokens" in e for e in errs_of(lambda d: first(d).update(search_tokens=[])))
    assert any("center" in e for e in errs_of(lambda d: d["cities"]["hanoi"].update(center={"lat": 99, "lon": 0})))
    assert any("tz_offset" in e for e in errs_of(lambda d: d["cities"]["hanoi"].update(tz_offset=99)))
    assert any("tz_offset" in e for e in errs_of(lambda d: d["cities"]["hanoi"].update(tz_offset=True)))
    assert not any("tz_offset" in e for e in errs_of(lambda d: d["cities"]["hanoi"].update(tz_offset=5.5)))
    assert any("schema_version" in e for e in errs_of(lambda d: d.update(schema_version="2.0")))
    assert any("cities" in e for e in sp.validate({"schema_version": "1.0", "cities": []}))

    # 6. verified=true с источником показывается без флага
    ok = copy.deepcopy(data)
    for d in ok["cities"]["ho_chi_minh"]["specialties"]:
        d["verified"] = False
    dish = ok["cities"]["ho_chi_minh"]["specialties"][0]
    dish.update(verified=True, sources=["https://example.org/x"])
    assert sp.validate(ok) == []
    assert [d["id"] for d in sp.visible_dishes(sp.detect_city(*HCMC, ok), show_unverified=False)] == [dish["id"]]

    # 7. кнопка «Что попробовать здесь» только когда есть подборка
    def tr_key(key):
        return key

    def cbs(markup):
        return [b.callback_data for row in markup.inline_keyboard for b in row]

    assert "try_here" not in cbs(kb.get_results_actions_keyboard(tr_key))
    assert "try_here" in cbs(kb.get_results_actions_keyboard(tr_key, show_try=True))
    place = {"place_id": "osm:node/1", "name": "X"}
    assert "try_here" not in cbs(kb.get_compact_keyboard(tr_key, [place], ["u"], ["s"]))
    assert "try_here" in cbs(kb.get_compact_keyboard(tr_key, [place], ["u"], ["s"], show_try=True))

    # 8. слияние «второго прохода»: verified не трогаем, status/note в словарь не попадают
    review = {
        "additions": {"test_city": {**copy.deepcopy(data["cities"]["hanoi"]), "name_ru": "Тест", "name_en": "Test"}},
        "updates": [
            {
                "city_id": "hanoi",
                "id": first(data)["id"],
                "status": "corrected",
                "note": "n",
                "title_en": "Pho",
                "short_desc_en": "Beef noodle soup of Hanoi.",
                "sources": ["https://a.org/x", "https://b.org/y"],
            },
            {"city_id": "hanoi", "id": "нет-такого", "status": "confirmed", "note": "n"},
        ],
        "removals": [{"city_id": "hanoi", "id": first(data)["id"], "reason": "r"}],
    }
    review["additions"]["test_city"]["specialties"][0]["verified"] = True  # модель не вправе подтверждать
    review["additions"]["test_city"]["specialties"][0]["sources"] = ["https://a.org/x"]
    merged, report = merge(data, review)
    h = merged["cities"]["hanoi"]["specialties"][0]
    orig_verified = data["cities"]["hanoi"]["specialties"][0]["verified"]
    assert (
        h["title_en"] == "Pho"
        and h["sources"] == ["https://a.org/x", "https://b.org/y"]
        and h["verified"] is orig_verified
    )
    assert "status" not in h and "note" not in h
    assert merged["cities"]["test_city"]["specialties"][0]["verified"] is False
    assert any("нет блюда" in r for r in report) and any("removals" in r for r in report)
    assert len(merged["cities"]["hanoi"]["specialties"]) == len(
        data["cities"]["hanoi"]["specialties"]
    )  # removals не удаляют
    assert sp.validate(merged) == [], sp.validate(merged)
    assert "test_city" not in data["cities"]  # исходный словарь не изменился

    # 9. поиск блюда: нормализация, написания, разбор текста, кнопки
    from bot.utils.textnorm import fold, matches

    assert fold("Cơm Tấm Sài Gòn!") == "com tam sai gon" and fold("Đà Nẵng") == "da nang"
    assert fold("ผัดไทย") == "ผัดไทย"  # тайские знаки не теряются
    assert matches("Phở Hòa Pasteur", ["pho"]) and not matches("Phong Lan Cafe", ["pho"])
    assert matches("ร้านผัดไทยประตูผี", ["ผัดไทย"]) and matches("Quán Cơm Tấm Ba Ghiền", ["cơm tấm"])
    hanoi = sp.detect_city(21.03, 105.85)
    pho = next(d for d in hanoi["specialties"] if d["id"] == "pho_bo_hanoi")
    assert "pho bo" in sp.dish_needles(pho)
    assert sp.get_dish("hanoi:pho_bo_hanoi")[1]["id"] == "pho_bo_hanoi"
    assert sp.get_dish("hanoi:нет") is None and sp.get_dish("нет") is None
    hit = sp.resolve_dish("PHỞ bò", 21.03, 105.85, show_unverified=True)  # регистр и диакритика не важны
    assert hit and hit[1]["id"] == "pho_bo_hanoi"
    assert sp.resolve_dish("Nguyen Hue street", 21.03, 105.85, show_unverified=True) is None
    assert (sp.resolve_dish("pho bo", 21.03, 105.85, show_unverified=False) is not None) is bool(pho["verified"])
    assert sp.visible_dishes({"specialties": [{**pho, "verified": False}]}, False) == []  # не вычитано — скрыто
    assert sp.resolve_dish("pho bo", 0.0, 0.0, show_unverified=True) is None  # океан: города в таблице нет
    assert sp.venue_needles(pho) == ("pho",)  # слова из названий заведений, а не фраза «pho bo»
    no_vt = {k: v for k, v in pho.items() if k != "venue_tokens"}
    assert sp.venue_needles(no_vt) == sp.dish_needles(pho)  # поля нет → написания блюда
    assert sp.venue_needles({**pho, "venue_tokens": ["Phở", "pho 24"]}) == ("pho", "pho 24")
    text, city, dishes = sp.card_for_point("ru", 21.03, 105.85, show_unverified=True)
    assert city["id"] == "hanoi" and len(dishes) == len(sp.visible_dishes(city, True)) and "👇" in text
    kbd = kb.get_dish_keyboard(city["id"], dishes)
    cb_list = [b.callback_data for row in kbd.inline_keyboard for b in row]
    assert len(cb_list) == len(dishes)
    assert all(c.startswith("dish:hanoi:") and len(c.encode()) <= 64 for c in cb_list), cb_list
    assert all(len(row) <= 2 for row in kbd.inline_keyboard)
    assert any("callback" in e for e in errs_of(lambda d: first(d).update(id="x" * 60)))
    assert any("venue_tokens" in e for e in errs_of(lambda d: first(d).update(venue_tokens=[])))
    assert not any("venue_tokens" in e for e in errs_of(lambda d: first(d).update(venue_tokens=["pho"])))

    # 10. venue_tokens в словаре: без общих слов; по ним находятся реальные заведения и не находятся чужие
    from scripts.ai.dictionary import GENERIC

    for cid, city_ in data["cities"].items():
        for dish_ in city_["specialties"]:
            for token in dish_.get("venue_tokens", []):
                assert fold(token) not in GENERIC and len(fold(token)) >= 2, (cid, dish_["id"], token)
    without = [d["id"] for c in data["cities"].values() for d in c["specialties"] if "venue_tokens" not in d]
    assert without == [], without

    def venue_hits(dish_id: str, name: str) -> bool:
        for c in data["cities"].values():
            for d in c["specialties"]:
                if d["id"] == dish_id:
                    return matches(name, sp.venue_needles(d))
        raise AssertionError(dish_id)

    for dish_id, name in (
        ("pho_bo_hanoi", "Phở Thìn Lò Đúc"),
        ("pho_bo_hanoi", "PHỞ BÁT ĐÀN"),
        ("bun_cha_hanoi", "Bún Chả Hương Liên"),
        ("ca_phe_trung_hanoi", "Cafe Giảng"),
        ("com_tam_saigon", "Cơm Tấm Ba Ghiền"),
        ("mi_quang_da_nang", "Mì Quảng Bà Mua"),
        ("cao_lau_hoi_an", "Cao Lầu Thanh"),
        ("banh_xeo_muc_nha_trang", "Bánh Xèo 46A"),
        ("kuay_teow_ruea_bangkok", "ก๋วยเตี๋ยวเรืออยุธยา"),
        ("khao_soi_chiang_mai", "Khao Soi Khun Yai"),
        ("pad_kra_pao_bangkok", "ร้านกะเพราเด็ด"),
        ("khao_kha_moo_chang_phueak_chiang_mai", "ข้าวขาหมูช้างเผือก"),
        ("banh_mi_saigon", "Bánh Mì Huỳnh Hoa"),
        ("oc_saigon_hcmc", "Quán Ốc Đào"),
    ):
        assert venue_hits(dish_id, name), (dish_id, name)
    for dish_id, name in (
        ("pho_bo_hanoi", "Phong Lan Cafe"),
        ("pho_bo_hanoi", "Highlands Coffee"),
        ("bun_cha_hanoi", "Bún Bò Huế"),
        ("com_tam_saigon", "Cơm Gà Hội An"),
        ("oc_saigon_hcmc", "Mộc Café"),
        ("thit_cuu_phan_rang", "Cửu Long Restaurant"),
        ("khao_soi_chiang_mai", "Pad Thai Thip Samai"),
    ):
        assert not venue_hits(dish_id, name), (dish_id, name)

    # 11. фраза для официанта + «не остро» + round-trip callback_data для всех блюд словаря
    vn_city = {"country_code": "VN"}
    th_city = {"country_code": "TH"}
    id_city = {"country_code": "ID"}
    my_city = {"country_code": "MY"}
    sg_city = {"country_code": "SG"}
    sample_pho = {"title_local": "Phở bò"}
    sample_pad = {"title_local": "ผัดไทย"}
    assert sp.order_phrase(vn_city, sample_pho) == "Cho tôi 1 phần Phở bò, cảm ơn!"
    assert sp.order_phrase(vn_city, sample_pho, qty=2, mild=True) == "Cho tôi 2 phần Phở bò, không cay, cảm ơn!"
    assert sp.mild_phrase(vn_city) == "Không cay"
    assert sp.order_phrase(th_city, sample_pad) == "ขอ ผัดไทย 1 ที่ ขอบคุณครับ/ค่ะ"
    assert sp.order_phrase(th_city, sample_pad, qty=2, mild=True) == "ขอ ผัดไทย 2 ที่ ไม่เผ็ด ขอบคุณครับ/ค่ะ"
    assert sp.mild_phrase(th_city) == "ไม่เผ็ด"
    assert (
        sp.order_phrase(id_city, {"title_local": "Nasi Goreng"}, mild=True)
        == "Saya pesan 1 porsi Nasi Goreng, tidak pedas, terima kasih!"
    )
    assert sp.mild_phrase(id_city) == "Tidak pedas"
    assert sp.order_phrase(my_city, {"title_local": "Laksa"}) == "Saya mahu 1 Laksa, terima kasih!"
    assert sp.mild_phrase(my_city) == "Tidak pedas"
    assert (
        sp.order_phrase(sg_city, {"title_local": "Chicken Rice"}, qty=2, mild=True)
        == "2 Chicken Rice, not spicy, please!"
    )
    assert sp.mild_phrase(sg_city) == "Not spicy"
    assert sp.order_phrase(vn_city, sample_pho, qty=0).startswith("Cho tôi 1 ")
    assert sp.order_phrase(vn_city, sample_pho, qty=99).startswith("Cho tôi 9 ")
    assert sp.parse_order_callback("bad") is None
    assert sp.parse_order_callback("ord:") is None
    assert sp.parse_order_callback("ord:30:a:b") is None
    assert sp.parse_order_callback("ord:12:a:b") is None
    assert sp.parse_order_callback("ord:a:b") == ("a:b", 1, False, False)
    assert sp.parse_order_callback("ord:21:a:b") == ("a:b", 2, True, True)
    assert sp.order_callback("x" * 40, "y" * 40) == ""
    for cid, city_ in data["cities"].items():
        for dish_ in city_["specialties"]:
            open_cb = sp.order_callback(cid, dish_["id"])
            assert open_cb and len(open_cb.encode("utf-8")) <= 64, (cid, dish_["id"], open_cb)
            assert sp.parse_order_callback(open_cb) == (f"{cid}:{dish_['id']}", 1, False, False)
            for qty in (1, 2):
                for mild in (False, True):
                    edit_cb = sp.order_callback(cid, dish_["id"], qty=qty, mild=mild)
                    assert edit_cb and len(edit_cb.encode("utf-8")) <= 64, (cid, dish_["id"], edit_cb)
                    assert sp.parse_order_callback(edit_cb) == (f"{cid}:{dish_['id']}", qty, mild, True)

    print("specialties ok")


if __name__ == "__main__":
    main()

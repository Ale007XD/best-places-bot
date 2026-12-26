"""Тесты скрипта сверки venue_tokens (scripts/audit_venue_tokens.py) без сети."""

import json
import tempfile
from pathlib import Path

import httpx

from scripts import audit_venue_tokens as avt


def test_audit_city_venues() -> None:
    city_cfg = {
        "name_ru": "Дананг",
        "country_code": "VN",
        "center": {"lat": 16.0544, "lon": 108.2022},
        "radius_km": 10.0,
        "specialties": [
            {
                "id": "mi_quang",
                "title_local": "Mì Quảng",
                "title_ascii": "mi quang",
                "search_tokens": ["mi quang", "my quang"],
                "venue_tokens": ["mi quang", "my quang"],
                "verified": True,
            },
            {
                "id": "bun_mam_nem",
                "title_local": "Bún mắm nêm",
                "title_ascii": "bun mam nem",
                "search_tokens": ["bun mam nem"],
                "venue_tokens": ["bun mam nem"],
                "verified": False,
            },
            {
                "id": "missing_dish",
                "title_local": "Bánh đập",
                "title_ascii": "banh dap",
                "search_tokens": ["banh dap", "hen xao"],
                "venue_tokens": ["nonexistent token"],
                "verified": False,
            },
            {
                "id": "noisy_dish",
                "title_local": "Cà phê",
                "title_ascii": "ca phe",
                "search_tokens": ["ca phe"],
                "venue_tokens": ["quán"],
                "verified": False,
            },
        ],
    }
    venues = [
        "Mì Quảng 1A",
        "Mì Quảng Bà Mua",
        "My Quang Ech",
        "Bún mắm nêm Bà Vân",
        "Quán Bánh Đập Hến Xào",
        *[f"Quán Ăn {i}" for i in range(1, 21)],
    ]
    rep = avt.audit_city_venues("da_nang", city_cfg, venues)
    assert rep["venues_scanned"] == len(venues)
    by_id = {d["dish_id"]: d for d in rep["dishes"]}

    assert by_id["mi_quang"]["status"] == "OK"
    assert by_id["mi_quang"]["matched_total"] == 3
    assert by_id["bun_mam_nem"]["status"] == "LOW"
    assert by_id["bun_mam_nem"]["matched_total"] == 1
    assert by_id["missing_dish"]["status"] == "ZERO"
    assert any(s["token"] == "banh dap" and s["hits"] == 1 for s in by_id["missing_dish"]["suggestions"])
    assert by_id["noisy_dish"]["status"] == "NOISY"
    assert by_id["noisy_dish"]["noisy_tokens"] == ["quán"]

    md = avt.render_markdown([rep])
    assert "Дананг" in md and "**OK**" in md and "**ZERO**" in md and "**NOISY**" in md


def test_cli_overpass_and_dump() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "around%3A" in request.content.decode("utf-8")
        return httpx.Response(
            200,
            json={
                "elements": [
                    {"tags": {"name": "Bún Cá Nguyên Loan"}},
                    {"tags": {"name": "Bún Cá Cô Ba"}},
                    {"tags": {"name": "Bún Cá Năm Beo"}},
                    {"tags": {"name": "Bún Cá Cô Ba"}},  # дубль должен отсеяться
                ]
            },
        )

    http = httpx.Client(transport=httpx.MockTransport(handler))
    with tempfile.TemporaryDirectory() as tmp:
        dump_file = Path(tmp) / "dump.json"
        md_file = Path(tmp) / "report.md"
        json_file = Path(tmp) / "report.json"

        rc = avt.main(
            [
                "--city",
                "nha_trang",
                "--overpass-url",
                "http://overpass.local/api/interpreter",
                "--save-dump",
                str(dump_file),
                "--report",
                str(md_file),
                "--json",
                str(json_file),
            ],
            http=http,
        )
        assert rc == 0
        saved = json.loads(dump_file.read_text(encoding="utf-8"))
        assert len(saved["nha_trang"]) == 3
        report = json.loads(json_file.read_text(encoding="utf-8"))
        assert report[0]["city_id"] == "nha_trang"
        by_id = {d["dish_id"]: d for d in report[0]["dishes"]}
        assert by_id["bun_ca_nha_trang"]["status"] == "OK"
        assert by_id["bun_ca_nha_trang"]["matched_total"] == 3

        # Оффлайн-прогон по сохранённому дампу (без сети)
        rc2 = avt.main(["--city", "nha_trang", "--dump", str(dump_file)])
        assert rc2 == 0


def test_audit_matches_osm_cuisine() -> None:
    city_cfg = {
        "name_ru": "Тестград",
        "country_code": "VN",
        "center": {"lat": 10.0, "lon": 106.0},
        "radius_km": 5.0,
        "specialties": [
            {
                "id": "pho_test",
                "title_local": "Phở bò",
                "title_ascii": "pho bo",
                "search_tokens": ["pho bo", "pho"],
                "venue_tokens": ["pho"],
                "verified": True,
            },
            {
                "id": "banh_mi_test",
                "title_local": "Bánh mì",
                "title_ascii": "banh mi",
                "search_tokens": ["banh mi"],
                "venue_tokens": ["banh mi"],
                "verified": True,
            },
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "elements": [
                    {"tags": {"name": "Quán Ăn Gia Đình", "cuisine": "noodle;pho"}},
                    {"tags": {"name": "Quán Ăn Gia Đình", "cuisine": "pho;banh_mi"}},
                    {"tags": {"name": "Plain Cafe"}},
                    {"tags": {"name": "Cửa Hàng Bánh Mì Phố", "cuisine": "vietnamese"}},
                ]
            },
        )

    http = httpx.Client(transport=httpx.MockTransport(handler))
    venues = avt.fetch_city_venue_names(http, "http://overpass.local/api/interpreter", 10.0, 106.0, 5000)
    assert venues == [
        {"name": "Quán Ăn Gia Đình", "cuisine": "noodle;pho;banh_mi"},
        "Plain Cafe",
        {"name": "Cửa Hàng Bánh Mì Phố", "cuisine": "vietnamese"},
    ], venues

    rep = avt.audit_city_venues("test_city_vn", city_cfg, venues)
    by_id = {d["dish_id"]: d for d in rep["dishes"]}
    assert by_id["pho_test"]["matched_total"] == 1
    assert by_id["pho_test"]["samples"] == ["Quán Ăn Gia Đình"]
    assert by_id["banh_mi_test"]["matched_total"] == 2
    assert by_id["banh_mi_test"]["samples"] == ["Quán Ăn Gia Đình", "Cửa Hàng Bánh Mì Phố"]


def main() -> None:
    test_audit_city_venues()
    test_cli_overpass_and_dump()
    test_audit_matches_osm_cuisine()
    print("venue_tokens_audit ok")


if __name__ == "__main__":
    main()

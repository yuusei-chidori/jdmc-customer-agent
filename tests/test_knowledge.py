from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from jdmc_customer_agent.schemas import Tenant
from jdmc_customer_agent.tools import KnowledgeBase, phone_to_extension

ROOT = Path(__file__).parents[1]


def test_json_schema_loads() -> None:
    knowledge = KnowledgeBase(ROOT / "data")
    assert knowledge.tenants
    assert knowledge.events
    assert knowledge.facilities


def test_tenant_search_normalizes_brand_name() -> None:
    result = KnowledgeBase(ROOT / "data").search_tenants("N・O・A")
    assert result["count"] == 1
    assert result["matches"][0]["tenant_id"] == "brand-007"


def test_store_address_is_structured_and_has_source() -> None:
    knowledge = KnowledgeBase(ROOT / "data")
    result = knowledge.execute("get_store_info", {})
    assert result["count"] == 1
    store = result["matches"][0]
    assert store["address"] == "東京都みどり区みどり野2丁目4番1号"
    catalog = json.loads((ROOT / "eval" / "datasets" / "source_catalog.json").read_text())
    assert store["source_ids"] == ["SRC_STORE"]
    assert store["source_ids"][0] in catalog["sources"]


def test_event_date_filtering() -> None:
    result = KnowledgeBase(ROOT / "data").search_events(
        start_date="2026-11-01", end_date="2026-11-01"
    )
    ids = {item["event_id"] for item in result["matches"]}
    assert "event_20261028_168" in ids
    assert "event_20261030_174" in ids
    assert "event_20260911_148" not in ids


def test_events_on_the_current_date_come_first() -> None:
    knowledge = KnowledgeBase(ROOT / "data", today=date(2026, 11, 1))
    titles = _titles(knowledge.search_events(venue="8F"))
    assert titles[0] == "MIDORINO ART FESTA"
    result = knowledge.search_events(venue="B2F")
    assert result["matches"][0]["title"] == "高知フェア"
    assert result["total"] > result["count"] == 5


def test_floor_venue_does_not_match_a_basement_floor() -> None:
    result = KnowledgeBase(ROOT / "data").search_events(venue="2F")
    assert result["matches"]
    assert all("B2F" not in item["venue"] for item in result["matches"])


def test_month_search_uses_the_year_and_crosses_new_year() -> None:
    knowledge = KnowledgeBase(ROOT / "data", today=date(2026, 11, 1))
    titles = _titles(knowledge.search_events(month=1, year=2027))
    assert "月刊絵本「おはなしのたね」70周年記念展" in titles
    assert all("2026年" not in title for title in titles)
    assert knowledge.search_events(month=1, year=2028)["count"] == 0


def test_nearby_facility_search() -> None:
    result = KnowledgeBase(ROOT / "data").search_nearby_facilities("都営かもめ線")
    assert result["matches"][0]["facility_id"] == "higashi_midorino"


def test_phone_to_last_eight_digits() -> None:
    assert phone_to_extension("03-0153-3769") == "01533769"
    assert phone_to_extension(None) is None


def test_duplicate_phone_is_allowed_and_not_primary_key() -> None:
    common = {
        "floor": "1F",
        "category": "test",
        "description": "test",
        "representative_phone": "03-1234-5678",
        "inquiry_extension": "12345678",
        "keywords": [],
        "source_ids": [],
    }
    first = Tenant(tenant_id="first", name="一", **common)
    second = Tenant(tenant_id="second", name="二", **common)
    assert first.tenant_id != second.tenant_id
    assert first.inquiry_extension == second.inquiry_extension


def test_unknown_tenant_does_not_invent_phone() -> None:
    result = KnowledgeBase(ROOT / "data").get_tenant_contact(query="テスト商店")
    assert result == {"matches": [], "count": 0}


def _titles(result: dict[str, object]) -> list[str]:
    matches = result["matches"]
    assert isinstance(matches, list)
    return [str(item.get("title") or item.get("name")) for item in matches]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("モルラン 香水 ポップアップ", "モルラン新作香水ポップアップ"),
        ("京都七味のひとふりや", "京都七味ひとふりや特別販売"),
        ("MIKURIのJDMC感謝会アーティスト企画", "2026年秋のJDMC感謝会 化粧品アーティスト入店"),
        ("岳野晴臣 展示", "はるかなる峰 岳野晴臣展"),
        ("HALDEN ポップアップ", "HALDEN POP-UP STORE"),
    ],
)
def test_multi_word_and_phrase_queries_rank_the_right_event_first(
    query: str, expected: str
) -> None:
    assert _titles(KnowledgeBase(ROOT / "data").search_events(query))[0] == expected


def test_phrase_query_finds_tenant_by_keyword() -> None:
    result = KnowledgeBase(ROOT / "data").search_tenants("子ども向けのミモハウス")
    assert _titles(result)[0] == "ミモハウス"


def test_store_name_alone_does_not_match_everything() -> None:
    knowledge = KnowledgeBase(ROOT / "data")
    assert knowledge.search_tenants("JDMC百貨店 テスト商店")["count"] == 0
    assert knowledge.search_tenants("婦人服", floor="9F")["count"] == 0
    assert knowledge.search_tenants("地下3階の食品売場")["count"] == 0


def test_unknown_brand_and_year_still_return_nothing() -> None:
    knowledge = KnowledgeBase(ROOT / "data")
    assert knowledge.get_tenant_contact("テスト商店")["count"] == 0
    assert knowledge.search_events(start_date="2028-01-01", end_date="2028-12-31")["count"] == 0


def test_wrong_category_does_not_hide_a_query_match() -> None:
    knowledge = KnowledgeBase(ROOT / "data")
    titles = _titles(knowledge.search_tenants("オーギュスト・ヴァレル", category="食品"))
    assert titles and all(title.startswith("オーギュスト・ヴァレル") for title in titles)
    result = knowledge.search_nearby_facilities("みどり区役所", category="station")
    assert _titles(result) == ["みどり区役所"]


def test_category_alone_still_filters() -> None:
    result = KnowledgeBase(ROOT / "data").search_tenants(category="化粧品")
    assert result["count"] > 0
    assert all(item["category"] == "化粧品" for item in result["matches"])


def test_category_does_not_turn_an_unknown_brand_into_a_match() -> None:
    knowledge = KnowledgeBase(ROOT / "data")
    assert knowledge.search_tenants("テスト商店", category="化粧品")["count"] == 0
    assert knowledge.search_tenants("婦人服", floor="9F", category="婦人雑貨")["count"] == 0


@pytest.mark.parametrize(
    ("variant", "canonical"),
    [("子ども", "子供"), ("こども", "子供"), ("オムツ", "おむつ"), ("車いす", "車椅子")],
)
def test_spelling_variants_find_the_same_records(variant: str, canonical: str) -> None:
    knowledge = KnowledgeBase(ROOT / "data")
    found = knowledge.search_tenants(query=variant)
    assert found["count"] > 0
    assert found == knowledge.search_tenants(query=canonical)


def test_category_browse_returns_more_than_five() -> None:
    # 「和食を食べたい」はレストラン街の一覧から選ぶため、5件で切ると店が抜ける
    found = KnowledgeBase(ROOT / "data").search_tenants(category="レストランシティ MIDORINO")
    names = [match["name"] for match in found["matches"]]
    assert found["count"] == found["total"] > 5
    assert any("天ぷら" in name for name in names)


def test_named_search_keeps_the_short_list() -> None:
    found = KnowledgeBase(ROOT / "data").search_tenants(query="洋菓子")
    assert found["count"] == 5
    assert "total" not in found

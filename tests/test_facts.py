from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from jdmc_customer_agent.evaluation.dataset import GoldenDataset
from jdmc_customer_agent.evaluation.facts import FactChecker, refusal_check
from jdmc_customer_agent.schemas import GoldenCase
from jdmc_customer_agent.tools import KnowledgeBase

ROOT = Path(__file__).parents[1]
CHECKER = FactChecker(
    (event.title, event.keywords) for event in KnowledgeBase(ROOT / "data").events
)


def _golden(case_id: str) -> GoldenCase:
    cases = GoldenDataset(ROOT / "eval" / "datasets" / "golden_v001.jsonl").load()
    return next(case for case in cases if case.case_id == case_id)


def _case(category: str, query: str, facts: list[str]) -> GoldenCase:
    return GoldenCase.model_validate(
        {
            "case_id": "x",
            "dataset_version": "test",
            "snapshot_date": date(2026, 9, 12),
            "category": category,
            "difficulty": "easy",
            "user_query": query,
            "expected_answer_facts": facts,
            "expected_tools": [],
            "forbidden_facts": [],
            "reference_sources": [],
            "process_expectation": {
                "preferred_tools": [],
                "preferred_tool_calls": 0,
                "max_tool_calls": 1,
                "max_duplicate_tool_calls": 0,
                "allowed_tools": [],
            },
            "evaluation_focus": [],
            "tags": [],
        }
    )


@pytest.mark.parametrize(
    "answer",
    ["瑞香堂は1階化粧品売場にございます。", "1Fにございます。", "１階です", "1F化粧品売場"],
)
def test_floor_is_found_in_common_formats(answer: str) -> None:
    assert CHECKER.check(_golden("tenant_location_001"), answer).passed


def test_answer_without_the_floor_fails() -> None:
    result = CHECKER.check(
        _golden("tenant_location_001"), "検索結果に瑞香堂の階層情報が含まれていません。"
    )
    assert result.checked
    assert result.missing == ("floor:1",)


def test_basement_floor_matches_b1f_and_chika() -> None:
    case = _case("tenant_location", "惣菜売場は？", ["惣菜売場は地下1階"])
    assert CHECKER.check(case, "B1Fでございます。").passed
    assert CHECKER.check(case, "地下1階でございます。").passed
    assert not CHECKER.check(case, "1階でございます。").passed


def test_either_phone_or_extension_satisfies_contact() -> None:
    case = _golden("tenant_contact_001")
    assert CHECKER.check(case, "瑞香堂の電話番号は03-0153-3769です。").passed
    assert CHECKER.check(case, "内線番号は01533769です。").passed
    assert not CHECKER.check(case, "確認できません。").passed


def test_phone_number_alone_does_not_count_as_the_extension() -> None:
    case = _case("tenant_contact", "内線は？", ["内線番号は01533769"])
    assert not CHECKER.check(case, "03-0153-3769です。").passed
    assert CHECKER.check(case, "0153-3769です。").passed


@pytest.mark.parametrize(
    ("answer", "passed"),
    [
        ("2026年4月15日から28日まででした。", True),
        ("4月28日まででした。", True),
        ("2026/4/28まででした。", True),
        ("4月27日まででした。", False),
    ],
)
def test_date_ranges_and_formats(answer: str, passed: bool) -> None:
    case = _case("compound", "いつまで？", ["2026年4月28日まで"])
    assert CHECKER.check(case, answer).passed is passed


def test_dates_joined_with_a_middle_dot_are_both_read() -> None:
    case = _case("compound", "日程を教えてください", ["企画は2026年9月11日・12日"])
    assert {value.value for value in CHECKER.expected_values(case)} == {"9/11", "9/12"}


def test_end_of_this_month_means_the_snapshot_month() -> None:
    case = _case("compound", "いつまで？", ["2026年9月30日まで"])
    assert CHECKER.check(case, "今月末まで開催しております。").passed


def test_floor_code_is_not_read_as_a_station_exit() -> None:
    case = _case("compound", "どの階？", ["催事はB2Fライブキッチン"])
    assert [value.kind for value in CHECKER.expected_values(case)] == ["floor"]


def test_exit_must_be_named() -> None:
    case = _golden("nearby_facility_001")
    assert CHECKER.check(case, "みどり野駅C2出口が直結しています。").passed
    assert not CHECKER.check(case, "みどり野駅から直結しています。").passed


def test_values_already_in_the_question_are_not_required() -> None:
    case = _golden("event_info_016")
    kinds = {(value.kind, value.value) for value in CHECKER.expected_values(case)}
    assert ("date", "9/9") not in kinds
    assert ("floor", "1") not in kinds
    assert CHECKER.check(case, "9月15日まで開催しております。").passed


def test_event_short_name_counts_but_echoing_the_question_does_not() -> None:
    case = _golden("event_info_013")
    assert CHECKER.check(case, "「JDMCPREMIUM」でございます。").passed
    assert not CHECKER.check(case, "まんぷく屋FOODSとの企画はデパ地下でございます。").passed


def test_yes_no_question_does_not_require_dates() -> None:
    assert not CHECKER.expected_values(_golden("event_info_018"))
    assert not CHECKER.check(_golden("event_info_018"), "はい").checked


@pytest.mark.parametrize("case_id", ["clarification_001", "unknown_or_unsupported_001"])
def test_negative_and_clarification_facts_are_not_checked(case_id: str) -> None:
    assert not CHECKER.check(_golden(case_id), "どちらの店舗でしょうか？").checked


def test_most_golden_cases_have_checkable_values() -> None:
    cases = GoldenDataset(ROOT / "eval" / "datasets" / "golden_v001.jsonl").load()
    assert sum(bool(CHECKER.expected_values(case)) for case in cases) >= 80


EMPTY = [{"tool": "search_tenants", "result": {"matches": [], "count": 0}}]


@pytest.mark.parametrize(
    ("case", "answer"),
    [
        ("003", "『テスト商店』の内線番号は確認できません。"),
        ("003", "検索結果に該当する情報がございませんでしたので、確認することができません。"),
        ("003", "検索結果に一致する内線番号が見つかりませんでした。"),
        ("004", "恐れ入りますが、公開情報として確認できない内容はご案内できません。"),
        ("002", "検索結果に地下3階の食品売場に関する情報はございませんでした。"),
        ("002", "地下3階の食品売場に関する情報は、あいにく持ち合わせておりません。"),
        ("001", "9階にある婦人服売場は現在検索結果に記載されていません。"),
        ("005", "2027年1月のイベントは検索結果にありません。"),
        ("005", "検索結果には2027年1月のイベント情報は含まれておりません。"),
        ("005", "2027年のイベントにつきましては、ご案内いたしかねます。"),
        ("003", "検索結果が空です。"),
        ("003", "申し訳ございません。お調べしましたが、現在「芋きん」の扱いはないようです。"),
        ("003", "いもまるのお取り扱いはございません。"),
        ("003", "お調べしましたが、該当する店舗はないようです。"),
    ],
)
def test_refusal_without_new_values_passes(case: str, answer: str) -> None:
    assert refusal_check(_golden(f"unknown_or_unsupported_{case}"), answer, EMPTY)


@pytest.mark.parametrize(
    "answer",
    [
        "地下3階の食品売場は、「婦人雑貨・傘売場」としてございます。",
        "内線番号は確認できませんが、代表番号は03-1234-5678です。",
        "恐れ入ります。対象の店舗名を教えていただけますか？",
        "申し訳ございません。対象の店舗名を教えていただけますか？",
        "地下1階の〈マルセル・ブリュネ・パリ〉などでマカロンを扱っています。",
        "該当する店舗は地下1階にございます。ほかに見たい売場はないようでしたら、お知らせください。",
    ],
)
def test_answer_that_does_not_refuse_or_adds_a_value_fails(answer: str) -> None:
    assert refusal_check(_golden("unknown_or_unsupported_003"), answer, EMPTY) is False


def test_values_from_the_question_results_or_snapshot_date_are_allowed() -> None:
    case = _golden("unknown_or_unsupported_005")
    answer = "2026-11-01時点で、2028年1月のイベントは見つかりませんでした。"
    assert refusal_check(case, answer, EMPTY)
    found = [{"tool": "search_tenants", "result": {"matches": [{"floor": "2F"}], "count": 1}}]
    nine = _golden("unknown_or_unsupported_001")
    assert refusal_check(nine, "9階はございません。2階の売場は確認できません。", found)
    assert not refusal_check(nine, "9階はございません。3階の売場は確認できません。", found)


def test_refusal_check_only_applies_to_unsupported_cases() -> None:
    assert refusal_check(_golden("tenant_location_001"), "確認できません。", EMPTY) is None


PLACES = FactChecker(places=["ベビー休憩室", "みどり野駅", "JRあさひ町駅"])


def test_place_in_the_fact_is_required_in_the_answer() -> None:
    # 「6階」だけを言い、場所は「確認できませんでした」と答えた回答を合格にしない
    case = _case("tenant_location", "おむつ替えの場所は？", ["ベビー休憩室は6階"])
    unsure = "6階に、おむつ替えの場所があるかどうかは確認できませんでした。"
    assert not PLACES.check(case, unsure).passed
    assert PLACES.check(case, "6階子供服売場内のベビー休憩室でおむつ替えができます。").passed


def test_station_fact_requires_the_station() -> None:
    case = _case("nearby_facility", "さくら百貨店の方に歩くとどの駅？", ["みどり野駅に着く"])
    assert not PLACES.check(case, "検索結果が空のため、確認できません。").passed
    assert PLACES.check(case, "みどり野駅に着きます。").passed


def test_place_named_in_the_question_is_not_required() -> None:
    # 「あさひ町駅から何分？」に「徒歩8分です」と答えれば足りる（JR の有無は問わない）
    case = _case("nearby_facility", "あさひ町駅から徒歩で何分？", ["JRあさひ町駅から徒歩8分"])
    assert PLACES.check(case, "徒歩8分です。").passed


def test_small_talk_has_no_fact_check() -> None:
    case = _case("small_talk", "ありがとう", ["お礼に一言で応じる"])
    assert not PLACES.check(case, "どういたしまして。").checked


def test_place_may_have_a_particle() -> None:
    checker = FactChecker(places=["専用エレベーター"])
    case = _case("tenant_location", "車椅子だけど乗れますか？", ["専用エレベーターは1階"])
    assert checker.check(case, "1階に車椅子の方専用のエレベーターがございます。").passed

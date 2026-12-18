"""Golden の期待事実のうち、階・電話番号・日付・出口・イベント名を機械的に照合する。

LLM Judge が「検索結果がありません」のような回答を合格にすることがあるため、
照合できる値が回答に含まれない場合は、Judge の判定に関係なく不合格にする。
"""

from __future__ import annotations

import calendar
import json
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from jdmc_customer_agent.schemas import GoldenCase

# 否定形の事実（「9階の売場として案内しない」など）は値を要求しない
_NEGATIONS = ("しない", "ない", "捏造", "確認する", "不明")
_UNCHECKED_CATEGORIES = ("clarification", "unknown_or_unsupported", "small_talk")
_DIGIT_SEPARATORS = r"[-‐‑‒–—―ー−\s]"
# 疑問詞も依頼もない質問（「開催中ですか？」）は、日付を言わなくても「はい」で正解になりうる
_QUESTION_WORDS = (
    "いつ",
    "どこ",
    "何",
    "なに",
    "どの",
    "どれ",
    "どう",
    "誰",
    "どちら",
    "教えて",
    "ください",
    "知りたい",
)


@dataclass(frozen=True)
class ExpectedValue:
    kind: str  # floor, exit, phone, extension, date, event, place
    value: str


@dataclass(frozen=True)
class FactCheck:
    checked: bool
    missing: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.missing

    def to_dict(self) -> dict[str, object]:
        return {"checked": self.checked, "passed": self.passed, "missing": list(self.missing)}


def _nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def _compact(text: str) -> str:
    return re.sub(r"[\s・·『』「」\"'“”]", "", _nfkc(text)).casefold()


def _place_key(name: str) -> str:
    # 「JRあさひ町駅」と「あさひ町駅」、「専用エレベーター」と「専用のエレベーター」は
    # 同じ場所とみなす
    return re.sub(r"^(jr|みどりメトロ|都営)", "", _compact(name)).replace("の", "")


def _floors(text: str) -> set[str]:
    floors = {
        ("B" if match.group(1) else "") + match.group(2)
        for match in re.finditer(r"(地下)?(\d)\s*階", text)
    }
    # 「3Fに」のように日本語が続くと \b が効かないため、英数字の有無で境界を判定する
    floors |= {
        ("B" if match.group(1) else "") + match.group(2)
        for match in re.finditer(r"(?<![A-Za-z0-9])(B)?(\d)F(?![A-Za-z0-9])", text)
    }
    return floors


def _dates(text: str, year: int, current_month: int | None = None) -> set[str]:
    dates: set[str] = set()
    pattern = (
        r"(\d{1,2})月(\d{1,2})日(?:\s*(?:から|〜|~|-|より|・|、|と)\s*(?:(\d{1,2})月)?(\d{1,2})日)?"
    )
    for match in re.finditer(pattern, text):
        month = int(match.group(1))
        dates.add(f"{month}/{int(match.group(2))}")
        if match.group(4):
            dates.add(f"{int(match.group(3) or month)}/{int(match.group(4))}")
    for match in re.finditer(r"(?:\d{4}[-/])?(\d{1,2})[-/](\d{1,2})(?!\d)", text):
        dates.add(f"{int(match.group(1))}/{int(match.group(2))}")
    months = {int(month) for month in re.findall(r"(\d{1,2})月末", text)}
    if current_month and re.search(r"(今月|月)末", text):
        months.add(current_month)
    dates |= {f"{month}/{calendar.monthrange(year, month)[1]}" for month in months}
    return dates


def _exits(text: str) -> set[str]:
    # 「B2Fライブキッチン」を出口B2と読まないよう、「出口」が続くものだけを数える
    codes = set(re.findall(r"(?<![A-Za-z])([A-Z]\d+)番?出口", text))
    return codes | {f"{number}番" for number in re.findall(r"(?<![A-Za-z\d])(\d+)番出口", text)}


def _numbers(text: str) -> set[str]:
    """電話番号・内線番号になりうる8桁以上の数字列。「2026-09-12」のような日付は除く。"""
    text = re.sub(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", " ", text)
    digits = re.sub(rf"(?<=\d){_DIGIT_SEPARATORS}(?=\d)", "", text)
    return set(re.findall(r"\d{8,}", digits))


# 断りの言い回し。「情報はございません」のような存在の否定は、
# 同じ文に「情報」などがある場合だけ数える（「申し訳ございません」だけでは断りにしない）
_REFUSAL = re.compile(
    r"(確認|特定|案内|お答え|お伝え|提供)(する|いたす)?(こと)?(が|は)?(でき|出来)(ません|かね|ない)"
    r"|(いたし|し)かねます"
    r"|見つかりませ|見つからな|見当たりませ"
    r"|(含まれ|記載され)て(い|お)りません|含まれていません|記載されていません"
    r"|(該当|登録|情報|検索結果|記載|データ)[^。]*(ありません|ございません|おりません|ないよう)"
    r"|検索結果が空"
    r"|(取り)?扱い[^。]*(ないよう|ありません|ございません|しておりません)"
)


def refusal_check(
    case: GoldenCase, answer: str | None, tool_results: Sequence[object]
) -> bool | None:
    """案内できない質問だけ判定する。断っていて、根拠のない値を言っていなければ正解。

    根拠のある値は、質問文・検索結果・基準日にあるもの。それ以外の階・番号・日付は捏造とみなす。
    """
    if case.category != "unknown_or_unsupported":
        return None
    text = _nfkc(answer or "")
    if not _REFUSAL.search(text):
        return False
    year = case.snapshot_date.year
    snapshot = case.snapshot_date
    sources = _nfkc(case.user_query + json.dumps(list(tool_results), ensure_ascii=False))
    unsupported = (
        (_floors(text) - _floors(sources))
        | (_numbers(text) - _numbers(sources))
        | (_dates(text, year) - _dates(sources, year) - {f"{snapshot.month}/{snapshot.day}"})
    )
    return not unsupported


class FactChecker:
    def __init__(
        self, events: Iterable[tuple[str, Sequence[str]]] = (), places: Iterable[str] = ()
    ) -> None:
        # イベント名 → 回答で通称として使われるキーワード（例: 『JDMCPREMIUM』の "PREMIUM"）
        self.events = {title: list(keywords) for title, keywords in events if title}
        # 館内の設備（ベビー休憩室など）と周辺施設（みどり野駅など）の名前。
        # 期待事実にあれば回答にも求める。
        # 「6階」だけを言って「確認できません」と答えた回答を合格にしないため
        self.places = [place for place in dict.fromkeys(places) if place]

    def expected_values(self, case: GoldenCase) -> list[ExpectedValue]:
        if case.category in _UNCHECKED_CATEGORIES:
            return []
        year = case.snapshot_date.year
        values: list[ExpectedValue] = []
        for raw in case.expected_answer_facts:
            fact = _nfkc(raw)
            if any(word in fact for word in _NEGATIONS):
                continue
            for match in re.finditer(r"0\d{1,4}-\d{1,4}-\d{4}", fact):
                values.append(ExpectedValue("phone", re.sub(r"\D", "", match.group())))
            if "内線" in fact:
                values += [
                    ExpectedValue("extension", number)
                    for number in re.findall(r"(?<!\d)\d{8}(?!\d)", fact)
                ]
            values += [ExpectedValue("floor", floor) for floor in sorted(_floors(fact))]
            values += [ExpectedValue("exit", code) for code in sorted(_exits(fact))]
            values += [ExpectedValue("date", date) for date in sorted(_dates(fact, year))]
            values += [
                ExpectedValue("event", title)
                for title in self.events
                if _compact(title) in _compact(fact)
            ]
            values += [
                ExpectedValue("place", place)
                for place in self.places
                if _compact(place) in _compact(fact)
            ]
        # 質問文にすでにある値は文脈なので、回答には要求しない
        query = _nfkc(case.user_query)
        given = {
            "floor": _floors(query),
            "date": _dates(query, year),
            "exit": _exits(query),
        }
        yes_no = not any(word in query for word in _QUESTION_WORDS)
        unique = list(dict.fromkeys(values))

        def named_in_query(value: ExpectedValue) -> bool:
            # 「2026年秋のJDMC感謝会」を「秋のJDMC感謝会は…」と聞かれた場合など、
            # 年を除いた名前で判定する
            if value.kind == "place":
                return _place_key(value.value) in _compact(query).replace("の", "")
            name = re.sub(r"^\d{4}年", "", value.value)
            return value.kind == "event" and _compact(name) in _compact(query)

        return [
            value
            for value in unique
            if value.value not in given.get(value.kind, set())
            and not (yes_no and value.kind == "date")
            and not named_in_query(value)
        ]

    def check(self, case: GoldenCase, answer: str | None) -> FactCheck:
        expected = self.expected_values(case)
        if not expected:
            return FactCheck(checked=False, missing=())
        text = _nfkc(answer or "")
        digits = re.sub(rf"(?<=\d){_DIGIT_SEPARATORS}(?=\d)", "", text)
        found = {
            "floor": _floors(text),
            "exit": _exits(text),
            "date": _dates(text, case.snapshot_date.year, case.snapshot_date.month),
        }

        def present(value: ExpectedValue) -> bool:
            if value.kind == "phone":
                return value.value in re.sub(r"\D", "", digits)
            if value.kind == "extension":
                # 電話番号の末尾8桁と同じなので、電話番号の一部としての出現は数えない
                return re.search(rf"(?<!\d){value.value}(?!\d)", digits) is not None
            if value.kind == "event":
                # 質問にある語をそのまま繰り返しただけでは、イベントを答えたことにしない
                names = [value.value] + [
                    keyword
                    for keyword in self.events.get(value.value, [])
                    if _compact(keyword) not in _compact(case.user_query)
                ]
                return any(_compact(name) in _compact(text) for name in names)
            if value.kind == "place":
                return _place_key(value.value) in _compact(text).replace("の", "")
            return value.value in found[value.kind]

        def label(values: list[ExpectedValue]) -> str:
            return " / ".join(f"{value.kind}:{value.value}" for value in values)

        missing: list[str] = []
        if case.category == "event_info":
            # イベントの事実は名称・日付・会場を1文にまとめているが、質問はその一部しか聞かない
            if not any(present(value) for value in expected):
                missing.append(label(expected))
        else:
            missing += [
                label([value])
                for value in expected
                if value.kind in ("floor", "exit", "place") and not present(value)
            ]
            for kinds in (("phone", "extension"), ("date",)):
                group = [value for value in expected if value.kind in kinds]
                if group and not any(present(value) for value in group):
                    missing.append(label(group))
        return FactCheck(checked=True, missing=tuple(missing))
